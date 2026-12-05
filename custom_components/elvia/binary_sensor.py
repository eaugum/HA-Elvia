"""Binary sensors for Elvia."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import ElviaConfigEntry
from .coordinator import ElviaDataUpdateCoordinator
from .entity import ElviaEntity


@dataclass(frozen=True, kw_only=True)
class ElviaBinarySensorDescription(BinarySensorEntityDescription):
    """Describes an Elvia binary sensor."""

    is_on_fn: Callable[[ElviaDataUpdateCoordinator], bool | None]
    attributes_fn: Callable[[ElviaDataUpdateCoordinator], dict[str, Any] | None] = (
        lambda _: None
    )
    available_fn: Callable[[ElviaDataUpdateCoordinator], bool] = lambda _: True
    needs_power_sensor: bool = False


def _risk_attributes(coordinator: ElviaDataUpdateCoordinator) -> dict[str, Any]:
    live = coordinator.capacity_live(dt_util.now()) or {}
    capacity = coordinator.capacity or {}
    return {
        "used_this_hour": live.get("used"),
        "projected_this_hour": live.get("projected"),
        "headroom": capacity.get("headroom"),
        "power_kw": live.get("power"),
        "complete_hour": live.get("complete"),
    }


BINARY_SENSORS: tuple[ElviaBinarySensorDescription, ...] = (
    ElviaBinarySensorDescription(
        key="low_energy_price",
        name="Low grid energy price",
        icon="mdi:cash-check",
        is_on_fn=lambda c: (
            None if c.energy_level is None else c.energy_level == "CHEAP"
        ),
        attributes_fn=lambda c: {
            "level": c.energy_level,
            "next_change": (
                c.next_price_change["time"].isoformat() if c.next_price_change else None
            ),
        },
        available_fn=lambda c: c.energy_level is not None,
    ),
    ElviaBinarySensorDescription(
        key="capacity_step_at_risk",
        name="Capacity step at risk",
        icon="mdi:alert-octagon",
        is_on_fn=lambda c: (c.capacity_live(dt_util.now()) or {}).get("at_risk"),
        attributes_fn=_risk_attributes,
        available_fn=lambda c: c.capacity is not None
        and c.hour_energy.power is not None,
        needs_power_sensor=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElviaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add binary sensor entities from a config_entry."""

    coordinator = entry.runtime_data
    async_add_entities(
        ElviaBinarySensor(coordinator, description)
        for description in BINARY_SENSORS
        if coordinator.power_sensor is not None or not description.needs_power_sensor
    )


class ElviaBinarySensor(ElviaEntity, BinarySensorEntity):
    """An Elvia binary sensor."""

    entity_description: ElviaBinarySensorDescription

    @property
    def available(self) -> bool:
        """Return True when the data behind the value is available."""
        return super().available and self.entity_description.available_fn(
            self.coordinator
        )

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        return self.entity_description.is_on_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        return self.entity_description.attributes_fn(self.coordinator)
