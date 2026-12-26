"""Credential validation and location helpers for Foodsharing config flow."""

import logging
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import CSRF_COOKIE
from .helpers import format_exception, mask_email, summarize_http_error

_LOGGER = logging.getLogger(__name__)

# Results of validate_credentials() that map directly onto a form error key.
LOGIN_ERRORS = {"cannot_connect", "account_not_activated", "rate_limited"}


async def validate_credentials(
    hass: HomeAssistant,
    email: str,
    password: str,
    totp: str | None = None,
    use_beta: bool = False,
    domain: str = "foodsharing_de",
) -> str | bool | dict[str, Any]:
    """Validate the user credentials against the foodsharing API.

    Uses an isolated session with its own cookie jar: the shared HA session is
    used by the running coordinator, and clearing cookies there would drop its
    live login.
    """
    session = async_create_clientsession(hass, auto_cleanup=False)
    try:
        return await _validate_credentials(
            session, email, password, totp, use_beta, domain
        )
    finally:
        session.detach()


async def _validate_credentials(
    session: aiohttp.ClientSession,
    email: str,
    password: str,
    totp: str | None = None,
    use_beta: bool = False,
    domain: str = "foodsharing_de",
) -> str | bool | dict[str, Any]:
    """Run the login flow against the foodsharing API."""
    base_domain = "foodsharing.de"
    if domain == "foodsharing_at":
        base_domain = "foodsharing.at"
    elif domain == "foodsharing_ch":
        base_domain = "foodsharing.ch"

    base_url = f"https://beta.{base_domain}" if use_beta else f"https://{base_domain}"
    login_url = f"{base_url}/api/login"
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
    )
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }
    timeout = aiohttp.ClientTimeout(total=15)

    try:
        # Get CSRF token by hitting /login first
        async with session.get(
            f"{base_url}/login", headers={"User-Agent": user_agent}, timeout=timeout
        ) as login_page:
            await login_page.text()
            csrf_token_val = None
            for cookie in session.cookie_jar:
                if cookie.key == CSRF_COOKIE:
                    csrf_token_val = cookie.value
                    break

            if csrf_token_val:
                headers["X-CSRF-Token"] = csrf_token_val

        if not totp:
            current_url = f"{base_url}/api/users/current"
            async with session.get(
                current_url, headers=headers, timeout=timeout
            ) as current_resp:
                if current_resp.status == 200:
                    current_data = await current_resp.json()
                    if isinstance(current_data, dict) and "id" in current_data:
                        _LOGGER.debug(
                            "Found existing session for user %s", current_data["id"]
                        )
                        return str(current_data["id"])
    except Exception as err:
        _LOGGER.debug("Initial setup check failed or timed out: %s", err)

    try:
        login_payload = {"email": email, "password": password, "rememberMe": True}
        if totp:
            login_payload["code"] = totp

        _LOGGER.debug(
            "Attempting login for %s (TOTP: %s, Beta: %s)",
            mask_email(email),
            "Yes" if totp else "No",
            use_beta,
        )
        async with session.post(
            login_url, json=login_payload, timeout=timeout, headers=headers
        ) as response:
            if response.status == 200:
                body = None
                try:
                    body = await response.json()
                except Exception as err:
                    _LOGGER.debug("Failed to parse login JSON response: %s", err)

                user_id = None
                if isinstance(body, dict):
                    user_id = body.get("id") or (body.get("user") or {}).get("id")

                if not user_id:
                    try:
                        current_url = f"{base_url}/api/users/current"
                        async with session.get(
                            current_url, headers=headers, timeout=timeout
                        ) as current_resp:
                            if current_resp.status == 200:
                                current_data = await current_resp.json()
                                user_id = current_data.get("id")
                    except Exception as err:
                        _LOGGER.debug("Failed to fetch current user ID: %s", err)

                _LOGGER.debug(
                    "Login successful for %s, user_id: %s",
                    mask_email(email),
                    user_id,
                )
                return str(user_id) if user_id else "unknown_user"

            if response.status == 409:
                _LOGGER.warning(
                    "Login failed for %s: account is not activated", mask_email(email)
                )
                return "account_not_activated"

            if response.status == 429:
                _LOGGER.warning(
                    "Login failed for %s: rate limited by the backend",
                    mask_email(email),
                )
                return "rate_limited"

            if response.status >= 500:
                body = await response.text()
                _LOGGER.warning(
                    "Login failed for %s: backend error %s: %s",
                    mask_email(email),
                    response.status,
                    summarize_http_error(body),
                )
                return "cannot_connect"

            if response.status in (400, 401, 403):
                try:
                    body = await response.json()
                    is_2fa = isinstance(body, dict) and (
                        body.get("code") == "2fa_required"
                        or "2FA required" in body.get("message", "")
                        or (totp and "code" in body.get("message", ""))
                    )

                    if is_2fa:
                        _LOGGER.debug(
                            "2FA challenge for %s (TOTP provided: %s)",
                            mask_email(email),
                            "Yes" if totp else "No",
                        )
                        return {"2fa_required": True}
                    _LOGGER.warning(
                        "Login failed (%s) for %s: %s",
                        response.status,
                        mask_email(email),
                        summarize_http_error(str(body)),
                    )
                except Exception as err:
                    text = await response.text()
                    _LOGGER.warning(
                        "Login failed (%s) for %s with non-JSON body (%s): %s",
                        response.status,
                        mask_email(email),
                        format_exception(err),
                        summarize_http_error(text),
                    )
                return False

            body = await response.text()
            _LOGGER.warning(
                "Login failed with status %s for %s: %s",
                response.status,
                mask_email(email),
                summarize_http_error(body),
            )
            return False
    except (TimeoutError, aiohttp.ClientError) as err:
        _LOGGER.error(
            "Error validating credentials for %s (network/timeout): %s",
            mask_email(email),
            format_exception(err),
        )
        return "cannot_connect"
    except Exception as err:
        _LOGGER.exception(
            "Unexpected error validating credentials for %s: %s",
            mask_email(email),
            err,
        )
        return False


def _location_to_dict(location: dict[str, Any]) -> dict[str, Any]:
    """Convert a HA LocationSelector value to our storage format."""
    lat = location.get("latitude", 0)
    lon = location.get("longitude", 0)
    radius_meters = location.get("radius", 7000)
    dist = round(radius_meters / 1000.0, 1)
    return {"latitude": lat, "longitude": lon, "distance": dist}
