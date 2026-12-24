"""Additional tests for button and sensor platform setup and edge cases."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.foodsharing.button import (
    ACTIVE_BUTTONS,
    FoodsharingCloseSlotButton,
    FoodsharingRequestSlotButton,
)
from custom_components.foodsharing.button import (
    async_setup_entry as button_async_setup_entry,
)
from custom_components.foodsharing.const import CONF_LOCATIONS, DOMAIN
from custom_components.foodsharing.sensor import FoodsharingSensor
from custom_components.foodsharing.sensor import (
    async_setup_entry as sensor_async_setup_entry,
)


@pytest.mark.asyncio
async def test_button_setup_dynamic_sync_and_unload():
    """Test button setup creates, updates, removes stale buttons, and cleans up."""
    ACTIVE_BUTTONS.clear()
    coordinator = MagicMock()
    coordinator.email = "btn@example.com"
    coordinator.entries = {}
    coordinator.data = {
        "account": {"own_baskets": [{"id": "o1", "description": "Own"}]},
        "locations": {
            "e1": [{"baskets": [{"id": "b1", "description": "Avail"}]}],
        },
    }
    listeners = []
    coordinator.async_add_listener.side_effect = lambda cb: (
        listeners.append(cb) or MagicMock()
    )

    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {
        CONF_LOCATIONS: [{"latitude": 52.0, "longitude": 13.0, "distance": 5}]
    }
    entry.options = {}
    unload_cbs = []
    entry.async_on_unload.side_effect = unload_cbs.append

    hass = MagicMock()
    hass.data = {
        DOMAIN: {"e1": {"coordinator": coordinator, "email": "btn@example.com"}}
    }
    hass.async_create_task.side_effect = lambda coro: coro.close()
    added: list = []

    mock_reg = MagicMock()
    mock_reg.async_get_entity_id.return_value = "button.stale"
    with patch(
        "custom_components.foodsharing.button.er.async_get", return_value=mock_reg
    ):
        await button_async_setup_entry(hass, entry, added.extend)
        assert len(added) == 2
        assert len(ACTIVE_BUTTONS["btn@example.com"]) == 2

        # Shrink baskets -> removes stale buttons
        coordinator.data = {
            "account": {"own_baskets": []},
            "locations": {"e1": [{"baskets": []}]},
        }
        listeners[0]()
        assert len(ACTIVE_BUTTONS["btn@example.com"]) == 0
        assert mock_reg.async_remove.call_count == 2

    # Trigger unload callback
    unload_cbs[-1]()
    assert "btn@example.com" not in ACTIVE_BUTTONS


@pytest.mark.asyncio
async def test_button_attributes_and_error_paths():
    """Test button extra_state_attributes, empty slot, non-200, and exception."""
    coordinator = MagicMock()
    coordinator.email = "u@example.com"
    coordinator.base_url = "https://foodsharing.de"
    coordinator.authenticated_headers = {}
    coordinator.data = None
    coordinator.async_request_refresh = AsyncMock()

    entry = MagicMock(entry_id="e1")
    req_btn = FoodsharingRequestSlotButton(coordinator, entry, 0, 52.0, 13.0, 0)
    close_btn = FoodsharingCloseSlotButton(coordinator, "u@example.com", 0)

    assert req_btn.extra_state_attributes == {}
    assert close_btn.extra_state_attributes == {}
    await req_btn.async_press()
    await close_btn.async_press()

    coordinator.data = {
        "account": {
            "own_baskets": [{"id": "own1", "description": "D", "picture": "p"}]
        },
        "locations": {
            "e1": [
                {
                    "baskets": [
                        {
                            "id": "b1",
                            "description": "Apples",
                            "available_until": "Today",
                            "picture": "pic",
                            "latitude": 52.0,
                            "longitude": 13.0,
                            "maps": "url",
                        }
                    ]
                }
            ]
        },
    }
    assert req_btn.extra_state_attributes["basket_id"] == "b1"
    assert close_btn.extra_state_attributes["basket_id"] == "own1"

    resp_500 = MagicMock(status=500)
    cm = AsyncMock()
    cm.__aenter__.return_value = resp_500
    coordinator.session.post.return_value = cm
    await req_btn.async_press()
    await close_btn.async_press()
    coordinator.async_request_refresh.assert_not_called()

    coordinator.session.post.side_effect = RuntimeError("fail")
    await req_btn.async_press()
    await close_btn.async_press()


@pytest.mark.asyncio
async def test_sensor_setup_cleanup_and_empty_data():
    """Test sensor platform setup cleanup and empty coordinator data."""
    coordinator = MagicMock()
    coordinator.email = "s@example.com"
    coordinator.data = None

    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {
        CONF_LOCATIONS: [{"latitude": 52.0, "longitude": 13.0, "distance": 5}]
    }
    entry.options = {}

    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": {"coordinator": coordinator, "email": "s@example.com"}}}

    dev_reg = MagicMock()
    dev_reg.async_get_device_by_identifier.return_value = MagicMock(id="legacy_dev")
    orphan_dev = MagicMock(
        id="orphan_dev", identifiers={(DOMAIN, "s@example.com_1.0_2.0")}
    )
    ent_reg = MagicMock()
    orphan_ent_1 = MagicMock(
        entity_id="sensor.old1", unique_id="foodsharing_global_statistics"
    )
    orphan_ent_2 = MagicMock(
        entity_id="sensor.old2", unique_id="Foodsharing-Baskets-e1-9"
    )

    added: list = []
    with (
        patch(
            "custom_components.foodsharing.sensor.dr.async_get", return_value=dev_reg
        ),
        patch(
            "custom_components.foodsharing.sensor.er.async_get", return_value=ent_reg
        ),
        patch(
            "custom_components.foodsharing.sensor.dr.async_entries_for_config_entry",
            return_value=[orphan_dev],
        ),
        patch(
            "custom_components.foodsharing.sensor.er.async_entries_for_config_entry",
            return_value=[orphan_ent_1, orphan_ent_2],
        ),
    ):
        await sensor_async_setup_entry(hass, entry, added.extend)

    # 2 location sensors + 8 account sensors
    assert len(added) == 10
    assert dev_reg.async_remove_device.call_count == 3
    assert ent_reg.async_remove.call_count == 2

    loc_sensor = next(s for s in added if isinstance(s, FoodsharingSensor))
    assert loc_sensor.native_value == 0
    assert loc_sensor.extra_state_attributes["basket_count"] == 0
