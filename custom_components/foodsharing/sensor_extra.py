"""Extracted sensor classes (extra) for sensor."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import ATTR_ATTRIBUTION
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTRIBUTION,
    DOMAIN,
)
from .coordinator import FoodsharingCoordinator

_LOGGER = logging.getLogger(__name__)



class FoodsharingGlobalStatsSensor(
    CoordinatorEntity[FoodsharingCoordinator], SensorEntity
):  # type: ignore[misc]
    """Represents global Foodsharing.de statistics."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "kg"
    _attr_device_class = None
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:earth"
    _attr_translation_key = "global_stats"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FoodsharingCoordinator, email: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.email = email
        self._attr_unique_id = f"foodsharing_global_statistics_{email}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, email)},
            name=f"Foodsharing Account ({email})",
            manufacturer="foodsharing.de",
            model="Account",
        )

    @property
    def native_value(self) -> float:
        """Return the total weight saved globally (in kg)."""
        stats = self.coordinator.data.get("account", {}).get("global_stats", {})
        return float(stats.get("fetchWeight", 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        stats = self.coordinator.data.get("account", {}).get("global_stats", {})
        return {
            "rescue_missions": stats.get("fetchCount"),
            "foodsavers": stats.get("countAllFoodsaver"),
            "cooperating_companies": stats.get("cooperationsCount"),
            "active_fairteiler": stats.get("countActiveFoodSharePoints"),
            "total_baskets": stats.get("totalBaskets"),
            ATTR_ATTRIBUTION: ATTRIBUTION,
        }


class FoodsharingUserStatsSensor(
    CoordinatorEntity[FoodsharingCoordinator], SensorEntity
):  # type: ignore[misc]
    """Represents user-specific Foodsharing statistics."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "pickups"
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:account-star"
    _attr_translation_key = "user_stats"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FoodsharingCoordinator, email: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.email = email
        self._attr_unique_id = f"foodsharing_user_stats_{email}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, email)},
            name=f"Foodsharing Account ({email})",
            manufacturer="foodsharing.de",
            model="Account",
        )

    @property
    def native_value(self) -> int:
        """Return the number of rescues by the user."""
        stats = self.coordinator.data.get("account", {}).get("user_stats", {})
        return int(stats.get("pickup_count", stats.get("fetchCount", 0)))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        stats = self.coordinator.data.get("account", {}).get("user_stats", {})
        return {
            "weight_saved_kg": stats.get("weight_saved", stats.get("fetchWeight")),
            "rating": stats.get("rating"),
            "member_since": stats.get("member_since"),
            ATTR_ATTRIBUTION: ATTRIBUTION,
        }


class FoodsharingBuddiesSensor(CoordinatorEntity[FoodsharingCoordinator], SensorEntity):  # type: ignore[misc]
    """Displays the number of buddies."""

    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FoodsharingCoordinator, email: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.email = email
        self._attr_has_entity_name = True
        self.translation_key = "buddies"
        self._unique_id_base = f"Foodsharing-Buddies-{email}"
        self._attr_unique_id = self._unique_id_base
        self._attr_icon = "mdi:account-group"
        self._attr_native_unit_of_measurement = "buddies"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, email)},
            name=f"Foodsharing Account ({email})",
            manufacturer="foodsharing.de",
            model="Account",
        )

    @property
    def native_value(self) -> int:
        """Return the number of buddies."""
        data = self.coordinator.data.get("account", {}).get("buddies", [])
        return len(data) if isinstance(data, list) else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return buddy details as attributes."""
        buddies = self.coordinator.data.get("account", {}).get("buddies", [])
        return {
            "buddies": buddies,
            ATTR_ATTRIBUTION: ATTRIBUTION,
        }


class FoodsharingBananasSensor(CoordinatorEntity[FoodsharingCoordinator], SensorEntity):  # type: ignore[misc]
    """Displays the number of received bananas (thank-yous)."""

    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FoodsharingCoordinator, email: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.email = email
        self._attr_has_entity_name = True
        self.translation_key = "bananas"
        self._unique_id_base = f"Foodsharing-Bananas-{email}"
        self._attr_unique_id = self._unique_id_base
        self._attr_icon = "mdi:food-apple"  # No banana icon in MDI
        self._attr_native_unit_of_measurement = "bananas"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, email)},
            name=f"Foodsharing Account ({email})",
            manufacturer="foodsharing.de",
            model="Account",
        )

    @property
    def native_value(self) -> int:
        """Return the number of received bananas."""
        data = self.coordinator.data.get("account", {}).get("bananas", {})
        return data.get("receivedCount", 0) if isinstance(data, dict) else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return banana details as attributes."""
        data = self.coordinator.data.get("account", {}).get("bananas", {})
        return {
            "given": data.get("givenCount", 0),
            ATTR_ATTRIBUTION: ATTRIBUTION,
        }


class FoodsharingRegionStatsSensor(
    CoordinatorEntity[FoodsharingCoordinator], SensorEntity
):  # type: ignore[misc]
    """Displays statistics for the user's home region."""

    def __init__(self, coordinator: FoodsharingCoordinator, email: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.email = email
        self._attr_has_entity_name = True
        self.translation_key = "region_stats"
        self._unique_id_base = f"Foodsharing-Region-Stats-{email}"
        self._attr_unique_id = self._unique_id_base
        self._attr_icon = "mdi:map-outline"
        self._attr_native_unit_of_measurement = "pickups"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, email)},
            name=f"Foodsharing Account ({email})",
            manufacturer="foodsharing.de",
            model="Account",
        )
        self.entity_registry_enabled_default = False

    @property
    def native_value(self) -> Any:
        """Return the number of pickups in the region this month.

        The API no longer exposes saved weight per region, only pickup statistics.
        """
        data = self.coordinator.data.get("account", {}).get("region_stats", {})
        return data.get("numberOfPickups")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return region statistics as attributes."""
        data = self.coordinator.data.get("account", {}).get("region_stats", {})
        region_id = self.coordinator.region_id
        profile = self.coordinator.data.get("account", {}).get("profile", {})
        region_name = profile.get("regionName")

        return {
            "region_id": region_id,
            "region_name": region_name,
            "month": data.get("month"),
            "pickups": data.get("numberOfPickups"),
            "stores": data.get("numberOfStores"),
            "slots": data.get("numberOfSlots"),
            "foodsavers": data.get("numberOfFoodsavers"),
            ATTR_ATTRIBUTION: ATTRIBUTION,
        }
