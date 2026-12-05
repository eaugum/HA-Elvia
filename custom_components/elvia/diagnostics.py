"""Diagnostics support for Elvia."""

from __future__ import annotations

from typing import Any

import attr

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant

from . import ElviaConfigEntry
from .const import CONF_METERING_POINT_ID, CONF_TOKEN

TO_REDACT = {
    CONF_API_KEY,
    CONF_TOKEN,
    CONF_METERING_POINT_ID,
    "meteringPointId",
    "meteringPointIds",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ElviaConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""

    coordinator = entry.runtime_data
    meteringpoint = coordinator.meteringpoint

    return async_redact_data(
        {
            "config_entry": dict(entry.data),
            "last_update_success": coordinator.last_update_success,
            "maxhours_available": coordinator.maxhours_available,
            "current": {
                "energy_price": coordinator.energy_price,
                "fixed_price_hourly": coordinator.fixed_price_hourly,
                "fixed_price_level_info": coordinator.fixed_price_level_info,
                "fixed_price_level": coordinator.fixed_price_level,
            },
            "meteringpoint": attr.asdict(meteringpoint) if meteringpoint else None,
            "maxhours": coordinator.maxhours,
            "mapped_maxhours": coordinator.mapped_maxhours,
        },
        TO_REDACT,
    )
