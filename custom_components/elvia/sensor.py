"""Sensor file for Elvia."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import ElviaConfigEntry
from .coordinator import ElviaDataUpdateCoordinator
from .entity import ElviaEntity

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
    entities.extend(
        ElviaDerivedSensor(coordinator, description)
        for description in DERIVED_SENSORS
        if coordinator.power_sensor is not None or not description.needs_power_sensor
    )

    async_add_entities(entities)


class ElviaSensor(ElviaEntity, SensorEntity):
    """Base class for Elvia sensors."""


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


# --- Derived sensors ---------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ElviaDerivedSensorDescription(SensorEntityDescription):
    """A sensor computed by the coordinator rather than read from the API."""

    value_fn: Callable[[ElviaDataUpdateCoordinator], StateType | Any]
    attributes_fn: Callable[[ElviaDataUpdateCoordinator], dict[str, Any] | None] = (
        lambda _: None
    )
    available_fn: Callable[[ElviaDataUpdateCoordinator], bool] = lambda _: True
    needs_power_sensor: bool = False


def _capacity_attributes(coordinator: ElviaDataUpdateCoordinator) -> dict[str, Any]:
    capacity = coordinator.capacity or {}
    extra = None
    if capacity.get("next_step_monthly_price") is not None:
        extra = capacity["next_step_monthly_price"] - capacity["monthly_price"]
    attributes = {
        "average_max_hours": capacity.get("average"),
        "capacity_step": capacity.get("level_info"),
        "monthly_price": capacity.get("monthly_price"),
        "next_step_threshold": capacity.get("next_step_threshold"),
        "next_step_extra_cost_per_month": extra,
    }
    live = coordinator.capacity_live(dt_util.now())
    if live is not None:
        attributes["used_this_hour"] = live["used"]
        attributes["remaining_this_hour"] = live["remaining"]
    return attributes


def _cost_attributes(coordinator: ElviaDataUpdateCoordinator) -> dict[str, Any]:
    cost = coordinator.month_cost or {}
    data_until = cost.get("data_until")
    return {
        "energy_cost": cost.get("energy_cost"),
        "fixed_cost": cost.get("fixed_cost"),
        "consumption_kwh": cost.get("energy_kwh"),
        "metered_until": data_until.isoformat() if data_until else None,
    }


def _live(coordinator: ElviaDataUpdateCoordinator, key: str) -> Any:
    live = coordinator.capacity_live(dt_util.now())
    return None if live is None else live[key]


DERIVED_SENSORS: tuple[ElviaDerivedSensorDescription, ...] = (
    ElviaDerivedSensorDescription(
        key="capacity_headroom",
        name="Capacity headroom this hour",
        icon="mdi:gauge",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        value_fn=lambda c: c.capacity["headroom"] if c.capacity else None,
        attributes_fn=_capacity_attributes,
        available_fn=lambda c: c.capacity is not None,
    ),
    ElviaDerivedSensorDescription(
        key="consumption_this_hour",
        name="Consumption this hour",
        icon="mdi:home-lightning-bolt",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=3,
        value_fn=lambda c: _live(c, "used"),
        attributes_fn=lambda c: {
            "projected": _live(c, "projected"),
            "complete_hour": _live(c, "complete"),
        },
        available_fn=lambda c: c.hour_energy.power is not None,
        needs_power_sensor=True,
    ),
    ElviaDerivedSensorDescription(
        key="next_price_change",
        name="Next energy price change",
        icon="mdi:clock-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: c.next_price_change["time"] if c.next_price_change else None,
        attributes_fn=lambda c: {
            "energy_price": (c.next_price_change or {}).get("energy_price"),
            "level": (c.next_price_change or {}).get("level"),
        },
        available_fn=lambda c: c.meteringpoint is not None,
    ),
    ElviaDerivedSensorDescription(
        key="grid_cost_month",
        name="Grid cost this month",
        icon="mdi:cash",
        native_unit_of_measurement="NOK",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value_fn=lambda c: c.month_cost["cost"] if c.month_cost else None,
        attributes_fn=_cost_attributes,
        available_fn=lambda c: c.month_cost is not None,
    ),
    ElviaDerivedSensorDescription(
        key="grid_cost_forecast",
        name="Grid cost forecast this month",
        icon="mdi:cash-clock",
        native_unit_of_measurement="NOK",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=0,
        value_fn=lambda c: c.month_cost["forecast"] if c.month_cost else None,
        available_fn=lambda c: c.month_cost is not None,
    ),
)


class ElviaDerivedSensor(ElviaSensor):
    """Sensor whose value is computed from several Elvia responses."""

    entity_description: ElviaDerivedSensorDescription

    @property
    def available(self) -> bool:
        """Return True when the data behind the value is available."""
        return super().available and self.entity_description.available_fn(
            self.coordinator
        )

    @property
    def native_value(self) -> StateType | Any:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        return self.entity_description.attributes_fn(self.coordinator)
