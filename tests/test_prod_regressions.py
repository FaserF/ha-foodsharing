"""Regression tests for live production findings, reconfigure flow, and translation parity."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import ConfigEntryAuthFailed

from custom_components.foodsharing.config_flow import FoodsharingConfigFlow
from custom_components.foodsharing.const import (
    CONF_DOMAIN,
    CONF_EMAIL,
    CONF_KEYWORDS,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USE_BETA_API,
)
from custom_components.foodsharing.coordinator import (
    AuthenticationFailed,
    FoodsharingCoordinator,
)
from custom_components.foodsharing.coordinator_part4 import UpdateFailedUnreachable
from custom_components.foodsharing.helpers import format_exception, summarize_http_error


def _make_cm(status: int, json_data=None, text_data: str = "") -> AsyncMock:
    resp = MagicMock()
    resp.status = status
    resp.json = AsyncMock(return_value=json_data)
    resp.text = AsyncMock(return_value=text_data)
    cm = AsyncMock()
    cm.__aenter__.return_value = resp
    return cm


def test_summarize_http_error_strips_html_and_truncates() -> None:
    """HTML error pages should be summarized cleanly without dumping raw markup."""
    html_503 = (
        "<!DOCTYPE html><html><head><title>503 Service Unavailable</title></head>"
        "<body><h1>Down</h1><p>" + ("x" * 500) + "</p></body></html>"
    )
    summary = summarize_http_error(html_503)
    assert "<!DOCTYPE" not in summary
    assert "<html>" not in summary
    assert "503 Service Unavailable" in summary

    html_no_title = "<!doctype html><html><body>Maintenance</body></html>"
    assert summarize_http_error(html_no_title) == "HTML error page"

    long_plain = "rate limited " * 20
    plain_summary = summarize_http_error(long_plain, max_len=40)
    assert len(plain_summary) <= 41
    assert plain_summary.endswith("…")

    assert summarize_http_error("") == "empty body"
    assert summarize_http_error("   ") == "empty body"


def test_format_exception_handles_empty_timeout() -> None:
    """Empty exceptions like bare TimeoutError should not produce trailing colons."""
    assert format_exception(TimeoutError()) == "TimeoutError"
    assert format_exception(ValueError("bad input")) == "ValueError: bad input"


@pytest.mark.asyncio
async def test_baskets_and_pickups_do_not_log_raw_html(mock_session, caplog) -> None:
    """503 HTML bodies must be stripped/summarized before warning logs."""
    html_body = (
        "<!DOCTYPE html><html><head><title>503 Bad Gateway</title></head>"
        "<body>" + ("details " * 40) + "</body></html>"
    )
    with patch(
        "custom_components.foodsharing.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        coord = FoodsharingCoordinator(MagicMock(), "u@example.com", "pw")
        coord.entries["e1"] = MagicMock(
            entry_id="e1", data={CONF_KEYWORDS: ""}, options={}
        )

        mock_session.get.return_value = _make_cm(503, text_data=html_body)
        with caplog.at_level(logging.WARNING):
            assert await coord.fetch_baskets_for_location("e1", 52.5, 13.4, 7) == []
            assert await coord.fetch_pickups() == []

    assert "<!DOCTYPE" not in caplog.text
    assert "503 Bad Gateway" in caplog.text


@pytest.mark.asyncio
async def test_update_data_pauses_login_retries_while_2fa_pending(mock_session) -> None:
    """Once 2FA is required, repeated updates must not spam /api/login."""
    with (
        patch(
            "custom_components.foodsharing.coordinator.async_get_clientsession",
            return_value=mock_session,
        ),
        patch(
            "custom_components.foodsharing.coordinator_part4.async_delete_issue",
        ),
    ):
        coord = FoodsharingCoordinator(MagicMock(), "u@example.com", "pw")
        coord._fetch_all_data = AsyncMock(  # type: ignore[method-assign]
            side_effect=AuthenticationFailed("Unauthorized")
        )
        coord.login = AsyncMock(return_value="2fa_required")  # type: ignore[method-assign]

        with pytest.raises(ConfigEntryAuthFailed, match="2FA required"):
            await coord._async_update_data()
        assert coord._2fa_pending is True
        assert coord.login.await_count == 1

        # Subsequent refresh while 2FA pending must skip login()
        with pytest.raises(ConfigEntryAuthFailed, match="2FA required"):
            await coord._async_update_data()
        assert coord.login.await_count == 1


@pytest.mark.asyncio
async def test_update_data_unreachable_formats_empty_timeout(mock_session) -> None:
    """TimeoutError without message must format cleanly in UpdateFailedUnreachable."""
    with patch(
        "custom_components.foodsharing.coordinator.async_get_clientsession",
        return_value=mock_session,
    ):
        coord = FoodsharingCoordinator(MagicMock(), "u@example.com", "pw")
        coord._fetch_all_data = AsyncMock(side_effect=TimeoutError())  # type: ignore[method-assign]

        with pytest.raises(UpdateFailedUnreachable, match=r"\(TimeoutError\)") as exc:
            await coord._async_update_data()
        assert ": )" not in str(exc.value)


@pytest.mark.asyncio
async def test_reconfigure_flow_passes_domain_and_handles_2fa() -> None:
    """Reconfigure flow updates entry with domain support and handles 2FA."""
    flow = FoodsharingConfigFlow()
    flow.hass = MagicMock()
    flow.context = {"source": config_entries.SOURCE_RECONFIGURE}
    entry = MagicMock()
    entry.title = "old@example.com"
    entry.data = {
        CONF_EMAIL: "old@example.com",
        CONF_PASSWORD: "oldpw",
        CONF_DOMAIN: "foodsharing_at",
        CONF_SCAN_INTERVAL: 5,
        CONF_KEYWORDS: "brot",
        CONF_USE_BETA_API: False,
    }
    entry.options = {}
    flow._get_reconfigure_entry = MagicMock(return_value=entry)  # type: ignore[method-assign]
    flow.async_update_reload_and_abort = MagicMock(  # type: ignore[method-assign]
        return_value={"type": "abort", "reason": "reconfigure_successful"}
    )

    with patch(
        "custom_components.foodsharing.config_flow.validate_credentials",
        new_callable=AsyncMock,
        return_value="42",
    ) as mock_val:
        res = await flow.async_step_reconfigure(
            {
                CONF_EMAIL: "new@example.com",
                CONF_PASSWORD: "newpw",
                CONF_DOMAIN: "foodsharing_ch",
                CONF_SCAN_INTERVAL: 3,
                CONF_KEYWORDS: "obst",
                CONF_USE_BETA_API: True,
            }
        )
    mock_val.assert_awaited_once_with(
        flow.hass, "new@example.com", "newpw", use_beta=True, domain="foodsharing_ch"
    )
    assert res == {"type": "abort", "reason": "reconfigure_successful"}


@pytest.mark.asyncio
async def test_options_flow_maps_all_login_errors() -> None:
    """Options flow must surface rate_limited/account_not_activated, not invalid_auth."""
    from custom_components.foodsharing.flows.options import OptionsFlowHandler

    handler = OptionsFlowHandler()
    handler.hass = MagicMock()
    handler.hass.config.latitude = 52.5
    handler.hass.config.longitude = 13.4
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "u@example.com", CONF_PASSWORD: "oldpw"}
    entry.options = {}
    handler.handler = "entry_1"
    handler.hass.config_entries.async_get_known_entry.return_value = entry

    with patch(
        "custom_components.foodsharing.flows.options.validate_credentials",
        new_callable=AsyncMock,
        return_value="rate_limited",
    ):
        res = await handler.async_step_init(
            {
                CONF_EMAIL: "u@example.com",
                CONF_PASSWORD: "newpw",
                "location": {"latitude": 52.5, "longitude": 13.4, "radius": 5000},
                CONF_SCAN_INTERVAL: 5,
                CONF_DOMAIN: "foodsharing_de",
            }
        )
    assert res["type"] == "form"
    assert res["errors"]["base"] == "rate_limited"


def test_translations_and_data_description_parity() -> None:
    """strings.json, en.json, and de.json must have 100% data_description parity."""
    comp = Path(__file__).resolve().parents[1] / "custom_components" / "foodsharing"
    files = {
        "strings": json.loads((comp / "strings.json").read_text(encoding="utf-8")),
        "en": json.loads(
            (comp / "translations" / "en.json").read_text(encoding="utf-8")
        ),
        "de": json.loads(
            (comp / "translations" / "de.json").read_text(encoding="utf-8")
        ),
    }

    for name, doc in files.items():
        for section in ("config", "options"):
            for step, sv in doc[section]["step"].items():
                data_keys = set(sv.get("data", {}))
                dd_keys = set(sv.get("data_description", {}))
                assert data_keys == dd_keys, (
                    f"{name} {section}.{step}: {data_keys ^ dd_keys}"
                )
                for sec_name, sec_val in sv.get("sections", {}).items():
                    s_data = set(sec_val.get("data", {}))
                    s_dd = set(sec_val.get("data_description", {}))
                    assert s_data == s_dd, (
                        f"{name} {section}.{step}.{sec_name}: {s_data ^ s_dd}"
                    )

    assert set(files["en"]["config"]["step"]) == set(files["de"]["config"]["step"])
    assert set(files["strings"]["config"]["step"]) == set(files["en"]["config"]["step"])
