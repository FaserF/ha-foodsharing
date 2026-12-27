import logging
from typing import Any

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol  # type: ignore[no-redef]
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .config_flow_base import BaseConfigFlow
from .config_flow_constants import (
    LOGIN_ERRORS,
    _location_to_dict,
    _normalize_totp,
    _validate_credentials,
    persist_validated_session,
)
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
    DOMAIN,
)
from .helpers import mask_email

_LOGGER = logging.getLogger(__name__)


async def validate_credentials(
    hass: HomeAssistant,
    email: str,
    password: str,
    totp: str | None = None,
    use_beta: bool = False,
    domain: str = "foodsharing_de",
    *,
    persist_session: bool = False,
) -> str | bool | dict[str, Any]:
    """Validate credentials using an isolated HA client session."""
    session = async_create_clientsession(hass, auto_cleanup=False)
    try:
        res = await _validate_credentials(
            session, email, password, totp, use_beta, domain
        )
        if persist_session and isinstance(res, str) and res not in LOGIN_ERRORS:
            await persist_validated_session(hass, email, session, res)
        return res
    finally:
        session.detach()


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
            domain = self._user_input.get(CONF_DOMAIN, "foodsharing_de")

            res = await validate_credentials(
                self.hass, email, password, use_beta=use_beta, domain=domain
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

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle reconfiguration of credentials and connection settings."""
        entry = self._get_reconfigure_entry()
        current = {**entry.data, **entry.options}
        errors: dict[str, str] = {}

        if user_input is not None:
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
                self._user_input = {**entry.data, **user_input}
                return await self.async_step_totp()
            elif not res:
                errors["base"] = "invalid_auth"
            else:
                new_data = {**entry.data, **user_input}
                new_data.pop(CONF_TOTP, None)
                return self.async_update_reload_and_abort(
                    entry,
                    title="Foodsharing",
                    data=new_data,
                    reason="reconfigure_successful",
                )

        data_schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=current.get(CONF_EMAIL, "")): str,
                vol.Required(
                    CONF_PASSWORD, default=current.get(CONF_PASSWORD, "")
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=current.get(CONF_SCAN_INTERVAL, 2)
                ): cv.positive_int,
                vol.Optional(
                    CONF_KEYWORDS, default=current.get(CONF_KEYWORDS, "")
                ): str,
                vol.Required(
                    CONF_DOMAIN, default=current.get(CONF_DOMAIN, "foodsharing_de")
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
                vol.Optional(
                    CONF_USE_BETA_API, default=current.get(CONF_USE_BETA_API, False)
                ): bool,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=data_schema,
            description_placeholders={CONF_EMAIL: current.get(CONF_EMAIL, "")},
            errors=errors,
        )

    async def async_step_totp(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle 2FA (TOTP) step."""
        errors = {}
        if user_input is not None:
            try:
                code = _normalize_totp(user_input["code"]) or ""
                res = await validate_credentials(
                    self.hass,
                    self._user_input[CONF_EMAIL],
                    self._user_input[CONF_PASSWORD],
                    code,
                    self._user_input.get(CONF_USE_BETA_API, False),
                    self._user_input.get(CONF_DOMAIN, "foodsharing_de"),
                    persist_session=True,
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
                    if self.context.get("source") == config_entries.SOURCE_RECONFIGURE:
                        entry = self._get_reconfigure_entry()
                        new_data = {**entry.data, **self._user_input}
                        new_data.pop(CONF_TOTP, None)
                        return self.async_update_reload_and_abort(
                            entry,
                            title="Foodsharing",
                            data=new_data,
                            reason="reconfigure_successful",
                        )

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
            return await self.async_finish_with_privacy(title="Foodsharing", data=user_input)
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
