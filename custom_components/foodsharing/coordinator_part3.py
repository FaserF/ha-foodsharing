"""Extracted methods (part 3) for FoodsharingCoordinator."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiohttp

from .const import (
    SESSION_COOKIE,
)
from .helpers import (
    format_exception,
    get_locations_from_entry,
    mask_email,
    summarize_http_error,
)

_LOGGER = logging.getLogger(__name__)
MAX_FAIRTEILER_DETAILS = 25
MAX_MESSAGE_PREVIEW = 500

from .coordinator import AuthenticationFailed  # noqa: E402


class _FoodsharingCoordinatorPart3Mixin:
    """Mixin part 3 for FoodsharingCoordinator."""

    if TYPE_CHECKING:
        import asyncio
        from datetime import datetime

        import aiohttp
        from homeassistant import config_entries
        from homeassistant.core import HomeAssistant

        _cached_stats: dict[str, Any]
        _normalize_account_results: Any
        async_save_session: Any
        authenticated_headers: Any
        base_url: str
        email: str
        entries: dict[str, config_entries.ConfigEntry]
        fetch_bananas: Any
        fetch_baskets_for_location: Any
        fetch_bells: Any
        fetch_buddies: Any
        fetch_csrf: Any
        fetch_food_share_points_for_location: Any
        fetch_global_statistics: Any
        fetch_own_baskets: Any
        fetch_pickups: Any
        fetch_region_statistics: Any
        fetch_unread_messages: Any
        fetch_user_profile: Any
        fetch_user_statistics: Any
        password: str
        user_id: str | None
        _last_stats_update: datetime | None
        _is_first_update: bool
        _2fa_pending: bool
        session: aiohttp.ClientSession

    async def _fetch_all_data(self) -> dict[str, Any]:
        """Fetch all data for all locations."""
        now = datetime.now()
        fetch_stats = (
            self._last_stats_update is None
            or (now - self._last_stats_update) > timedelta(days=1)
            or self._is_first_update
        )

        task_keys = [
            "messages",
            "bells",
            "pickups",
            "own_baskets",
        ]
        account_tasks = [
            self.fetch_unread_messages(),
            self.fetch_bells(),
            self.fetch_pickups(),
            self.fetch_own_baskets(),
        ]

        if fetch_stats:
            stats_keys = ["global_stats", "user_stats", "profile", "bananas", "buddies"]
            task_keys.extend(stats_keys)
            account_tasks.extend(
                [
                    self.fetch_global_statistics(),
                    self.fetch_user_statistics(),
                    self.fetch_user_profile(),
                    self.fetch_bananas(),
                    self.fetch_buddies(),
                ]
            )

        account_results = await asyncio.gather(
            *account_tasks,
            return_exceptions=True,
        )

        keyed_results = dict(zip(task_keys, account_results, strict=True))

        # Update cache or use cached stats
        if fetch_stats:
            self._last_stats_update = now
            for key in ["global_stats", "user_stats", "profile", "bananas", "buddies"]:
                self._cached_stats[key] = keyed_results.get(key, {})
        else:
            for key, val in self._cached_stats.items():
                keyed_results[key] = val

        profile = keyed_results.get("profile", {})
        if isinstance(profile, dict):
            self.region_id = profile.get("regionId")

        if self.region_id:
            if fetch_stats:
                r_stats = await self.fetch_region_statistics(self.region_id)
                self._cached_stats["region_stats"] = r_stats
                keyed_results["region_stats"] = r_stats
            else:
                keyed_results["region_stats"] = self._cached_stats.get(
                    "region_stats", {}
                )
        else:
            keyed_results["region_stats"] = {}

        for res in account_results:
            if isinstance(res, AuthenticationFailed):
                raise res

        (
            messages,
            bells,
            pickups,
            own_baskets,
            g_stats,
            u_stats,
            prof,
            bananas,
            buddies,
            r_stats,
        ) = self._normalize_account_results(keyed_results)

        location_data: dict[str, list[dict[str, Any]]] = {}
        task_meta: list[tuple[str, int]] = []
        location_tasks: list[Any] = []

        for entry_id, entry in self.entries.items():
            locs = get_locations_from_entry(entry)
            location_data[entry_id] = [{"baskets": [], "fairteiler": []} for _ in locs]
            for idx, loc in enumerate(locs):
                task_meta.append((entry_id, idx))
                location_tasks.append(
                    self.fetch_location_data(
                        entry_id,
                        loc["latitude"],
                        loc["longitude"],
                        loc.get("distance", 7),
                    )
                )

        location_results = await asyncio.gather(*location_tasks, return_exceptions=True)
        for (entry_id, idx), res in zip(task_meta, location_results, strict=True):
            if isinstance(res, AuthenticationFailed):
                raise res
            if isinstance(res, dict):
                location_data[entry_id][idx] = res
            elif isinstance(res, Exception):
                _LOGGER.error(
                    "Error fetching location data for entry %s location %d: %s",
                    entry_id,
                    idx,
                    res,
                )

        self._is_first_update = False

        return {
            "account": {
                "messages": messages,
                "bells": bells,
                "pickups": pickups,
                "own_baskets": own_baskets,
                "global_stats": g_stats,
                "user_stats": u_stats,
                "profile": prof,
                "bananas": bananas,
                "buddies": buddies,
                "region_stats": r_stats,
            },
            "locations": location_data,
        }

    async def fetch_location_data(
        self, entry_id: str, lat: float, lon: float, dist: float
    ) -> dict[str, Any]:
        """Fetch baskets and fairteiler for a specific location."""
        results = await asyncio.gather(
            self.fetch_baskets_for_location(entry_id, lat, lon, dist),
            self.fetch_food_share_points_for_location(lat, lon, dist),
            return_exceptions=True,
        )

        for res in results:
            if isinstance(res, AuthenticationFailed):
                raise res

        baskets: Any
        fairteiler: Any
        baskets, fairteiler = [
            (r if not isinstance(r, Exception) else []) for r in results
        ]
        return {"baskets": baskets, "fairteiler": fairteiler}

    async def login(self, totp: str | None = None) -> bool | str:
        """Login to Foodsharing API. Returns True on success, '2fa_required' if TOTP needed, False otherwise."""
        try:
            async with asyncio.timeout(30):
                # 1. Check if we already have a session BEFORE hitting /login
                # Only clear cookies on an explicit 401 from /api/users/current;
                # never wipe a valid rememberMe session on transient 5xx/429/403/network errors.
                last_check_status: int | None = None
                for attempt in range(3):
                    try:
                        current_url = f"{self.base_url}/api/users/current"
                        auth_headers = self.authenticated_headers
                        _LOGGER.debug(
                            "Attempt %d: Checking session at %s (Token detected: %s)",
                            attempt + 1,
                            current_url,
                            "Yes" if "X-CSRF-Token" in auth_headers else "No",
                        )
                        async with self.session.get(
                            current_url,
                            headers=auth_headers,
                            timeout=aiohttp.ClientTimeout(total=10),
                        ) as current_resp:
                            last_check_status = current_resp.status
                            _LOGGER.debug(
                                "Session check status: %s", current_resp.status
                            )
                            if current_resp.status == 200:
                                current_data = await current_resp.json()
                                if current_data and "id" in current_data:
                                    _LOGGER.debug(
                                        "Session is VALID for user %s. Login successful.",
                                        current_data["id"],
                                    )
                                    self.user_id = str(current_data["id"])
                                    self._2fa_pending = False
                                    await self.async_save_session()
                                    return True
                            elif current_resp.status == 401:
                                _LOGGER.debug(
                                    "Session check returned 401; cookie is expired/invalid."
                                )
                                break
                            else:
                                if attempt < 2:
                                    wait_time = (attempt + 1) * 3
                                    _LOGGER.debug(
                                        "Session check transient status %s, jar has %d cookies. Retrying in %ds...",
                                        current_resp.status,
                                        len(list(self.session.cookie_jar)),
                                        wait_time,
                                    )
                                    await asyncio.sleep(wait_time)
                                    continue
                    except Exception as err:
                        _LOGGER.debug(
                            "Session check exception (attempt %d): %s", attempt + 1, err
                        )
                        if attempt < 2:
                            await asyncio.sleep((attempt + 1) * 3)
                            continue

                # 2. Only clear existing session cookies when the backend explicitly rejected them (401).
                # Transient errors (5xx/429/403/timeout) must NOT destroy a valid rememberMe session.
                has_session_cookie = any(
                    c.key == SESSION_COOKIE for c in self.session.cookie_jar
                )
                if has_session_cookie and last_check_status != 401:
                    _LOGGER.warning(
                        "Session validation inconclusive (status=%s); preserving existing cookies to avoid unnecessary re-login/2FA.",
                        last_check_status,
                    )
                    return False
                if has_session_cookie and last_check_status == 401:
                    _LOGGER.debug(
                        "Session cookie (%s) rejected with 401. Clearing stale cookies and attempting fresh login.",
                        SESSION_COOKIE,
                    )
                    # Clear for all common foodsharing domains
                    for d in [
                        "foodsharing.de",
                        "www.foodsharing.de",
                        "beta.foodsharing.de",
                        "foodsharing.at",
                        "www.foodsharing.at",
                        "beta.foodsharing.at",
                        "foodsharing.ch",
                        "www.foodsharing.ch",
                        "beta.foodsharing.ch",
                    ]:
                        self.session.cookie_jar.clear_domain(d)

                # 3. Fetch fresh CSRF token from /login before POST login
                _LOGGER.debug(
                    "Attempting fresh login for %s. Fetching CSRF token from /login first.",
                    mask_email(self.email),
                )
                await self.fetch_csrf()

                # 3. Attempt login
                totp_clean = (
                    "".join(str(totp).split()).replace("-", "") if totp else None
                )
                login_payload = {
                    "email": self.email,
                    "password": self.password,
                    "rememberMe": True,
                }
                if totp_clean:
                    login_payload["code"] = totp_clean

                login_url = f"{self.base_url}/api/login"
                _LOGGER.debug(
                    "Attempting login for %s (TOTP: %s)",
                    mask_email(self.email),
                    "Yes" if totp_clean else "No",
                )
                async with self.session.post(
                    login_url, json=login_payload, headers=self.authenticated_headers
                ) as response:
                    body = None
                    try:
                        body = await response.json()
                    except Exception:
                        await response.text()

                    message = str(body.get("message", "")) if isinstance(body, dict) else ""
                    is_2fa = (
                        response.status in (403, 401)
                        and isinstance(body, dict)
                        and (
                            body.get("code") == "2fa_required"
                            or "2FA required" in message
                            or (response.status == 403 and not totp_clean)
                        )
                    )

                    if is_2fa:
                        self._2fa_pending = True
                        _LOGGER.debug("Login required 2FA challenge")
                        return "2fa_required"

                    if response.status == 200:
                        _LOGGER.debug("Login successful (200 OK)")
                        user_id = None
                        if isinstance(body, dict):
                            user_id = body.get("id") or (body.get("user") or {}).get(
                                "id"
                            )

                        if not user_id:
                            # /api/login answers with an empty body (respondOK()), so the
                            # user id has to be resolved separately.
                            try:
                                async with self.session.get(
                                    f"{self.base_url}/api/users/current",
                                    headers=self.authenticated_headers,
                                ) as current_resp:
                                    if current_resp.status == 200:
                                        current_data = await current_resp.json()
                                        user_id = current_data.get("id")
                                    else:
                                        _LOGGER.warning(
                                            "Login returned 200 but %s/api/users/current answered %s: %s",
                                            self.base_url,
                                            current_resp.status,
                                            summarize_http_error(
                                                await current_resp.text()
                                            ),
                                        )
                            except Exception as err:
                                _LOGGER.warning(
                                    "Login returned 200 but resolving the user id failed: %s",
                                    format_exception(err),
                                )

                        if user_id:
                            self.user_id = str(user_id)
                            self._2fa_pending = False
                            await self.async_save_session()
                            return True

                    if response.status == 409:
                        _LOGGER.error(
                            "Login failed for %s: account is not activated yet",
                            mask_email(self.email),
                        )
                    elif response.status == 429:
                        _LOGGER.warning(
                            "Login failed for %s: rate limited by the backend, will retry later",
                            mask_email(self.email),
                        )
                    else:
                        summary = (
                            summarize_http_error(json.dumps(body))
                            if isinstance(body, (dict, list))
                            else summarize_http_error(
                                str(body) if body is not None else None
                            )
                        )
                        _LOGGER.warning(
                            "Login failed for %s: %s %s",
                            mask_email(self.email),
                            response.status,
                            summary,
                        )
                    return False
        except Exception as e:
            _LOGGER.error(
                "Error during login for %s: %s",
                mask_email(self.email),
                format_exception(e),
            )
            return False
        return False
