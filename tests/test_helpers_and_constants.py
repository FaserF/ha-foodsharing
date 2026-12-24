"""Unit tests for Foodsharing helpers, diagnostics, and config flow helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from custom_components.foodsharing import config_flow_constants, config_flow_helpers
from custom_components.foodsharing.const import (
    CONF_EMAIL,
    CONF_LOCATIONS,
    CONF_PASSWORD,
    DOMAIN,
)
from custom_components.foodsharing.diagnostics import async_get_config_entry_diagnostics
from custom_components.foodsharing.helpers import (
    get_account_device_id,
    get_locations_from_entry,
    haversine_km,
    mask_email,
)


def _entry(data=None, options=None, entry_id="entry-1"):
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.data = data or {}
    entry.options = options or {}
    return entry


def test_get_locations_from_entry_variants() -> None:
    locs = [{"latitude": 48.1, "longitude": 11.5, "distance": 5.0}]
    assert get_locations_from_entry(_entry(data={CONF_LOCATIONS: locs})) == locs

    legacy = get_locations_from_entry(
        _entry(data={"latitude": 52.5, "longitude": 13.4, "distance": 10})
    )
    assert legacy == [{"latitude": 52.5, "longitude": 13.4, "distance": 10.0}]

    assert get_locations_from_entry(_entry(data={"latitude": "bad"})) == []

    parsed = get_locations_from_entry(_entry(data={"location": "48.1,11.5,4.5"}))
    assert parsed == [{"latitude": 48.1, "longitude": 11.5, "distance": 4.5}]

    parsed_default = get_locations_from_entry(_entry(data={"location": "48.1,11.5"}))
    assert parsed_default == [{"latitude": 48.1, "longitude": 11.5, "distance": 7.0}]

    assert get_locations_from_entry(_entry(data={"location": "invalid"})) == []


def test_mask_email_and_haversine() -> None:
    assert mask_email("alice@example.com") == "a***@example.com"
    assert mask_email("invalid") == "***"
    assert mask_email(None) == "***"
    assert haversine_km(48.1351, 11.5820, 48.1351, 11.5820) == pytest.approx(0.0)
    dist = haversine_km(48.1351, 11.5820, 52.5200, 13.4050)
    assert 490 < dist < 520


def test_get_account_device_id() -> None:
    entry = _entry()
    assert get_account_device_id(None, entry, "a@b.de") is None

    fake_dev = MagicMock(id="dev-123")
    fake_reg = MagicMock()
    fake_reg.async_get_or_create.return_value = fake_dev
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.foodsharing.helpers.dr.async_get",
            lambda hass: fake_reg,
        )
        assert get_account_device_id(MagicMock(), entry, "a@b.de") == "dev-123"


@pytest.mark.asyncio
async def test_diagnostics_redacts_sensitive_fields() -> None:
    hass = MagicMock()
    coord = MagicMock()
    coord.data = {"store_name": "Secret Store", "count": 3}
    hass.data = {DOMAIN: {"entry-1": {"coordinator": coord}}}
    entry = _entry(
        data={CONF_EMAIL: "user@example.com", CONF_PASSWORD: "pw", "ok": 1},
        options={"picture": "https://img.example.com/a.jpg"},
    )
    out = await async_get_config_entry_diagnostics(hass, entry)
    assert out["info"]["ok"] == 1
    assert out["info"][CONF_EMAIL] == "**REDACTED**"
    assert out["info"][CONF_PASSWORD] == "**REDACTED**"
    assert out["options"]["picture"] == "**REDACTED**"
    assert out["data"]["store_name"] == "**REDACTED**"
    assert out["data"]["count"] == 3


@pytest.mark.asyncio
async def test_diagnostics_handles_missing_coordinator_and_none_data() -> None:
    hass = MagicMock()
    hass.data = {DOMAIN: {}}
    out = await async_get_config_entry_diagnostics(hass, _entry())
    assert "data" not in out

    coord = MagicMock(data=None)
    hass.data = {DOMAIN: {"entry-1": {"coordinator": coord}}}
    out_none = await async_get_config_entry_diagnostics(hass, _entry())
    assert out_none["data"] is None


def test_location_to_dict() -> None:
    assert config_flow_constants._location_to_dict(
        {"latitude": 48.1, "longitude": 11.5, "radius": 5500}
    ) == {"latitude": 48.1, "longitude": 11.5, "distance": 5.5}
    assert config_flow_constants._location_to_dict({}) == {
        "latitude": 0,
        "longitude": 0,
        "distance": 7.0,
    }


def test_config_flow_helpers_pure_functions(tmp_path: Path) -> None:
    assert config_flow_helpers.parse_url_input("example.com") == "http://example.com"
    assert (
        config_flow_helpers.parse_url_input("https://example.com/")
        == "https://example.com"
    )
    assert config_flow_helpers.parse_url_input("") == ""

    assert config_flow_helpers.normalize_hassio_discovery(None) == {}
    assert (
        config_flow_helpers.normalize_hassio_discovery(
            {"host": "127.0.0.1", "port": 8080}
        )["host"]
        == "127.0.0.1"
    )

    token_file = tmp_path / ".api_token"
    token_file.write_text("abc123\n", encoding="utf-8")
    token_str = str(token_file)
    missing_str = str(tmp_path / "missing")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            config_flow_helpers.os.path,
            "join",
            lambda *_parts: token_str,
        )
        assert config_flow_helpers.read_local_api_token(".api_token") == "abc123"
        mp.setattr(
            config_flow_helpers.os.path,
            "join",
            lambda *_parts: missing_str,
        )
        assert config_flow_helpers.read_local_api_token("missing") == ""

    assert isinstance(config_flow_helpers.is_hassio_environment(MagicMock()), bool)
    assert (
        config_flow_helpers.map_connection_error(TimeoutError("t")) == "cannot_connect"
    )
    assert config_flow_helpers.build_boolean_selector() is not None
    assert config_flow_helpers.build_number_selector(1, 10) is not None
    assert config_flow_helpers.build_select_selector(["a", "b"]) is not None
    assert config_flow_helpers.build_text_selector() is not None
    assert config_flow_helpers.build_url_selector() is not None
    assert config_flow_helpers.build_password_selector() is not None
    assert config_flow_helpers.build_section({}) is not None
    assert "foodsharing" in config_flow_helpers.build_panel_deep_link("foodsharing")
    assert config_flow_helpers.format_external_apis(["api.example.com"])
    assert config_flow_helpers._format_interval(120)
