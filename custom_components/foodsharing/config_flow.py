import logging
from typing import Any

import aiohttp

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .config_flow_base import BaseConfigFlow, BaseOptionsFlow
from .const import (
    CONF_DISTANCE,
    CONF_DOMAIN,
    CONF_EMAIL,
    CONF_KEYWORDS,
    CONF_LATITUDE_FS,
    CONF_LOCATION,
    CONF_LOCATIONS,
    CONF_LONGITUDE_FS,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_TOTP,
    CONF_USE_BETA_API,
    CSRF_COOKIE,
    DOMAIN,
)
from .helpers import mask_email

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
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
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
            # The backend hands out the CSRF token as a (non-HttpOnly) cookie
            csrf_token_val = None
            for cookie in session.cookie_jar:
                if cookie.key == CSRF_COOKIE:
                    csrf_token_val = cookie.value
                    break

            if csrf_token_val:
                headers["X-CSRF-Token"] = csrf_token_val

        if not totp:
            # Check if we accidentally already have a session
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
                except Exception:
                    pass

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
                    except Exception:
                        pass

                _LOGGER.debug(
                    "Login successful for %s, user_id: %s",
                    mask_email(email),
                    user_id,
                )
                return str(user_id) if user_id else "unknown_user"

            elif response.status == 409:
                _LOGGER.warning(
                    "Login failed for %s: account is not activated", mask_email(email)
                )
                return "account_not_activated"

            elif response.status == 429:
                _LOGGER.warning(
                    "Login failed for %s: rate limited by the backend",
                    mask_email(email),
                )
                return "rate_limited"

            elif response.status >= 500:
                body = await response.text()
                _LOGGER.warning(
                    "Login failed for %s: backend error %s: %s",
                    mask_email(email),
                    response.status,
                    body[:200],
                )
                return "cannot_connect"

            elif response.status in (400, 401, 403):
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
                        body,
                    )
                except Exception:
                    text = await response.text()
                    _LOGGER.warning(
                        "Login failed (%s) for %s with non-JSON body: %s",
                        response.status,
                        mask_email(email),
                        text,
                    )
                return False
            else:
                body = await response.text()
                _LOGGER.warning(
                    "Login failed with status %s for %s: %s",
                    response.status,
                    mask_email(email),
                    body,
                )
                return False
    except (TimeoutError, aiohttp.ClientError) as err:
        _LOGGER.error(
            "Error validating credentials for %s (network/timeout): %s",
            mask_email(email),
            err,
        )
        return "cannot_connect"
    except Exception as err:
        _LOGGER.exception(
            "Unexpected error validating credentials for %s: %s",
            mask_email(email),
            err,
        )
        return False
    return False


def _location_to_dict(location: dict[str, Any]) -> dict[str, Any]:
    """Convert a HA LocationSelector value to our storage format."""
    lat = location.get("latitude", 0)
    lon = location.get("longitude", 0)
    radius_meters = location.get("radius", 7000)
    dist = round(radius_meters / 1000.0, 1)
    return {"latitude": lat, "longitude": lon, "distance": dist}


class FoodsharingConfigFlow(BaseConfigFlow, domain=DOMAIN):  # type: ignore[call-arg, misc]
    """Handle a config flow for Foodsharing."""

    VERSION = 5

    def __init__(self) -> None:
        """Initialize config flow."""
        self._user_input: dict[str, Any] = {}
        self._locations: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial step: credentials + first location."""
        errors = {}

        if user_input is not None:
            try:
                email = user_input[CONF_EMAIL]
                password = user_input[CONF_PASSWORD]
                use_beta = user_input.get(CONF_USE_BETA_API, False)
                domain = user_input.get(CONF_DOMAIN, "foodsharing_de")

                res = await validate_credentials(
                    self.hass, email, password, use_beta=use_beta, domain=domain
                )
                if isinstance(res, str) and res in LOGIN_ERRORS:
                    errors["base"] = res
                elif isinstance(res, dict) and res.get("2fa_required"):
                    self._user_input = user_input
                    return await self.async_step_totp()
                elif not res:
                    errors["base"] = "invalid_auth"
                else:
                    self._user_input = dict(user_input)
                    if CONF_LOCATION in user_input:
                        self._locations = [_location_to_dict(user_input[CONF_LOCATION])]
                    return await self.async_step_add_location()
            except Exception as err:
                _LOGGER.exception("Unexpected error in async_step_user: %s", err)
                errors["base"] = "unknown"

        data_schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_LOCATION,
                    default={
                        "latitude": self.hass.config.latitude,
                        "longitude": self.hass.config.longitude,
                        "radius": 7000,
                    },
                ): selector.LocationSelector(
                    selector.LocationSelectorConfig(radius=True)
                ),
                vol.Optional(CONF_KEYWORDS, default=""): str,
                vol.Required(CONF_SCAN_INTERVAL, default=2): cv.positive_int,
                vol.Required(
                    CONF_DOMAIN, default="foodsharing_de"
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value="foodsharing_de", label="foodsharing.de"
                            ),
                            selector.SelectOptionDict(
                                value="foodsharing_at", label="foodsharing.at"
                            ),
                            selector.SelectOptionDict(
                                value="foodsharing_ch", label="foodsharing.ch"
                            ),
                        ],
                        translation_key="domain",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_USE_BETA_API, default=False): bool,
            },
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle re-authentication."""
        self._user_input = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm re-authentication."""
        errors = {}
        if user_input is not None:
            email = self._user_input[CONF_EMAIL]
            password = user_input[CONF_PASSWORD]
            use_beta = self._user_input.get(CONF_USE_BETA_API, False)

            res = await validate_credentials(
                self.hass, email, password, use_beta=use_beta
            )
            if isinstance(res, str) and res in LOGIN_ERRORS:
                errors["base"] = res
            elif isinstance(res, dict) and res.get("2fa_required"):
                self._user_input[CONF_PASSWORD] = password
                return await self.async_step_totp()
            elif not res:
                errors["base"] = "invalid_auth"
            else:
                new_data = {**self._user_input, CONF_PASSWORD: password}
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data=new_data
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
            description_placeholders={CONF_EMAIL: self._user_input[CONF_EMAIL]},
            errors=errors,
        )

    async def async_step_totp(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle 2FA (TOTP) step."""
        errors = {}
        if user_input is not None:
            try:
                code = user_input["code"]
                res = await validate_credentials(
                    self.hass,
                    self._user_input[CONF_EMAIL],
                    self._user_input[CONF_PASSWORD],
                    code,
                    self._user_input.get(CONF_USE_BETA_API, False),
                )
                if isinstance(res, str) and res in LOGIN_ERRORS:
                    errors["base"] = res
                elif not res or (isinstance(res, dict) and res.get("2fa_required")):
                    errors["base"] = "invalid_totp"
                else:
                    if self.context.get("source") == config_entries.SOURCE_REAUTH:
                        entry = self._get_reauth_entry()
                        new_data = {**self._user_input}
                        new_data.pop(CONF_TOTP, None)
                        return self.async_update_reload_and_abort(entry, data=new_data)

                    if CONF_LOCATION in self._user_input:
                        self._locations = [
                            _location_to_dict(self._user_input[CONF_LOCATION])
                        ]
                    return await self.async_step_add_location()
            except Exception as err:
                _LOGGER.exception("Unexpected error in async_step_totp: %s", err)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="totp",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors,
        )

    async def async_step_add_location(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask whether to add another location."""
        if user_input is not None:
            removals = user_input.get("remove_locations", [])
            if removals:
                self._locations = [
                    loc
                    for i, loc in enumerate(self._locations)
                    if str(i) not in removals
                ]

            if user_input.get("add_another"):
                return await self.async_step_extra_location()
            return await self._async_finish_setup()

        remove_options = []
        for i, loc in enumerate(self._locations):
            lat, lon, dist = (
                loc.get("latitude"),
                loc.get("longitude"),
                loc.get("distance"),
            )
            remove_options.append(
                selector.SelectOptionDict(
                    value=str(i), label=f"#{i + 1}: {lat}, {lon} ({dist}km)"
                )
            )

        schema_dict: dict[Any, Any] = {vol.Required("add_another", default=False): bool}
        if remove_options:
            schema_dict[vol.Optional("remove_locations")] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=remove_options,
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )

        return self.async_show_form(
            step_id="add_location",
            data_schema=vol.Schema(schema_dict),
        )

    async def async_step_extra_location(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Show a location picker for an additional location."""
        if user_input is not None:
            if CONF_LOCATION in user_input:
                self._locations.append(_location_to_dict(user_input[CONF_LOCATION]))
            return await self.async_step_add_location()

        return self.async_show_form(
            step_id="extra_location",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_LOCATION,
                        default={
                            "latitude": self.hass.config.latitude,
                            "longitude": self.hass.config.longitude,
                            "radius": 7000,
                        },
                    ): selector.LocationSelector(
                        selector.LocationSelectorConfig(radius=True)
                    ),
                }
            ),
        )

    async def _async_finish_setup(self) -> config_entries.ConfigFlowResult:
        """Finish the setup flow after validation."""
        try:
            user_input = dict(self._user_input)
            email = user_input[CONF_EMAIL]

            user_input.pop(CONF_LOCATION, None)

            if self._locations:
                primary = self._locations[0]
                user_input[CONF_LATITUDE_FS] = primary["latitude"]
                user_input[CONF_LONGITUDE_FS] = primary["longitude"]
                user_input[CONF_DISTANCE] = primary["distance"]

            user_input[CONF_LOCATIONS] = self._locations
            user_input.pop(CONF_TOTP, None)

            unique_id = email.lower()
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()

            _LOGGER.debug(
                "Initialized new foodsharing entry for: %s",
                mask_email(email),
            )
            return await self.async_finish_with_privacy(title=email, data=user_input)
        except Exception as err:
            _LOGGER.exception("Unexpected error in _async_finish_setup: %s", err)
            raise

    @staticmethod
    @callback  # type: ignore[untyped-decorator]
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Create the options flow."""
        return OptionsFlowHandler()



from .flows.options import OptionsFlowHandler  # noqa: E402, F401
