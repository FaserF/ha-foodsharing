"""Tests for the Foodsharing calendar platform."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.foodsharing.calendar import (
    FoodsharingCalendar,
    async_setup_entry,
)
from custom_components.foodsharing.const import DOMAIN


@pytest.mark.asyncio
async def test_calendar_async_setup_entry_dedup():
    """Test calendar setup creates one entity per account email."""
    hass = MagicMock()
    coordinator = MagicMock()
    coordinator.data = None
    hass.data = {
        DOMAIN: {
            "entry_1": {"coordinator": coordinator, "email": "user@example.com"},
            "entry_2": {"coordinator": coordinator, "email": "user@example.com"},
        }
    }
    entry1 = MagicMock(entry_id="entry_1")
    entry2 = MagicMock(entry_id="entry_2")
    added: list = []

    await async_setup_entry(hass, entry1, added.extend)
    await async_setup_entry(hass, entry2, added.extend)

    assert len(added) == 1
    assert isinstance(added[0], FoodsharingCalendar)
    assert added[0].unique_id == "foodsharing_calendar_user@example.com"


@pytest.mark.asyncio
async def test_calendar_events_and_upcoming():
    """Test parsing pickups, upcoming event selection, and range queries."""
    now = dt_util.now()
    past_ts = (now - timedelta(hours=3)).timestamp()
    later_ts = (now + timedelta(hours=4)).timestamp()
    sooner_ts = (now + timedelta(hours=1)).timestamp()

    coordinator = MagicMock()
    coordinator.data = None
    cal = FoodsharingCalendar(coordinator, "user@example.com")
    assert cal.event is None
    assert (
        await cal.async_get_events(
            MagicMock(), now - timedelta(days=1), now + timedelta(days=1)
        )
        == []
    )

    # Non-list pickups
    coordinator.data = {"account": {"pickups": "not-a-list"}}
    cal._process_events()
    assert cal.event is None

    # Mixed pickups: past, sooner (via 'date' fallback), later, missing time, bad time
    coordinator.data = {
        "account": {
            "pickups": [
                {"time": past_ts, "store_name": "Past Store"},
                {"date": later_ts, "store_name": "Later Store", "location": "Berlin"},
                {
                    "time": sooner_ts,
                    "store_name": "Sooner Store",
                    "description": "Bread",
                },
                {"store_name": "No Time Store"},
                {"time": "not-a-number", "store_name": "Bad Time"},
            ]
        }
    }
    cal.async_write_ha_state = MagicMock()
    cal._handle_coordinator_update()

    upcoming = cal.event
    assert upcoming is not None
    assert upcoming.summary == "Pickup: Sooner Store"
    assert upcoming.description == "Bread"

    events_in_range = await cal.async_get_events(
        MagicMock(), now, now + timedelta(hours=6)
    )
    assert len(events_in_range) == 2

    # All events in the past
    coordinator.data = {
        "account": {"pickups": [{"time": past_ts, "store_name": "Old"}]}
    }
    cal._process_events()
    assert cal.event is None
