"""Tests for Foodsharing options flow."""

from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from custom_components.foodsharing.const import (
    CONF_DOMAIN,
    CONF_EMAIL,
    CONF_KEYWORDS,
    CONF_LOCATION,
    CONF_LOCATIONS,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USE_BETA_API,
    DOMAIN,
)
from custom_components.foodsharing.flows.options import OptionsFlowHandler


def _make_flow(entry_data=None, entry_options=None, other_entries=None):
    entry = MagicMock()
    entry.entry_id = "entry_1"
    entry.unique_id = "user@example.com"
    entry.data = entry_data or {
        CONF_EMAIL: "user@example.com",
        CONF_PASSWORD: "secret",
        CONF_LOCATIONS: [{"latitude": 52.5, "longitude": 13.4, "distance": 7}],
    }
    entry.options = entry_options or {}

    flow = OptionsFlowHandler()
    flow.hass = MagicMock()
    flow.hass.config.latitude = 52.52
    flow.hass.config.longitude = 13.405
    flow.hass.config_entries.async_entries.return_value = [
        entry,
        *(other_entries or []),
    ]
    return flow, entry


@pytest.mark.asyncio
async def test_options_init_show_form_and_manage_locations():
    """Test showing init form, editing locations, adding/removing, and saving."""
    flow, entry = _make_flow()
    with patch.object(
        OptionsFlowHandler,
        "config_entry",
        new_callable=PropertyMock,
        return_value=entry,
    ):
        res = await flow.async_step_init(None)
        assert res["type"] == "form"
        assert res["step_id"] == "init"

        # Unchanged credentials -> proceeds directly to manage_locations
        res = await flow.async_step_init(
            {
                CONF_EMAIL: "user@example.com",
                CONF_PASSWORD: "secret",
                CONF_LOCATION: {"latitude": 52.6, "longitude": 13.5, "radius": 5000},
                CONF_KEYWORDS: "bread",
                CONF_SCAN_INTERVAL: 5,
                CONF_DOMAIN: "foodsharing_de",
                CONF_USE_BETA_API: False,
            }
        )
        assert res["type"] == "form"
        assert res["step_id"] == "manage_locations"

        # Add another location
        res = await flow.async_step_manage_locations({"add_another": True})
        assert res["type"] == "form"
        assert res["step_id"] == "extra_location_option"

        res = await flow.async_step_extra_location_option(None)
        assert res["step_id"] == "extra_location_option"

        res = await flow.async_step_extra_location_option(
            {CONF_LOCATION: {"latitude": 48.1, "longitude": 11.5, "radius": 10000}}
        )
        assert res["step_id"] == "manage_locations"
        assert len(flow._locations) == 2

        # Remove first location and finish
        res = await flow.async_step_manage_locations(
            {"remove_locations": ["0"], "add_another": False}
        )
        assert res["type"] == "create_entry"
        assert res["data"][CONF_LOCATIONS] == [
            {"latitude": 48.1, "longitude": 11.5, "distance": 10}
        ]
        assert res["data"][CONF_KEYWORDS] == "bread"


@pytest.mark.asyncio
async def test_options_credential_change_errors_and_2fa():
    """Test credential validation errors and 2FA flow in options."""
    flow, entry = _make_flow()
    payload = {
        CONF_EMAIL: "user@example.com",
        CONF_PASSWORD: "new_password",
        CONF_LOCATION: {"latitude": 52.5, "longitude": 13.4, "radius": 7000},
        CONF_SCAN_INTERVAL: 2,
    }
    with patch.object(
        OptionsFlowHandler,
        "config_entry",
        new_callable=PropertyMock,
        return_value=entry,
    ):
        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value="cannot_connect",
        ):
            res = await flow.async_step_init(payload)
            assert res["errors"]["base"] == "cannot_connect"

        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value=False,
        ):
            res = await flow.async_step_init(payload)
            assert res["errors"]["base"] == "invalid_auth"

        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value={"2fa_required": True},
        ):
            res = await flow.async_step_init(payload)
            assert res["step_id"] == "totp"

        # Show TOTP form
        res = await flow.async_step_totp(None)
        assert res["step_id"] == "totp"

        # Invalid TOTP
        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value=False,
        ):
            res = await flow.async_step_totp({"code": "000000"})
            assert res["errors"]["base"] == "invalid_totp"

        # Rate limited on TOTP
        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value="rate_limited",
        ):
            res = await flow.async_step_totp({"code": "000000"})
            assert res["errors"]["base"] == "rate_limited"

        # Unexpected exception on TOTP
        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            side_effect=RuntimeError("boom"),
        ):
            res = await flow.async_step_totp({"code": "000000"})
            assert res["errors"]["base"] == "unknown"

        # Valid TOTP
        with patch(
            "custom_components.foodsharing.flows.options.validate_credentials",
            return_value=True,
        ):
            res = await flow.async_step_totp({"code": "123456"})
            assert res["step_id"] == "manage_locations"


@pytest.mark.asyncio
async def test_options_email_change_collision_and_update():
    """Test changing email checks unique_id collision and updates config entry."""
    other = MagicMock()
    other.entry_id = "entry_2"
    other.unique_id = "taken@example.com"
    flow, entry = _make_flow(other_entries=[other])

    with patch.object(
        OptionsFlowHandler,
        "config_entry",
        new_callable=PropertyMock,
        return_value=entry,
    ):
        flow._user_input = {CONF_EMAIL: "taken@example.com", CONF_PASSWORD: "secret"}
        flow._locations = [{"latitude": 52.5, "longitude": 13.4, "distance": 7}]
        res = flow._finish_options()
        assert res["type"] == "abort"
        assert res["reason"] == "already_configured"

        flow._user_input = {CONF_EMAIL: "New@Example.com", CONF_PASSWORD: "secret"}
        res = flow._finish_options()
        assert res["type"] == "create_entry"
        flow.hass.config_entries.async_update_entry.assert_called_once()
        assert (
            flow.hass.config_entries.async_update_entry.call_args.kwargs["unique_id"]
            == "new@example.com"
        )
        assert DOMAIN == "foodsharing"
