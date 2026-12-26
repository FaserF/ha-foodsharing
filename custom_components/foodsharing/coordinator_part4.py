"""Extracted methods (part 4) for FoodsharingCoordinator."""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant import config_entries
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
    async_delete_issue,
)
from homeassistant.helpers.update_coordinator import (
    UpdateFailed,
)

try:
    from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable  # type: ignore[attr-defined]
except ImportError:
    UpdateFailedUnreachable = UpdateFailed  # type: ignore[misc,assignment]
from yarl import URL

from .const import (
    CONF_DOMAIN,
    CONF_SCAN_INTERVAL,
    CONF_USE_BETA_API,
    CSRF_COOKIE,
    DOMAIN,
    SESSION_COOKIE,
)
from .helpers import format_exception, mask_email

_LOGGER = logging.getLogger(__name__)
MAX_FAIRTEILER_DETAILS = 25
MAX_MESSAGE_PREVIEW = 500


def _read_session_file(path: str) -> Any:
    """Read a persisted session JSON file (executed in executor)."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as err:
        _LOGGER.warning(
            "Could not load session file %s: %s", path, format_exception(err)
        )
        return None


def _write_session_file(path: str, data: dict[str, Any]) -> None:
    """Write a persisted session JSON file (executed in executor)."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


from .coordinator import AuthenticationFailed  # noqa: E402


class _FoodsharingCoordinatorPart4Mixin:
    """Mixin part 4 for FoodsharingCoordinator."""

    if TYPE_CHECKING:
        import asyncio
        from datetime import datetime

        import aiohttp
        from homeassistant import config_entries
        from homeassistant.core import HomeAssistant

        _fetch_all_data: Any
        _2fa_pending: bool
        _session_file: str
        _user_agent: str
        email: str
        entries: dict[str, config_entries.ConfigEntry]
        hass: HomeAssistant
        login: Any
        session: aiohttp.ClientSession

    def _get_csrf_token_from_jar(self) -> str | None:
        """Extract the CSRF token from the cookie jar (backend cookie: FS_CSRF_TOKEN)."""
        for cookie in self.session.cookie_jar:
            if cookie.key == CSRF_COOKIE:
                return str(cookie.value)
        return None

    @property
    def authenticated_headers(self) -> dict[str, str]:
        """Return headers for authenticated requests mimicking a browser."""
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
            "User-Agent": self._user_agent,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{self.base_url}/",
            "Origin": self.base_url,
        }
        token = self._get_csrf_token_from_jar()
        if token:
            # Backend requires this header on every non-GET request while logged in
            # (src/EventSubscriber/CsrfEventSubscriber.php).
            headers["X-CSRF-Token"] = token
        return headers

    async def async_load_session(self) -> None:
        """Load session cookies and metadata from file."""
        data = await self.hass.async_add_executor_job(
            _read_session_file, self._session_file
        )
        if not data:
            return

        try:
            if isinstance(data, dict):
                cookies_data = data.get("cookies", {})
                self.user_id = data.get("user_id")
                self._xsrf_token = data.get("xsrf_token")

                if cookies_data:
                    self._restore_cookies(cookies_data)
                _LOGGER.debug(
                    "Loaded persisted session for %s (User ID: %s)",
                    mask_email(self.email),
                    self.user_id,
                )
        except Exception as e:
            _LOGGER.warning("Error processing loaded session: %s", format_exception(e))

    async def async_save_session(self) -> None:
        """Save session cookies and metadata to file."""
        try:
            cookies = {}
            for cookie in self.session.cookie_jar:
                # We only save cookies relevant for Foodsharing
                domain = str(cookie.get("domain", "")).lower()
                if "foodsharing" in domain:
                    cookies[cookie.key] = cookie.value

            if not cookies:
                # Fallback: if we didn't find them by domain, just save what we have
                for cookie in self.session.cookie_jar:
                    cookies[cookie.key] = cookie.value

            data = {
                "cookies": cookies,
                "user_id": self.user_id,
                "xsrf_token": self._xsrf_token,
                "updated_at": datetime.now(UTC).isoformat(),
            }

            await self.hass.async_add_executor_job(
                _write_session_file, self._session_file, data
            )
            _LOGGER.debug("Saved session for %s", mask_email(self.email))
        except Exception as e:
            _LOGGER.warning("Could not save session file: %s", format_exception(e))

    def _cookie_domain(self) -> str:
        """Return the cookie domain the backend uses (e.g. '.foodsharing.de').

        The session cookies are set with Domain=.foodsharing.de, so they are valid
        for the beta host as well. Restoring them host-only would make aiohttp keep
        the host-only flag forever and never send them to beta.foodsharing.de.
        """
        host = URL(self.base_url).host or "foodsharing.de"
        return "." + host.removeprefix("beta.").removeprefix("www.")

    def _restore_cookies(self, cookies_data: dict[str, str]) -> None:
        """Put persisted cookies back into the jar with the backend's domain.

        Only the current cookie names are restored; session files written by older
        versions (PHPSESSID/XSRF-TOKEN) are ignored instead of migrated.
        """
        jar_cookies: SimpleCookie = SimpleCookie()
        domain = self._cookie_domain()
        for key, value in cookies_data.items():
            if key not in (SESSION_COOKIE, CSRF_COOKIE):
                continue
            jar_cookies[key] = value
            jar_cookies[key]["domain"] = domain
            jar_cookies[key]["path"] = "/"
        if not jar_cookies:
            _LOGGER.debug(
                "No usable cookies in persisted session, a fresh login is required"
            )
            return
        self.session.cookie_jar.update_cookies(jar_cookies, URL(self.base_url))

    async def fetch_csrf(self) -> None:
        """Fetch the CSRF token from the login page."""
        try:
            # Hit /login to ensure we get the right cookies
            async with self.session.get(
                f"{self.base_url}/login",
                headers={"User-Agent": self._user_agent},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as response:
                await response.text()
                token = self._get_csrf_token_from_jar()
                if token:
                    self._xsrf_token = token
                    _LOGGER.debug("Fetched CSRF token from %s cookie", CSRF_COOKIE)
                else:
                    _LOGGER.debug("No %s cookie found on /login", CSRF_COOKIE)
        except Exception as e:
            _LOGGER.error("Failed to fetch CSRF token: %s", format_exception(e))

    def add_entry(self, entry: config_entries.ConfigEntry) -> None:
        """Add a config entry to this coordinator."""
        self.entries[entry.entry_id] = entry
        self._update_refresh_interval()
        self._update_base_url()

    def remove_entry(self, entry_id: str) -> None:
        """Remove a config entry from this coordinator."""
        self.entries.pop(entry_id, None)
        self._update_refresh_interval()
        self._update_base_url()

    def _update_base_url(self) -> None:
        """Update base URL based on entries."""
        use_beta = False
        domain = "foodsharing_de"
        for entry in self.entries.values():
            if entry.options.get(
                CONF_USE_BETA_API, entry.data.get(CONF_USE_BETA_API, False)
            ):
                use_beta = True

            # Get domain from entry, default to de
            entry_domain = entry.options.get(
                CONF_DOMAIN, entry.data.get(CONF_DOMAIN, "foodsharing_de")
            )
            if entry_domain != "foodsharing_de":
                domain = entry_domain

        base_domain = "foodsharing.de"
        if domain == "foodsharing_at":
            base_domain = "foodsharing.at"
        elif domain == "foodsharing_ch":
            base_domain = "foodsharing.ch"

        self.base_url = (
            f"https://beta.{base_domain}" if use_beta else f"https://{base_domain}"
        )
        _LOGGER.debug("Foodsharing base URL set to %s", self.base_url)

    def _update_refresh_interval(self) -> None:
        """Update the update interval based on entries."""
        if not self.entries:
            return

        min_interval = 60
        for entry in self.entries.values():
            interval = entry.options.get(
                CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, 2)
            )
            min_interval = min(min_interval, interval)

        self.update_interval = timedelta(minutes=min_interval)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from API endpoint."""
        try:
            data = await self._fetch_all_data()
            self._2fa_pending = False
            async_delete_issue(self.hass, DOMAIN, f"auth_failed_{self.email}")
            return data
        except AuthenticationFailed as err:
            if getattr(self, "_2fa_pending", False):
                _LOGGER.debug(
                    "Skipping re-login for %s while 2FA re-authentication is pending.",
                    mask_email(self.email),
                )
                raise ConfigEntryAuthFailed(
                    "2FA required for Foodsharing account; complete re-authentication in Home Assistant."
                ) from err
            _LOGGER.warning("AuthenticationFailed: %s, attempting re-login.", err)
            login_res = await self.login()
            if login_res is True:
                self._2fa_pending = False
                async_delete_issue(self.hass, DOMAIN, f"auth_failed_{self.email}")
                return await self._fetch_all_data()
            if login_res == "2fa_required":
                self._2fa_pending = True
                _LOGGER.info(
                    "2FA required for %s, starting re-auth flow (automatic login retries paused).",
                    mask_email(self.email),
                )
                raise ConfigEntryAuthFailed(
                    "2FA required for Foodsharing account; complete re-authentication in Home Assistant."
                ) from err

            async_create_issue(
                self.hass,
                DOMAIN,
                f"auth_failed_{self.email}",
                is_fixable=False,
                severity=IssueSeverity.ERROR,
                translation_key="auth_failed",
                translation_placeholders={"email": self.email},
            )
            raise ConfigEntryAuthFailed("Authentication failed during retry.") from err
        except (TimeoutError, aiohttp.ClientError) as err:
            raise UpdateFailedUnreachable(
                f"Foodsharing API unreachable ({format_exception(err)})"
            ) from err
        except UpdateFailed:
            raise
        except Exception as err:
            raise UpdateFailed(
                f"Unexpected error communicating with API ({format_exception(err)})"
            ) from err
