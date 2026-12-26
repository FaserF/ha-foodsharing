"""Helpers for Foodsharing integration."""

from __future__ import annotations

import html
import logging
import math
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo  # type: ignore[attr-defined]
except ImportError:  # Home Assistant < 2026.9 compatibility
    ChildDeviceInfo = None  # type: ignore[assignment,misc]

from .const import CONF_LOCATIONS, DOMAIN

_LOGGER = logging.getLogger(__name__)

_HTML_DOC_RE = re.compile(r"<!doctype\s+html|<html\b|<head\b|<body\b", re.IGNORECASE)
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def format_exception(err: BaseException) -> str:
    """Format an exception cleanly without trailing blank colons."""
    msg = str(err).strip()
    return f"{type(err).__name__}: {msg}" if msg else type(err).__name__


def summarize_http_error(body: str | None, *, max_len: int = 120) -> str:
    """Return a concise, log-safe summary for an HTTP error response body.

    Prevents raw HTML error pages (e.g. 502/503 gateway pages) from flooding
    Home Assistant logs.
    """
    if not body:
        return "empty body"
    text = body.strip()
    if not text:
        return "empty body"
    if _HTML_DOC_RE.search(text):
        title_match = _HTML_TITLE_RE.search(text)
        if title_match:
            title = _WS_RE.sub(" ", html.unescape(title_match.group(1))).strip()
            if title:
                return f"HTML error page ({title[:max_len]})"
        return "HTML error page"
    cleaned = _HTML_TAG_RE.sub(" ", text) if ("<" in text and ">" in text) else text
    cleaned = _WS_RE.sub(" ", html.unescape(cleaned)).strip()
    if not cleaned:
        return "empty body"
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip() + "…"


def get_locations_from_entry(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Extract and prioritize locations from config entry."""
    locations: list[dict[str, Any]] = []

    # 1. First, check if there's a list of locations in the entry options/data
    locs_data = entry.options.get(CONF_LOCATIONS, entry.data.get(CONF_LOCATIONS, []))
    if isinstance(locs_data, list) and locs_data:
        for loc in locs_data:
            if isinstance(loc, dict) and "latitude" in loc and "longitude" in loc:
                locations.append(loc)
        if locations:
            return locations

    # 2. Legacy: check the main latitude/longitude/distance fields
    # (These might still be there from older versions)
    data = entry.options.copy()
    data.update(entry.data)

    try:
        lat = float(data.get("latitude", 0))
        lon = float(data.get("longitude", 0))
        dist = float(data.get("distance", 7.0))
        if lat != 0 and lon != 0:
            locations.append({"latitude": lat, "longitude": lon, "distance": dist})
    except (ValueError, TypeError) as err:
        _LOGGER.debug("Skipping invalid legacy location coordinates: %s", err)

    # 3. Last resort: check if there's a location string we can parse
    # Format: "latitude,longitude,distance"
    loc_str = data.get("location", "")
    if isinstance(loc_str, str) and loc_str:
        try:
            coords = loc_str.split(",")
            lat = float(coords[0])
            lon = float(coords[1])
            dist = float(coords[2]) if len(coords) > 2 else 7.0
            locations.append({"latitude": lat, "longitude": lon, "distance": dist})
        except (ValueError, IndexError) as err:
            _LOGGER.debug("Skipping unparseable location string %r: %s", loc_str, err)
    return locations


def mask_email(email: str | None) -> str:
    """Mask email address for logging (e.g., u***@example.com)."""
    if not isinstance(email, str) or "@" not in email:
        return "***"
    e_str = str(email)
    at_pos = e_str.find("@")
    if at_pos < 0:
        return "***"
    first = e_str[:1]
    domain = e_str[at_pos + 1 :]
    return f"{first}***@{domain}"


def get_account_device_id(
    hass: HomeAssistant | None, entry: ConfigEntry, email: str
) -> str | None:
    """Return the device registry ID of the parent Foodsharing account device."""
    if hass is None:
        return None
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, email)},
        name="Foodsharing Account",
        manufacturer="Foodsharing",
        model="Account",
    )
    return device.id


def build_location_device_info(
    hass: HomeAssistant | None,
    entry: ConfigEntry,
    email: str,
    lat: Any,
    lon: Any,
    *,
    label: str | None = None,
    idx: int | None = None,
) -> Any:
    """Build DeviceInfo/ChildDeviceInfo for a Foodsharing location sub-device."""
    loc_identifiers = {(DOMAIN, f"{email}_{lat}_{lon}")}
    if label:
        loc_name = label
    elif idx is not None:
        loc_name = f"Location #{idx + 1}"
    else:
        locs = get_locations_from_entry(entry) if entry is not None else []
        matched_idx = None
        for i, loc in enumerate(locs):
            if loc.get("latitude") == lat and loc.get("longitude") == lon:
                matched_idx = i
                break
        loc_name = f"Location #{matched_idx + 1}" if matched_idx is not None else "Location"
    parent_id = get_account_device_id(hass, entry, email)
    if parent_id is not None and ChildDeviceInfo is not None:
        return ChildDeviceInfo(
            identifiers=loc_identifiers,
            name=loc_name,
            parent_device_id=parent_id,
        )
    info: dict[str, Any] = {
        "identifiers": loc_identifiers,
        "name": f"Foodsharing {loc_name}",
    }
    if parent_id is not None:
        info["via_device"] = (DOMAIN, email)
    return DeviceInfo(**info)  # type: ignore[typeddict-item]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the great-circle distance between two points in kilometres."""
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
