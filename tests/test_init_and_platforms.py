"""Tests for __init__.py services, unload, migration, and small platforms."""

import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.foodsharing import (
    async_migrate_entry,
    async_setup_entry,
    async_unload_entry,
    options_update_listener,
)
from custom_components.foodsharing.binary_sensor import (
    FoodsharingSleepingHatSensor,
)
from custom_components.foodsharing.binary_sensor import (
    async_setup_entry as bs_async_setup_entry,
)
from custom_components.foodsharing.const import (
    CONF_DISTANCE,
    CONF_EMAIL,
    CONF_LATITUDE_FS,
    CONF_LOCATIONS,
    CONF_LONGITUDE_FS,
    CONF_PASSWORD,
    DOMAIN,
)
from custom_components.foodsharing.update import (
    async_setup_entry as update_async_setup_entry,
)


def _make_mock_hass() -> MagicMock:
    hass = MagicMock(spec=HomeAssistant)
    hass.data = {DOMAIN: {"accounts": {}}}
    registered_services: dict = {}

    def _has_service(domain: str, service: str) -> bool:
        return (domain, service) in registered_services

    def _async_register(domain: str, service: str, handler) -> None:
        registered_services[(domain, service)] = handler

    hass.services = MagicMock()
    hass.services.has_service.side_effect = _has_service
    hass.services.async_register.side_effect = _async_register
    hass.services._registered = registered_services
    hass.config = MagicMock()
    hass.config.latitude = 52.52
    hass.config.longitude = 13.405
    hass.config.path = MagicMock(return_value="/tmp/test_session.json")
    hass.async_add_executor_job = AsyncMock(return_value=None)
    hass.config_entries = MagicMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=True)
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_reload = AsyncMock(return_value=True)
    return hass


def _make_response_cm(status: int) -> AsyncMock:
    resp = MagicMock()
    resp.status = status
    cm = AsyncMock()
    cm.__aenter__.return_value = resp
    return cm


@pytest.mark.asyncio
async def test_services_request_and_close_basket(mock_session):
    """Test request_basket and close_basket services across edge cases."""
    hass = _make_mock_hass()
    mock_session.post = MagicMock(return_value=_make_response_cm(200))

    with (
        patch(
            "custom_components.foodsharing.coordinator.async_get_clientsession",
            return_value=mock_session,
        ),
        patch("custom_components.foodsharing.dr.async_get", return_value=MagicMock()),
    ):
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            CONF_EMAIL: "a@example.com",
            CONF_PASSWORD: "pw",
            CONF_LOCATIONS: [{"latitude": 50.0, "longitude": 10.0, "distance": 7}],
        }
        entry.options = {}
        entry.async_create_background_task = MagicMock(
            side_effect=lambda _h, coro, _n: coro.close()
        )
        await async_setup_entry(hass, entry)

        coord = hass.data[DOMAIN]["accounts"]["a@example.com"]
        coord.async_request_refresh = AsyncMock()

        req_handler = hass.services._registered[(DOMAIN, "request_basket")]
        close_handler = hass.services._registered[(DOMAIN, "close_basket")]

        # Missing basket_id
        await req_handler(MagicMock(data={}))
        await close_handler(MagicMock(data={}))
        assert mock_session.post.call_count == 0

        # Unknown email
        await req_handler(MagicMock(data={"basket_id": "1", "email": "none@x.com"}))
        await close_handler(MagicMock(data={"basket_id": "1", "email": "none@x.com"}))
        assert mock_session.post.call_count == 0

        # Valid 200 with explicit email
        await req_handler(MagicMock(data={"basket_id": "42", "email": "a@example.com"}))
        await close_handler(
            MagicMock(data={"basket_id": "43", "email": "a@example.com"})
        )
        assert coord.async_request_refresh.call_count == 2

        # Multiple accounts without email uses first account, handles non-200 & exception
        hass.data[DOMAIN]["accounts"]["b@example.com"] = MagicMock()
        mock_session.post.return_value = _make_response_cm(500)
        await req_handler(MagicMock(data={"basket_id": "44"}))
        await close_handler(MagicMock(data={"basket_id": "45"}))

        mock_session.post.side_effect = RuntimeError("network down")
        await req_handler(MagicMock(data={"basket_id": "46"}))
        await close_handler(MagicMock(data={"basket_id": "47"}))

        # No accounts configured
        hass.data[DOMAIN]["accounts"].clear()
        await req_handler(MagicMock(data={"basket_id": "48"}))
        await close_handler(MagicMock(data={"basket_id": "49"}))


@pytest.mark.asyncio
async def test_unload_and_options_listener():
    """Test async_unload_entry and options_update_listener."""
    hass = _make_mock_hass()
    entry = MagicMock(entry_id="e1")
    await options_update_listener(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with("e1")

    coord = MagicMock()
    coord.entries = {}
    unsub = MagicMock()
    hass.data[DOMAIN] = {
        "accounts": {"a@example.com": coord},
        "e1": {
            "email": "a@example.com",
            "coordinator": coord,
            "unsub_options_update_listener": unsub,
        },
        "account_sensors_a@example.com": True,
        "calendars_a@example.com": True,
    }

    assert await async_unload_entry(hass, entry) is True
    unsub.assert_called_once()
    coord.remove_entry.assert_called_once_with("e1")
    assert "a@example.com" not in hass.data[DOMAIN]["accounts"]
    assert "account_sensors_a@example.com" not in hass.data[DOMAIN]
    assert "calendars_a@example.com" not in hass.data[DOMAIN]


@pytest.mark.asyncio
async def test_migrate_entry_v1_and_v3_to_v5():
    """Test migrating config entries from v1 and v3 to v5."""
    hass = _make_mock_hass()
    entry = MagicMock()
    entry.version = 1
    entry.data = {CONF_EMAIL: "User@Example.com", CONF_PASSWORD: "pw"}
    entry.options = {CONF_DISTANCE: 10}

    def _update(ce, **kwargs):
        if "data" in kwargs:
            ce.data = kwargs["data"]
        if "options" in kwargs:
            ce.options = kwargs["options"]
        if "version" in kwargs:
            ce.version = kwargs["version"]
        if "unique_id" in kwargs:
            ce.unique_id = kwargs["unique_id"]

    hass.config_entries.async_update_entry.side_effect = _update

    assert await async_migrate_entry(hass, entry) is True
    assert entry.version == 5
    assert entry.unique_id == "user@example.com"
    assert entry.data[CONF_LOCATIONS] == [
        {"latitude": 52.52, "longitude": 13.405, "distance": 10}
    ]
    assert CONF_LATITUDE_FS not in entry.data
    assert CONF_DISTANCE not in entry.options
    assert entry.options["keywords"] == ""

    # v3 -> v5
    entry3 = MagicMock()
    entry3.version = 3
    entry3.data = {
        CONF_EMAIL: "V3@Example.com",
        CONF_LATITUDE_FS: 48.1,
        CONF_LONGITUDE_FS: 11.5,
        CONF_DISTANCE: 5,
    }
    entry3.options = {}
    assert await async_migrate_entry(hass, entry3) is True
    assert entry3.version == 5
    assert entry3.unique_id == "v3@example.com"
    assert entry3.data[CONF_LOCATIONS] == [
        {"latitude": 48.1, "longitude": 11.5, "distance": 5}
    ]


@pytest.mark.asyncio
async def test_binary_sensor_frontend_and_update_setup():
    """Test binary_sensor, frontend, and update platform setup."""
    hass = MagicMock()
    coord = MagicMock()
    coord.data = {"account": {"profile": {"isSleeping": True}}}
    hass.data = {
        DOMAIN: {
            "e1": {"coordinator": coord, "email": "u@example.com"},
            "e2": {"coordinator": coord, "email": "u@example.com"},
        }
    }
    added: list = []
    await bs_async_setup_entry(hass, MagicMock(entry_id="e1"), added.extend)
    await bs_async_setup_entry(hass, MagicMock(entry_id="e2"), added.extend)
    assert len(added) == 1
    assert isinstance(added[0], FoodsharingSleepingHatSensor)
    assert "attribution" in added[0].extra_state_attributes

    fake_pkg = types.ModuleType("faserf_ha_templates")
    fake_loader = types.ModuleType("faserf_ha_templates.panel_loader")
    fake_panel_fn = AsyncMock(return_value=MagicMock())
    fake_loader.async_register_ha_panel = AsyncMock(return_value=MagicMock())
    fake_loader.async_setup_ha_panel_frontend = fake_panel_fn

    with patch.dict(
        sys.modules,
        {
            "faserf_ha_templates": fake_pkg,
            "faserf_ha_templates.panel_loader": fake_loader,
        },
    ):
        from custom_components.foodsharing.frontend import async_setup_frontend
        from custom_components.foodsharing.frontend.panel import async_setup_panel

        await async_setup_frontend(hass, show_in_sidebar=True)
        await async_setup_panel(hass)
        assert fake_panel_fn.await_count == 2
        assert fake_panel_fn.await_args_list[0].kwargs["show_in_sidebar"] is True
        assert fake_panel_fn.await_args_list[1].kwargs["show_in_sidebar"] is False

    with patch(
        "custom_components.foodsharing.update.async_setup_self_update",
        new_callable=AsyncMock,
    ) as mock_update:
        cb = MagicMock()
        entry = MagicMock()
        await update_async_setup_entry(hass, entry, cb)
        mock_update.assert_awaited_once_with(hass, entry, cb)
