"""Base entity for Elvia."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ElviaDataUpdateCoordinator

# The unique_id is "elvia_" + key. Keys must not change, or Home Assistant
# creates new entities and loses the history of the old ones.
UNIQUE_ID_PREFIX = "elvia"


def device_info(coordinator: ElviaDataUpdateCoordinator) -> DeviceInfo:
    """Describe the metering point as a device."""

    info = DeviceInfo(
        identifiers={(DOMAIN, coordinator.api.metering_point_id)},
        configuration_url="https://www.elvia.no/logg-inn/",
    )
    if coordinator.meteringpoint is not None:
        tariff_type = coordinator.meteringpoint.gridTariff.tariffType
        info["name"] = tariff_type.title
        info["manufacturer"] = tariff_type.companyName
        info["model"] = tariff_type.tariffKey
    return info


class ElviaEntity(CoordinatorEntity[ElviaDataUpdateCoordinator]):
    """Base class for Elvia entities."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        description: EntityDescription,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{UNIQUE_ID_PREFIX}_{description.key}"
        self._attr_device_info = device_info(coordinator)
