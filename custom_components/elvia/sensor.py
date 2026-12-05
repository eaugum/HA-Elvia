"""Sensor file for Elvia."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ElviaConfigEntry
from .const import DOMAIN
from .coordinator import ElviaDataUpdateCoordinator

# The unique_id is "elvia_" + key. Keys must not change, or Home Assistant
# creates new entities and loses the history of the old ones.
UNIQUE_ID_PREFIX = "elvia"
MAX_HOUR_UNIT = "kWh"

PRICE_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="fixed_price_hourly",
        name="Fixed price hourly",
        icon="mdi:currency-usd",
        native_unit_of_measurement="NOK/h",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="fixed_price_level_info",
        name="Fixed price level info",
    ),
    SensorEntityDescription(
        key="fixed_price_level",
        name="Fixed price monthly level",
        native_unit_of_measurement="NOK/month",
    ),
    SensorEntityDescription(
        key="energy_price",
        name="Energy price",
        icon="mdi:currency-usd",
        native_unit_of_measurement="NOK/kWh",
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElviaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add sensor entities from a config_entry."""

    coordinator = entry.runtime_data

    entities: list[ElviaSensor] = [
        ElviaPriceSensor(coordinator, description) for description in PRICE_SENSORS
    ]
    for current_month in (True, False):
        entities.append(ElviaMaxHourAverageSensor(coordinator, current_month))
        entities.extend(
            ElviaMaxHourSensor(coordinator, current_month, index) for index in (1, 2, 3)
        )

    async_add_entities(entities)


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


class ElviaSensor(CoordinatorEntity[ElviaDataUpdateCoordinator], SensorEntity):
    """Base class for Elvia sensors."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize."""

        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{UNIQUE_ID_PREFIX}_{description.key}"
        self._attr_device_info = device_info(coordinator)


class ElviaPriceSensor(ElviaSensor):
    """A price read from the coordinator attribute named by the key."""

    @property
    def native_value(self) -> StateType:
        """Return the state."""
        return getattr(self.coordinator, self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the whole day's tariff on the energy price sensor."""
        if self.entity_description.key != "energy_price":
            return None
        return {"daily_tariff": self.coordinator.tariff_prices}


class ElviaMaxHourBaseSensor(ElviaSensor):
    """Shared behaviour for the max hour sensors."""

    month: str

    @property
    def available(self) -> bool:
        """Unavailable while max hours cannot be fetched."""
        return super().available and self.coordinator.maxhours_available

    @property
    def _month_data(self) -> dict[str, Any]:
        return self.coordinator.mapped_maxhours[self.month]


class ElviaMaxHourAverageSensor(ElviaMaxHourBaseSensor):
    """Average of the three max hours in a month."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        current_month: bool,
    ) -> None:
        """Initialize."""

        self.month = "current_month" if current_month else "previous_month"
        month_str = "current month" if current_month else "previous month"
        super().__init__(
            coordinator,
            SensorEntityDescription(
                # No underscore before the month: kept for existing unique_ids.
                key=f"average_max_hours{self.month}",
                name=f"Average max hours {month_str}",
                icon="mdi:lightning-bolt",
                state_class=SensorStateClass.MEASUREMENT,
            ),
        )

    @property
    def native_value(self) -> StateType:
        """Return the state."""
        return self._month_data["average"]

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit reported by Elvia."""
        return self._month_data["uom"] or MAX_HOUR_UNIT


class ElviaMaxHourSensor(ElviaMaxHourBaseSensor):
    """One of the three max hours in a month; 1 is the highest."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        current_month: bool,
        index: int,
    ) -> None:
        """Initialize."""

        self.index = str(index)
        self.month = "current_month" if current_month else "previous_month"
        month_str = "current month" if current_month else "previous month"
        super().__init__(
            coordinator,
            SensorEntityDescription(
                key=f"max_hour_{self.month}_{index}",
                name=f"Max hour {index} {month_str}",
                icon="mdi:lightning-bolt",
                state_class=SensorStateClass.MEASUREMENT,
            ),
        )

    @property
    def _hour(self) -> dict[str, Any]:
        return self._month_data[self.index]

    @property
    def native_value(self) -> StateType:
        """Return the state."""
        return self._hour["value"]

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit reported by Elvia."""
        return self._hour["uom"] or MAX_HOUR_UNIT

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when the max hour happened."""
        return {"startTime": self._hour["startTime"], "endTime": self._hour["endTime"]}
