"""Extracted methods (part 2) for FoodsharingCoordinator."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.update_coordinator import (
    UpdateFailed,
)

from .const import (
    CONF_KEYWORDS,
    DOMAIN,
)
from .helpers import format_exception, haversine_km, summarize_http_error

_LOGGER = logging.getLogger(__name__)
MAX_FAIRTEILER_DETAILS = 25
MAX_MESSAGE_PREVIEW = 500

from .coordinator import AuthenticationFailed, _shorten  # noqa: E402


class _FoodsharingCoordinatorPart2Mixin:
    """Mixin part 2 for FoodsharingCoordinator."""

    if TYPE_CHECKING:
        import asyncio
        from datetime import datetime

        import aiohttp
        from homeassistant import config_entries
        from homeassistant.core import HomeAssistant

        _build_food_share_point: Any
        _fetch_markers: Any
        _is_first_update: bool
        _seen_baskets: set[int]
        _seen_bells: set[int]
        _seen_messages: set[int]
        authenticated_headers: Any
        base_url: str
        entries: dict[str, config_entries.ConfigEntry]
        hass: HomeAssistant
        session: aiohttp.ClientSession

    async def fetch_unread_messages(self) -> int:
        """Fetch the number of conversations with unread messages.

        The conversation list already carries the latest message and the profiles
        of everyone involved, so the details are kept for the sensor attributes
        without issuing another request.
        """
        # /api/mailbox/unread-count no longer exists (404); the conversation list
        # carries the unread counter per conversation.
        url = f"{self.base_url}/api/conversations"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching message count."
                    )
                if response.status != 200:
                    _LOGGER.debug(
                        "Conversations API returned status %s", response.status
                    )
                    return 0
                data = await response.json()

            conversations = (
                data.get("conversations") if isinstance(data, dict) else data
            )
            if not isinstance(conversations, list):
                return 0

            names = {
                profile["id"]: profile.get("name")
                for profile in (data.get("profiles") or [])
                if isinstance(profile, dict) and profile.get("id")
            }

            unread_conversations = [
                c
                for c in conversations
                if isinstance(c, dict) and (c.get("unreadMessages") or 0) > 0
            ]

            details: list[dict[str, Any]] = []
            for conv in unread_conversations:
                last_message = conv.get("lastMessage") or {}
                author_id = last_message.get("authorId")
                body = last_message.get("body")
                detail = {
                    "id": conv.get("id"),
                    "title": conv.get("title"),
                    "unread": conv.get("unreadMessages"),
                    "author": names.get(author_id),
                    "author_id": author_id,
                    "sent_at": last_message.get("sentAt"),
                    "body": _shorten(body),
                }
                details.append(detail)

                msg_id = last_message.get("id")
                if msg_id and msg_id not in self._seen_messages:
                    self._seen_messages.add(msg_id)
                    if not self._is_first_update:
                        self.hass.bus.async_fire(f"{DOMAIN}_new_message", detail)

            self.unread_conversations = details
            return len(unread_conversations)
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching messages: %s", e)
        return 0

    async def fetch_bells(self) -> int:
        """Fetch unread bell notifications and keep their content for the sensor."""
        url = f"{self.base_url}/api/bells"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, list):
                        # The API returns isRead as a boolean, not is_read as 0/1.
                        unread_bells = [
                            b
                            for b in data
                            if isinstance(b, dict) and not b.get("isRead", True)
                        ]

                        details: list[dict[str, Any]] = []
                        for bell in unread_bells:
                            href = bell.get("href") or ""
                            detail = {
                                "id": bell.get("id"),
                                # "key" and "title" are translation keys; the readable
                                # parts live in "payload".
                                "key": bell.get("key"),
                                "payload": bell.get("payload"),
                                "url": f"{self.base_url}{href}"
                                if href.startswith("/")
                                else href,
                                "created_at": bell.get("createdAt"),
                                "icon": bell.get("icon"),
                            }
                            details.append(detail)

                            bell_id = bell.get("id")
                            if bell_id and bell_id not in self._seen_bells:
                                self._seen_bells.add(bell_id)
                                if not self._is_first_update:
                                    self.hass.bus.async_fire(f"{DOMAIN}_new_bell", bell)

                        self.unread_bells = details
                        return len(unread_bells)
                elif response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching notifications."
                    )
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching bells: %s", e)
            return 0
        return 0

    async def fetch_global_statistics(self) -> dict[str, Any]:
        """Fetch overall Foodsharing statistics."""
        url = f"{self.base_url}/api/statistics"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, dict):
                        # Extract the generalStatistics part if it exists
                        res = data.get("generalStatistic", data)
                        return res if isinstance(res, dict) else {}
                return {}
        except Exception as e:
            _LOGGER.debug("Error fetching global statistics: %s", e)
            return {}

    async def fetch_baskets_for_location(
        self, entry_id: str, lat: float, lon: float, dist: float
    ) -> list[dict[str, Any]]:
        """Fetch baskets for a specific location."""
        # The API expects kilometres; retrying with metres only yields
        # 404 "Invalid query parameter distance".
        return await self._fetch_baskets_raw(entry_id, lat, lon, dist)

    async def _fetch_baskets_raw(
        self, entry_id: str, lat: float, lon: float, dist: float
    ) -> list[dict[str, Any]]:
        """Fetch baskets for a specific location using raw parameters."""
        # Ensure parameters are correctly typed and formatted
        f_lat = f"{float(lat):.6f}"
        f_lon = f"{float(lon):.6f}"
        int(float(dist))
        url = f"{self.base_url}/api/baskets/nearby?lat={f_lat}&lon={f_lon}"

        try:
            async with (
                asyncio.timeout(15),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                _LOGGER.debug(
                    "Baskets API %s returned status: %s", url, response.status
                )
                if response.status == 200:
                    json_data = await response.json()
                    if not json_data:
                        _LOGGER.debug("Baskets API returned an empty 200 OK response")
                    json_data = await self._add_basket_coordinates(json_data)
                    return self._process_baskets_for_location(entry_id, json_data)

                if response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access, token might be expired."
                    )

                body = await response.text()
                _LOGGER.warning(
                    "Baskets API failed with status %s: %s",
                    response.status,
                    summarize_http_error(body),
                )
                return []
        except AuthenticationFailed:
            raise
        except Exception as e:
            _LOGGER.debug("Error in _fetch_baskets_raw: %s", format_exception(e))
            return []

    async def _add_basket_coordinates(self, json_data: Any) -> Any:
        """Enrich baskets with coordinates.

        /api/baskets/nearby only reports distanceInKm; the map markers carry the
        actual position that the geo_location platform needs.
        """
        if not isinstance(json_data, list) or not json_data:
            return json_data
        markers = await self._fetch_markers("baskets", timedelta(minutes=10))
        by_id = {m.get("id"): m for m in markers if isinstance(m, dict)}
        for basket in json_data:
            if not isinstance(basket, dict) or basket.get("latitude") is not None:
                continue
            marker = by_id.get(basket.get("id"))
            if marker:
                basket["latitude"] = marker.get("lat")
                basket["longitude"] = marker.get("lon")
        return json_data

    def _process_baskets_for_location(
        self, entry_id: str, json_data: Any
    ) -> list[dict[str, Any]]:
        """Process basket data for a specific location context."""
        entry = self.entries.get(entry_id)
        if not entry:
            return []

        keywords_raw = (
            entry.options.get(CONF_KEYWORDS, entry.data.get(CONF_KEYWORDS, "")) or ""
        )
        keywords = [
            k.strip().lower() for k in str(keywords_raw).split(",") if k.strip()
        ]

        baskets: list[dict[str, Any]] = []

        baskets_data = []
        if isinstance(json_data, list):
            baskets_data = json_data
        elif isinstance(json_data, dict):
            for key in ("baskets", "data", "items", "nearby"):
                if key in json_data and isinstance(json_data[key], list):
                    baskets_data = json_data[key]
                    break
            else:
                _LOGGER.debug(
                    "Baskets dict does not contain recognized list key. Keys: %s",
                    list(json_data.keys()),
                )

        if not baskets_data and json_data:
            _LOGGER.debug(
                "Baskets API returned data but no list was found or it is empty. Status: 200"
            )

        _LOGGER.debug(
            "Found %d baskets in raw data for location %s", len(baskets_data), entry_id
        )

        # Ensure all elements are dicts and have an ID
        baskets_data = [b for b in baskets_data if isinstance(b, dict) and b.get("id")]
        baskets_data = sorted(
            baskets_data, key=lambda x: str(x.get("id", "")), reverse=True
        )

        for basket in baskets_data:
            basket_id = basket.get("id")
            if not basket_id:
                continue

            until_str = "Unknown"
            until_raw = basket.get("until")
            if until_raw:
                try:
                    if isinstance(until_raw, (int, float)):
                        until_str = datetime.fromtimestamp(until_raw, tz=UTC).strftime(
                            "%c"
                        )
                    else:
                        dt = datetime.fromisoformat(
                            str(until_raw).replace("Z", "+00:00")
                        )
                        until_str = dt.strftime("%c")
                except Exception:
                    until_str = str(until_raw)

            picture = basket.get("picture")
            if picture and str(picture).lower() != "none" and picture != "unavailable":
                pic_s = str(picture).strip()
                if not pic_s.startswith("http"):
                    if pic_s.startswith("/"):
                        picture = f"{self.base_url}{pic_s}"
                    else:
                        picture = f"{self.base_url}/api/uploads/{pic_s}"
                else:
                    picture = pic_s
            else:
                picture = None

            location = basket.get("location")
            if isinstance(location, dict):
                lat = location.get("latitude") or location.get("lat")
                lon = location.get("longitude") or location.get("lon")
            else:
                lat = basket.get("latitude") or basket.get("lat")
                lon = basket.get("longitude") or basket.get("lon")

            maps_link = (
                f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
                if lat is not None and lon is not None
                else "unavailable"
            )

            desc = basket.get("description") or ""
            match_keywords = False

            if keywords:
                desc_lower = str(desc).lower()
                for keyword in keywords:
                    if keyword in desc_lower:
                        match_keywords = True
                        break

            user_name = basket.get("user_name")
            creator = basket.get("creator")
            if not user_name and isinstance(creator, dict):
                user_name = creator.get("name")

            parsed_basket = {
                "id": basket_id,
                "description": desc,
                "available_until": until_str,
                "picture": picture,
                "latitude": lat,
                "longitude": lon,
                "maps": maps_link,
                "keyword_match": match_keywords,
                "user_name": user_name,
            }

            if match_keywords and basket_id not in self._seen_baskets:
                self._seen_baskets.add(basket_id)
                if not self._is_first_update:
                    self.hass.bus.async_fire(f"{DOMAIN}_keyword_match", parsed_basket)

            baskets.append(parsed_basket)

        return baskets

    async def fetch_food_share_points_for_location(
        self, lat: float, lon: float, dist: float
    ) -> list[dict[str, Any]]:
        """Fetch Fairteiler around a location.

        /api/foodSharePoints/nearby no longer exists. The map marker endpoint
        returns every food share point with coordinates, so the radius is applied
        locally and only nearby entries are resolved in detail.
        """
        markers = await self._fetch_markers("food-share-points", timedelta(hours=6))
        nearby = []
        for marker in markers:
            m_lat, m_lon = marker.get("lat"), marker.get("lon")
            if m_lat is None or m_lon is None:
                continue
            try:
                if haversine_km(lat, lon, float(m_lat), float(m_lon)) <= dist:
                    nearby.append(marker)
            except (TypeError, ValueError):
                continue

        # ponytail: cap the detail fan-out, a huge radius would otherwise issue
        # hundreds of requests per update. Raise it if someone needs more.
        nearby = nearby[:MAX_FAIRTEILER_DETAILS]

        semaphore = asyncio.Semaphore(5)

        async def build(marker: dict[str, Any]) -> dict[str, Any] | None:
            async with semaphore:
                return await self._build_food_share_point(marker)

        results = await asyncio.gather(
            *(build(m) for m in nearby), return_exceptions=True
        )
        points: list[dict[str, Any]] = []
        for res in results:
            if isinstance(res, AuthenticationFailed):
                raise res
            if isinstance(res, dict):
                points.append(res)
        return points
