"""Extracted methods (part 1) for FoodsharingCoordinator."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.update_coordinator import (
    UpdateFailed,
)

from .const import (
    DOMAIN,
)
from .helpers import format_exception, summarize_http_error

_LOGGER = logging.getLogger(__name__)
MAX_FAIRTEILER_DETAILS = 25
MAX_MESSAGE_PREVIEW = 500

from .coordinator import AuthenticationFailed  # noqa: E402


class _FoodsharingCoordinatorPart1Mixin:
    """Mixin part 1 for FoodsharingCoordinator."""

    if TYPE_CHECKING:
        import asyncio
        from datetime import datetime

        import aiohttp
        from homeassistant import config_entries
        from homeassistant.core import HomeAssistant

        _is_first_update: bool
        user_id: str | None
        _marker_cache: dict[str, tuple[datetime, list[dict[str, Any]]]]
        _seen_fairteiler_posts: set[int]
        authenticated_headers: Any
        base_url: str
        hass: HomeAssistant
        session: aiohttp.ClientSession

    async def _build_food_share_point(
        self, marker: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Turn a map marker into a Fairteiler entry including its latest wall post."""
        fp_id = marker.get("id")
        if not fp_id:
            return None

        entry: dict[str, Any] = {
            "id": fp_id,
            "name": marker.get("name", "Unknown Fairteiler"),
            "latitude": marker.get("lat"),
            "longitude": marker.get("lon"),
            "description": None,
            "address": None,
            "picture": None,
            "latest_post": None,
        }

        try:
            async with (
                asyncio.timeout(10),
                self.session.get(
                    f"{self.base_url}/api/food-share-points/{fp_id}",
                    headers=self.authenticated_headers,
                ) as response,
            ):
                if response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching fairteiler."
                    )
                if response.status == 200:
                    detail = await response.json()
                    if isinstance(detail, dict):
                        entry["description"] = detail.get("description")
                        address = detail.get("address")
                        if isinstance(address, dict):
                            entry["address"] = ", ".join(
                                str(address[k])
                                for k in ("street", "postalCode", "city")
                                if address.get(k)
                            )
                        picture = detail.get("picture")
                        if picture and not str(picture).startswith("http"):
                            picture = f"{self.base_url}/images/{picture}"
                        entry["picture"] = picture
                        location = detail.get("location")
                        if isinstance(location, dict):
                            entry["latitude"] = location.get("lat", entry["latitude"])
                            entry["longitude"] = location.get("lon", entry["longitude"])
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching fairteiler %s: %s", fp_id, e)

        await self._attach_latest_wall_post(fp_id, entry)
        return entry

    async def _attach_latest_wall_post(self, fp_id: int, entry: dict[str, Any]) -> None:
        """Fetch the newest wall post of a Fairteiler and fire an event for it."""
        # The wall moved to the generic /api/walls/{target}/{targetId} endpoint,
        # which answers with {"posts": [...]} instead of a bare list.
        url = f"{self.base_url}/api/walls/fairteiler/{fp_id}"
        try:
            async with (
                asyncio.timeout(5),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching fairteiler wall."
                    )
                if response.status != 200:
                    return
                data = await response.json()

            posts = data.get("posts") if isinstance(data, dict) else data
            if not isinstance(posts, list) or not posts:
                return

            latest_post = posts[0]
            entry["latest_post"] = latest_post
            post_id = latest_post.get("id") if isinstance(latest_post, dict) else None
            if post_id and post_id not in self._seen_fairteiler_posts:
                self._seen_fairteiler_posts.add(post_id)
                if not self._is_first_update:
                    self.hass.bus.async_fire(
                        f"{DOMAIN}_fairteiler_post",
                        {
                            "fairteiler_id": fp_id,
                            "fairteiler_name": entry.get("name"),
                            "post": latest_post,
                        },
                    )
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching wall for fairteiler %s: %s", fp_id, e)

    async def _fetch_markers(self, kind: str, ttl: timedelta) -> list[dict[str, Any]]:
        """Fetch and cache /api/map/markers/{kind} (the only source with coordinates)."""
        cached = self._marker_cache.get(kind)
        now = datetime.now()
        if cached and now - cached[0] < ttl:
            return cached[1]

        url = f"{self.base_url}/api/map/markers/{kind}"
        try:
            async with (
                asyncio.timeout(20),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching map markers."
                    )
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, list):
                        self._marker_cache[kind] = (now, data)
                        return data
                _LOGGER.debug(
                    "Map markers %s returned status %s", kind, response.status
                )
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching %s markers: %s", kind, e)
        return cached[1] if cached else []

    async def fetch_pickups(self) -> list[dict[str, Any]]:
        """Fetch upcoming pickups for the user."""
        user_id = self.user_id or "current"
        url = f"{self.base_url}/api/users/{user_id}/pickups/registered"

        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, list):
                        return data
                    elif isinstance(data, dict):
                        result = data.get("pickups", data.get("data", []))
                        return result if isinstance(result, list) else []
                elif response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching pickups."
                    )
                elif response.status in (403, 404):
                    _LOGGER.debug(
                        "Pickups not accessible (status %s). User might not be a Foodsaver.",
                        response.status,
                    )
                    return []
                else:
                    body = await response.text()
                    _LOGGER.warning(
                        "Error fetching pickups: HTTP %s - %s",
                        response.status,
                        summarize_http_error(body),
                    )
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.warning("Error fetching pickups: %s", format_exception(e))
        return []

    async def fetch_own_baskets(self) -> list[dict[str, Any]]:
        """Fetch active baskets created by the user."""
        url = f"{self.base_url}/api/users/current/baskets"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, list):
                        return [d for d in data if isinstance(d, dict)]
                    if isinstance(data, dict):
                        result = data.get("baskets", [])
                        return result if isinstance(result, list) else []
                elif response.status == 401:
                    raise AuthenticationFailed(
                        "Unauthorized access while fetching own baskets."
                    )
                else:
                    _LOGGER.debug(
                        "Own baskets not accessible (status %s).", response.status
                    )
        except (AuthenticationFailed, UpdateFailed):
            raise
        except Exception as e:
            _LOGGER.debug("Error fetching own baskets: %s", e)
        return []

    async def _ensure_user_id(self) -> str | None:
        """Return the numeric user id, resolving it once via /api/users/current."""
        if self.user_id:
            return self.user_id
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(
                    f"{self.base_url}/api/users/current",
                    headers=self.authenticated_headers,
                ) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, dict) and data.get("id"):
                        self.user_id = str(data["id"])
        except Exception as e:
            _LOGGER.debug("Could not resolve user id: %s", e)
        return self.user_id

    async def fetch_user_statistics(self) -> dict[str, Any]:
        """Fetch user-specific statistics.

        There is no dedicated stats endpoint anymore; the numbers live in the
        profile details as {"stats": {"count": ..., "weight": ...}}.
        """
        profile = await self.fetch_user_profile()
        stats = profile.get("stats") if isinstance(profile, dict) else None
        if not isinstance(stats, dict):
            return {}
        return {
            "fetchCount": stats.get("count", 0),
            "fetchWeight": stats.get("weight", 0),
        }

    async def fetch_user_profile(self) -> dict[str, Any]:
        """Fetch the current user profile.

        /api/users/current only returns id/name/avatar; the details endpoint also
        carries regionId, regionName and the user's own pickup statistics.
        """
        url = f"{self.base_url}/api/users/current/details"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if isinstance(data, dict):
                        if data.get("id") and not self.user_id:
                            self.user_id = str(data["id"])
                        return data
        except Exception as e:
            _LOGGER.debug("Error fetching profile: %s", e)
        return {}

    async def fetch_bananas(self) -> dict[str, Any]:
        """Fetch user banana metadata (thanks ratings)."""
        user_id = await self._ensure_user_id()
        if not user_id:
            return {}
        # This endpoint does not accept the "current" alias.
        url = f"{self.base_url}/api/users/{user_id}/bananas/meta"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    return data if isinstance(data, dict) else {}
        except Exception as e:
            _LOGGER.debug("Error fetching bananas: %s", e)
        return {}

    async def fetch_buddies(self) -> list[dict[str, Any]]:
        """Fetch user buddylist."""
        url = f"{self.base_url}/api/users/current/buddies"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    # The API wraps the list: {"buddies": [...], "myRequests": [...]}
                    if isinstance(data, dict):
                        data = data.get("buddies", [])
                    return data if isinstance(data, list) else []
        except Exception as e:
            _LOGGER.debug("Error fetching buddies: %s", e)
        return []

    async def fetch_region_statistics(self, region_id: int) -> dict[str, Any]:
        """Fetch pickup statistics for a region.

        The old /api/regions/{id}/statistics endpoint is gone; only the pickup
        statistics remain, newest entry first.
        """
        url = f"{self.base_url}/api/regions/{region_id}/statistics/pickups"
        try:
            async with (
                asyncio.timeout(10),
                self.session.get(url, headers=self.authenticated_headers) as response,
            ):
                if response.status == 200:
                    data = await response.json()
                    if not isinstance(data, dict):
                        return {}
                    monthly = data.get("monthly") or []
                    current = (
                        monthly[0] if monthly and isinstance(monthly[0], dict) else {}
                    )
                    return {
                        "month": current.get("date"),
                        "numberOfPickups": current.get("numberOfPickups"),
                        "numberOfStores": current.get("numberOfStores"),
                        "numberOfSlots": current.get("numberOfSlots"),
                        "numberOfFoodsavers": current.get("numberOfFoodsavers"),
                    }
        except Exception as e:
            _LOGGER.debug("Error fetching region stats: %s", e)
        return {}

    def _normalize_account_results(
        self, results: dict[str, Any]
    ) -> tuple[
        int,
        int,
        list[dict[str, Any]],
        list[dict[str, Any]],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        list[dict[str, Any]],
        dict[str, Any],
    ]:
        """Normalize account results, using defaults for failures."""
        task_defaults = {
            "messages": 0,
            "bells": 0,
            "pickups": [],
            "own_baskets": [],
            "global_stats": {},
            "user_stats": {},
            "profile": {},
            "bananas": {},
            "buddies": [],
            "region_stats": {},
        }

        normalized: dict[str, Any] = {}
        for key, default in task_defaults.items():
            val = results.get(key)
            if isinstance(val, Exception) or val is None:
                if isinstance(val, Exception):
                    _LOGGER.debug("Error in %s task: %s", key, val)
                normalized[key] = default
            else:
                normalized[key] = val

        return (
            int(normalized["messages"]),
            int(normalized["bells"]),
            normalized["pickups"],
            normalized["own_baskets"],
            normalized["global_stats"],
            normalized["user_stats"],
            normalized["profile"],
            normalized["bananas"],
            normalized["buddies"],
            normalized["region_stats"],
        )
