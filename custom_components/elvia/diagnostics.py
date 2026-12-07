"""Diagnostics support for Elvia."""

from __future__ import annotations

from typing import Any

import attr

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import ElviaConfigEntry
from .const import CONF_METERING_POINT_ID, CONF_TOKEN
from .tariff import meter_series, series_until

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
    metervalues_until = (
        series_until(meter_series(coordinator.metervalues))
        if coordinator.metervalues
        else None
    )

    return async_redact_data(
        {
            "config_entry": dict(entry.data),
            "options": dict(entry.options),
            "last_update_success": coordinator.last_update_success,
            "available": {
                "maxhours": coordinator.maxhours_available,
                "metervalues": coordinator.metervalues_available,
                "tariff_window": coordinator.tariff_window_available,
            },
            # Responses kept out for going back in time (see coordinator).
            "rejected": coordinator.rejected,
            "current": {
                "energy_price": coordinator.energy_price,
                "energy_level": coordinator.energy_level,
                "fixed_price_hourly": coordinator.fixed_price_hourly,
                "fixed_price_level_info": coordinator.fixed_price_level_info,
                "fixed_price_level": coordinator.fixed_price_level,
                "next_price_change": coordinator.next_price_change,
                "capacity": coordinator.capacity,
                "capacity_live": coordinator.capacity_live(dt_util.now()),
                "month_cost": coordinator.month_cost,
            },
            "meteringpoint": attr.asdict(meteringpoint) if meteringpoint else None,
            "maxhours": coordinator.maxhours,
            "mapped_maxhours": coordinator.mapped_maxhours,
            "metervalues_count": len(
                ((coordinator.metervalues or {}).get("meteringpoints") or [{}])[0]
                .get("metervalue", {})
                .get("timeSeries", [])
            ),
            "metervalues_until": (
                dt_util.as_local(metervalues_until).isoformat()
                if metervalues_until
                else None
            ),
        },
        TO_REDACT,
    )
