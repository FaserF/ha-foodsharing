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

from ..config_flow_base import BaseConfigFlow, BaseOptionsFlow
from ..const import (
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
from ..helpers import mask_email

_LOGGER = logging.getLogger(__name__)

# Results of validate_credentials() that map directly onto a form error key.
LOGIN_ERRORS = {"cannot_connect", "account_not_activated", "rate_limited"}


class OptionsFlowHandler(BaseOptionsFlow):  # type: ignore[misc]
    """Handle an options flow"""

    def __init__(self) -> None:
        """Initialize options flow."""
        self._locations: list[dict[str, Any]] = []
        self._user_input: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle options flow — credentials + primary location."""
        errors = {}
        if user_input is not None:
            new_email = user_input[CONF_EMAIL]
            new_password = user_input[CONF_PASSWORD]
            new_use_beta = user_input.get(CONF_USE_BETA_API, False)
            new_domain = user_input.get(CONF_DOMAIN, "foodsharing_de")

            options = {**self.config_entry.data, **self.config_entry.options}
            old_email = options.get(CONF_EMAIL)
            old_password = options.get(CONF_PASSWORD)
            old_use_beta = options.get(CONF_USE_BETA_API, False)
            old_domain = options.get(CONF_DOMAIN, "foodsharing_de")

            if (
                new_email != old_email
                or new_password != old_password
                or new_use_beta != old_use_beta
                or new_domain != old_domain
            ):
                is_valid = await validate_credentials(
                    self.hass,
                    new_email,
                    new_password,
                    use_beta=new_use_beta,
                    domain=new_domain,
                )
                if is_valid == "cannot_connect":
                    errors["base"] = "cannot_connect"
                elif isinstance(is_valid, dict) and is_valid.get("2fa_required"):
                    self._user_input = user_input
                    if CONF_LOCATION in user_input:
                        new_primary = _location_to_dict(user_input[CONF_LOCATION])
                        options = {
                            **self.config_entry.data,
                            **self.config_entry.options,
                        }
                        existing_locs = list(options.get(CONF_LOCATIONS, []))
                        if existing_locs:
                            existing_locs[0] = new_primary
                        else:
                            existing_locs = [new_primary]
                        self._locations = existing_locs
                    return await self.async_step_totp()
                elif not is_valid:
                    errors["base"] = "invalid_auth"

            if not errors:
                self._user_input = dict(user_input)
                if CONF_LOCATION in user_input:
                    new_primary = _location_to_dict(user_input[CONF_LOCATION])
                    # Merge primary location into existing options state
                    options = {**self.config_entry.data, **self.config_entry.options}
                    existing_locs = list(options.get(CONF_LOCATIONS, []))
                    if existing_locs:
                        existing_locs[0] = new_primary
                    else:
                        existing_locs = [new_primary]
                    self._locations = existing_locs
                return await self.async_step_manage_locations()

        options = {**self.config_entry.data, **self.config_entry.options}

        existing_locations: list[dict] = options.get(CONF_LOCATIONS, [])
        primary = existing_locations[0] if existing_locations else {}

        options_schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=options.get(CONF_EMAIL, "")): str,
                vol.Required(
                    CONF_PASSWORD, default=options.get(CONF_PASSWORD, "")
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_LOCATION,
                    default={
                        "latitude": primary.get(
                            "latitude",
                            options.get(CONF_LATITUDE_FS, self.hass.config.latitude),
                        ),
                        "longitude": primary.get(
                            "longitude",
                            options.get(CONF_LONGITUDE_FS, self.hass.config.longitude),
                        ),
                        "radius": primary.get("distance", options.get(CONF_DISTANCE, 7))
                        * 1000,
                    },
                ): selector.LocationSelector(
                    selector.LocationSelectorConfig(radius=True)
                ),
                vol.Optional(
                    CONF_KEYWORDS, default=options.get(CONF_KEYWORDS, "")
                ): str,
                vol.Required(
                    CONF_SCAN_INTERVAL, default=options.get(CONF_SCAN_INTERVAL, 2)
                ): cv.positive_int,
                vol.Required(
                    CONF_DOMAIN, default=options.get(CONF_DOMAIN, "foodsharing_de")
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
                    CONF_USE_BETA_API, default=options.get(CONF_USE_BETA_API, False)
                ): bool,
            }
        )

        return self.async_show_form(
            step_id="init", data_schema=options_schema, errors=errors
        )

    async def async_step_totp(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle 2FA (TOTP) step for options."""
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
                    self._user_input.get(CONF_DOMAIN, "foodsharing_de"),
                )
                if isinstance(res, str) and res in LOGIN_ERRORS:
                    errors["base"] = res
                elif not res or (isinstance(res, dict) and res.get("2fa_required")):
                    errors["base"] = "invalid_totp"
                else:
                    return await self.async_step_manage_locations()
            except Exception as err:
                _LOGGER.exception(
                    "Unexpected error in options async_step_totp: %s", err
                )
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="totp",
            data_schema=vol.Schema(
                {
                    vol.Required("code"): str,
                }
            ),
            errors=errors,
        )

    async def async_step_manage_locations(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask whether to add another location or finish."""
        if user_input is not None:
            removals = user_input.get("remove_locations", [])
            if removals:
                self._locations = [
                    loc
                    for i, loc in enumerate(self._locations)
                    if str(i) not in removals
                ]

            if user_input.get("add_another"):
                return await self.async_step_extra_location_option()
            return self._finish_options()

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
            step_id="manage_locations",
            description_placeholders={
                "count": str(len(self._locations)),
            },
            data_schema=vol.Schema(schema_dict),
        )

    async def async_step_extra_location_option(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Show a location picker for an additional location in options."""
        if user_input is not None:
            if CONF_LOCATION in user_input:
                self._locations.append(_location_to_dict(user_input[CONF_LOCATION]))
            return await self.async_step_manage_locations()

        return self.async_show_form(
            step_id="extra_location_option",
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

    def _finish_options(self) -> config_entries.ConfigFlowResult:
        """Finalize the options entry."""
        user_input = dict(self._user_input)
        user_input.pop(CONF_LOCATION, None)

        if self._locations:
            primary = self._locations[0]
            user_input[CONF_LATITUDE_FS] = primary["latitude"]
            user_input[CONF_LONGITUDE_FS] = primary["longitude"]
            user_input[CONF_DISTANCE] = primary["distance"]

        user_input[CONF_LOCATIONS] = self._locations

        # Check if email changed and update config entry data/unique_id
        current_email = self.config_entry.data.get(CONF_EMAIL)
        new_email = user_input.get(CONF_EMAIL)

        if new_email and new_email != current_email:
            new_unique_id = new_email.lower()
            # Check for unique_id collisions
            existing_entry = next(
                (
                    e
                    for e in self.hass.config_entries.async_entries(DOMAIN)
                    if e.unique_id == new_unique_id
                    and e.entry_id != self.config_entry.entry_id
                ),
                None,
            )
            if existing_entry:
                _LOGGER.error(
                    "Cannot change email to %s: another entry already exists for this account",
                    mask_email(new_email),
                )
                # We return an abort here because we can't update unique_id to a duplicate
                return self.async_abort(reason="already_configured")

            _LOGGER.debug(
                "Email changed from %s to %s, updating config entry",
                mask_email(current_email),
                mask_email(new_email),
            )
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, **user_input},
                unique_id=new_unique_id,
            )
            # We return an empty entry because we updated the main entry directly
            return self.async_create_entry(title="", data={})

        return self.async_create_entry(title="", data=user_input)
