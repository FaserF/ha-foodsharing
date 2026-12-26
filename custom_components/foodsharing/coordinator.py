import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# Upper bound for per-update Fairteiler detail lookups.
MAX_FAIRTEILER_DETAILS = 25

# Message bodies are exposed as state attributes and therefore end up in the
# recorder database, so they are truncated.
MAX_MESSAGE_PREVIEW = 500


def _shorten(text: Any) -> Any:
    """Truncate a message body for use in state attributes."""
    if not isinstance(text, str) or len(text) <= MAX_MESSAGE_PREVIEW:
        return text
    return text[:MAX_MESSAGE_PREVIEW] + "…"


class AuthenticationFailed(UpdateFailed):
    """Exception to indicate authentication failure."""


from .coordinator_part1 import _FoodsharingCoordinatorPart1Mixin  # noqa: E402
from .coordinator_part2 import _FoodsharingCoordinatorPart2Mixin  # noqa: E402
from .coordinator_part3 import _FoodsharingCoordinatorPart3Mixin  # noqa: E402
from .coordinator_part4 import _FoodsharingCoordinatorPart4Mixin  # noqa: E402


class FoodsharingCoordinator(
    _FoodsharingCoordinatorPart1Mixin,
    _FoodsharingCoordinatorPart2Mixin,
    _FoodsharingCoordinatorPart3Mixin,
    _FoodsharingCoordinatorPart4Mixin,
    DataUpdateCoordinator[dict[str, Any]],
):  # type: ignore[misc]
    """Class to manage fetching Foodsharing data for a single account."""

    def __init__(self, hass: HomeAssistant, email: str, password: str) -> None:
        """Initialize."""
        self.email = email
        self.password = password
        self.hass = hass
        self.session = async_get_clientsession(hass)
        self.entries: dict[str, config_entries.ConfigEntry] = {}

        self._seen_messages: set[int] = set()
        self._seen_bells: set[int] = set()
        self._seen_fairteiler_posts: set[int] = set()
        self._marker_cache: dict[str, tuple[datetime, list[dict[str, Any]]]] = {}
        self.unread_conversations: list[dict[str, Any]] = []
        self.unread_bells: list[dict[str, Any]] = []
        self._seen_baskets: set[int] = set()
        self._is_first_update = True
        self._2fa_pending = False
        self._user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        )
        self.user_id: str | None = None
        self.region_id: int | None = None
        self.stats: dict[str, Any] = {}
        self._last_stats_update: datetime | None = None
        self._cached_stats: dict[str, Any] = {}
        self._xsrf_token: str | None = None
        self.base_url = "https://foodsharing.de"
        self._update_base_url()

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{email}",
            update_interval=timedelta(minutes=2),
        )
        self._session_file = hass.config.path(
            ".storage",
            f"foodsharing_session_{email.replace('@', '_').replace('.', '_')}.json",
        )
