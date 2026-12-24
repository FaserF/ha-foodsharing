"""Tests for coordinator_part2 basket & statistics methods."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.foodsharing.const import CONF_KEYWORDS, DOMAIN
from custom_components.foodsharing.coordinator import (
    AuthenticationFailed,
    FoodsharingCoordinator,
)


def _make_cm(status: int, json_data=None, text_data: str = "") -> AsyncMock:
    resp = MagicMock()
    resp.status = status
    resp.json = AsyncMock(return_value=json_data)
    resp.text = AsyncMock(return_value=text_data)
    cm = AsyncMock()
    cm.__aenter__.return_value = resp
    return cm


@pytest.mark.asyncio
async def test_fetch_global_statistics_variants(mock_session):
    """Test fetch_global_statistics 200, non-dict, non-200, and exception."""
    with patch(
        "custom_components.foodsharing.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        coord = FoodsharingCoordinator(MagicMock(), "u@example.com", "pw")

        mock_session.get.return_value = _make_cm(
            200, {"generalStatistic": {"fetchWeight": 999}}
        )
        assert await coord.fetch_global_statistics() == {"fetchWeight": 999}

        mock_session.get.return_value = _make_cm(200, ["unexpected"])
        assert await coord.fetch_global_statistics() == {}

        mock_session.get.return_value = _make_cm(503)
        assert await coord.fetch_global_statistics() == {}

        mock_session.get.side_effect = RuntimeError("timeout")
        assert await coord.fetch_global_statistics() == {}


@pytest.mark.asyncio
async def test_fetch_baskets_raw_status_codes(mock_session):
    """Test _fetch_baskets_raw handles 200, 401, 500, and exceptions."""
    with patch(
        "custom_components.foodsharing.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        coord = FoodsharingCoordinator(MagicMock(), "u@example.com", "pw")
        entry = MagicMock(entry_id="e1", data={CONF_KEYWORDS: ""}, options={})
        coord.entries["e1"] = entry

        mock_session.get.return_value = _make_cm(200, [])
        assert await coord.fetch_baskets_for_location("e1", 52.5, 13.4, 7) == []

        mock_session.get.return_value = _make_cm(401)
        with pytest.raises(AuthenticationFailed):
            await coord.fetch_baskets_for_location("e1", 52.5, 13.4, 7)

        mock_session.get.return_value = _make_cm(500, text_data="server err")
        assert await coord.fetch_baskets_for_location("e1", 52.5, 13.4, 7) == []

        mock_session.get.side_effect = RuntimeError("conn err")
        assert await coord.fetch_baskets_for_location("e1", 52.5, 13.4, 7) == []


def test_process_baskets_for_location_variants(mock_session):
    """Test basket parsing variants, keyword matching events, and picture URLs."""
    with patch(
        "custom_components.foodsharing.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        hass = MagicMock()
        coord = FoodsharingCoordinator(hass, "u@example.com", "pw")
        assert coord._process_baskets_for_location("missing", []) == []

        entry = MagicMock(
            entry_id="e1",
            data={CONF_KEYWORDS: "bread, apples"},
            options={},
        )
        coord.entries["e1"] = entry
        coord._is_first_update = False

        # Unknown dict keys returns empty
        assert coord._process_baskets_for_location("e1", {"other": []}) == []

        payload = {
            "items": [
                {
                    "id": 10,
                    "description": "Fresh Bread",
                    "until": 1700000000,
                    "picture": "https://cdn.example.com/a.jpg",
                    "location": {"latitude": 52.5, "longitude": 13.4},
                    "creator": {"name": "Alice"},
                },
                {
                    "id": 11,
                    "description": "Soup",
                    "until": "2026-12-25T12:00:00Z",
                    "picture": "/img/b.jpg",
                    "lat": 52.6,
                    "lon": 13.5,
                    "user_name": "Bob",
                },
                {
                    "id": 12,
                    "description": "Pasta",
                    "until": "bad-date",
                    "picture": "c.jpg",
                },
                {
                    "id": 13,
                    "description": "Tea",
                    "picture": "none",
                },
            ]
        }

        baskets = coord._process_baskets_for_location("e1", payload)
        assert len(baskets) == 4
        by_id = {b["id"]: b for b in baskets}

        assert by_id[10]["keyword_match"] is True
        assert by_id[10]["user_name"] == "Alice"
        assert by_id[10]["picture"] == "https://cdn.example.com/a.jpg"
        assert "google.com/maps" in by_id[10]["maps"]
        hass.bus.async_fire.assert_called_once()
        assert hass.bus.async_fire.call_args.args[0] == f"{DOMAIN}_keyword_match"

        assert by_id[11]["picture"] == "https://foodsharing.de/img/b.jpg"
        assert by_id[12]["picture"] == "https://foodsharing.de/api/uploads/c.jpg"
        assert by_id[12]["available_until"] == "bad-date"
        assert by_id[13]["picture"] is None
        assert by_id[13]["maps"] == "unavailable"
