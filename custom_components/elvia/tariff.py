"""Pure helpers for turning Elvia API responses into sensor values.

Kept free of Home Assistant imports so they can be unit tested on their own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import GridTariffCollection

MONTHS = ("current_month", "previous_month")
MAX_HOUR_COUNT = 3


def empty_max_hour() -> dict[str, Any]:
    """Return the placeholder for a max hour the API has not reported."""
    return {"value": None, "startTime": None, "endTime": None, "uom": None}


def empty_month() -> dict[str, Any]:
    """Return the placeholder for a month the API has not reported."""
    month: dict[str, Any] = {
        str(index): empty_max_hour() for index in range(1, MAX_HOUR_COUNT + 1)
    }
    month["average"] = None
    month["uom"] = None
    return month


def map_max_hours(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map a maxhours response to {month: {"1".."3", "average", "uom"}}.

    "1" is always the highest hour, "3" the lowest of the three. Months or
    hours missing from the response (start of the month, new contract) are
    filled with placeholders instead of raising.
    """

    mapped = {month: empty_month() for month in MONTHS}

    meteringpoints = data.get("meteringpoints") or []
    if not meteringpoints:
        return mapped

    for aggregate in meteringpoints[0].get("maxHoursAggregate") or []:
        months_back = aggregate.get("noOfMonthsBack")
        if months_back == 0:
            month = "current_month"
        elif months_back == 1:
            month = "previous_month"
        else:
            continue

        hours = sorted(
            aggregate.get("maxHours") or [],
            key=lambda hour: hour.get("value") or 0,
            reverse=True,
        )
        for index, hour in enumerate(hours[:MAX_HOUR_COUNT], start=1):
            mapped[month][str(index)] = {
                "value": hour.get("value"),
                "startTime": hour.get("startTime"),
                "endTime": hour.get("endTime"),
                "uom": hour.get("uom"),
            }
        mapped[month]["average"] = aggregate.get("averageValue")
        mapped[month]["uom"] = aggregate.get("uom")

    return mapped


def daily_tariff(collection: GridTariffCollection) -> list[dict[str, Any]]:
    """Return the energy price for every hour in the response."""
    return [
        {
            "startTime": hour.startTime,
            "endTime": hour.expiredAt,
            "total": hour.energyPrice.total,
        }
        for hour in collection.gridTariff.tariffPrice.hours
    ]


def current_prices(collection: GridTariffCollection, now: datetime) -> dict[str, Any]:
    """Find the prices that apply at `now` (a timezone-aware datetime).

    Returns energy_price, fixed_price_hourly, fixed_price_level_info and
    fixed_price_level; each is None when the response has no matching hour
    or price level.
    """

    prices: dict[str, Any] = {
        "energy_price": None,
        "fixed_price_hourly": None,
        "fixed_price_level_info": None,
        "fixed_price_level": None,
    }

    tariff_price = collection.gridTariff.tariffPrice

    hour = next(
        (
            hour
            for hour in tariff_price.hours
            if datetime.fromisoformat(hour.startTime)
            <= now
            < datetime.fromisoformat(hour.expiredAt)
        ),
        None,
    )
    if hour is None:
        return prices

    prices["energy_price"] = hour.energyPrice.total

    if not collection.meteringPointsAndPriceLevels:
        return prices
    level_id = collection.meteringPointsAndPriceLevels[0].currentFixedPriceLevel.levelId

    for fixed_price in tariff_price.priceInfo.fixedPrices:
        if fixed_price.id != hour.fixedPrice.id:
            continue
        for level in fixed_price.priceLevels:
            if level.id != level_id:
                continue
            if level.hourPrices:
                prices["fixed_price_hourly"] = level.hourPrices[0].total
            prices["fixed_price_level_info"] = level.levelInfo
            prices["fixed_price_level"] = level.monthlyTotal
            return prices

    return prices
