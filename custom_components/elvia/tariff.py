"""Pure helpers for turning Elvia API responses into sensor values.

Kept free of Home Assistant imports so they can be unit tested on their own.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .models import GridTariffCollection, Hour, PriceLevel, TariffPrice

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


# Max hours are reported with three decimals.
_MAX_HOUR_TOLERANCE = 0.0005


def _month_of(aggregate: dict[str, Any] | None) -> tuple[int, int] | None:
    """Return (year, month) of the latest hour in an aggregate."""
    starts = [
        _parse(hour["startTime"])
        for hour in (aggregate or {}).get("maxHours") or []
        if hour.get("startTime")
    ]
    if not starts:
        return None
    latest = max(starts)
    return (latest.year, latest.month)


def _response_month(point: dict[str, Any]) -> tuple[int, int] | None:
    """Work out which month a maxhours response is for, from its hours."""

    aggregates = {
        aggregate.get("noOfMonthsBack"): aggregate
        for aggregate in point.get("maxHoursAggregate") or []
    }
    current = _month_of(aggregates.get(0))
    if current is not None:
        return current
    previous = _month_of(aggregates.get(1))
    if previous is None:
        return None
    year, month = previous
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _point_time(point: dict[str, Any], field: str) -> datetime | None:
    value = point.get(field)
    return _parse(value) if value else None


def maxhours_regression(old: dict[str, Any] | None, new: dict[str, Any]) -> str | None:
    """Say why the maxhours response `new` is older than `old`, or None if not.

    Within a month Elvia's max hours only move forward: the period ends
    later and the three highest days can only rise. A new month resets
    them, which is accepted.
    """

    if old is None:
        return None
    old_points = old.get("meteringpoints") or []
    new_points = new.get("meteringpoints") or []
    if not old_points or not new_points:
        return None
    old_point, new_point = old_points[0], new_points[0]

    old_from = _point_time(old_point, "maxHoursFromTime")
    new_from = _point_time(new_point, "maxHoursFromTime")
    if old_from is not None and new_from is not None:
        if new_from > old_from:
            return None
        if new_from < old_from:
            return (
                f"maxHoursFromTime went back from {old_from.isoformat()} "
                f"to {new_from.isoformat()}"
            )
    else:
        old_month = _response_month(old_point)
        new_month = _response_month(new_point)
        if old_month is not None and new_month is not None:
            if new_month > old_month:
                return None
            if new_month < old_month:
                return f"max hours went back from month {old_month} to {new_month}"

    for field in ("maxHoursToTime", "maxHoursCalculatedTime"):
        old_time = _point_time(old_point, field)
        new_time = _point_time(new_point, field)
        if old_time is not None and new_time is not None and new_time < old_time:
            return (
                f"{field} went back from {old_time.isoformat()} "
                f"to {new_time.isoformat()}"
            )

    old_month_hours = map_max_hours(old)["current_month"]
    new_month_hours = map_max_hours(new)["current_month"]
    for index in range(1, MAX_HOUR_COUNT + 1):
        old_value = old_month_hours[str(index)]["value"] or 0.0
        new_value = new_month_hours[str(index)]["value"] or 0.0
        if new_value < old_value - _MAX_HOUR_TOLERANCE:
            return f"max hour {index} fell from {old_value} to {new_value}"

    return None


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

    hour = interval_at(tariff_price.hours, now)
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


# --- Time intervals ---------------------------------------------------------


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def interval_at(hours: list[Hour], when: datetime) -> Hour | None:
    """Return the tariff interval containing `when`.

    Works for any resolution (hourly today, 15 minutes later), since it only
    compares each interval's own start and end.
    """
    return next(
        (
            hour
            for hour in hours
            if _parse(hour.startTime) <= when < _parse(hour.expiredAt)
        ),
        None,
    )


def energy_level(tariff_price: TariffPrice, hour: Hour | None) -> str | None:
    """Return Elvia's level (e.g. CHEAP or EXPENSIVE) for an interval."""
    if hour is None:
        return None
    return next(
        (
            price.level
            for price in tariff_price.priceInfo.energyPrices
            if price.id == hour.energyPrice.id
        ),
        None,
    )


def next_price_change(
    tariff_price: TariffPrice, now: datetime
) -> dict[str, Any] | None:
    """Return when the energy price next changes, and to what.

    `tariff_price` should cover today and tomorrow so changes at midnight are
    found. Returns None when the price stays the same to the end of the data.
    """

    hours = sorted(tariff_price.hours, key=lambda hour: _parse(hour.startTime))
    current = interval_at(hours, now)
    if current is None:
        return None

    for hour in hours:
        if _parse(hour.startTime) <= now:
            continue
        if hour.energyPrice.total != current.energyPrice.total:
            return {
                "time": _parse(hour.startTime),
                "energy_price": hour.energyPrice.total,
                "level": energy_level(tariff_price, hour),
            }
    return None


# --- Meter values -----------------------------------------------------------


def meter_series(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the consumption time series from a metervalues response."""

    meteringpoints = data.get("meteringpoints") or []
    if not meteringpoints:
        return []
    metervalue = meteringpoints[0].get("metervalue") or {}
    return [
        value
        for value in metervalue.get("timeSeries") or []
        if not value.get("production") and value.get("value") is not None
    ]


def series_until(series: list[dict[str, Any]]) -> datetime | None:
    """Return the latest end time in a meter value series."""
    return max((_parse(value["endTime"]) for value in series), default=None)


def metervalues_regression(
    old: list[dict[str, Any]] | None, new: list[dict[str, Any]]
) -> str | None:
    """Say why `new` is older than `old`, or None if it is not.

    Both are series for the same month (see meter_series). Meter values only
    grow within a month, so a series that ends earlier or lacks intervals the
    previous one had is a stale response.
    """

    if not old:
        return None
    old_until = series_until(old)
    new_until = series_until(new)
    if new_until is None or (old_until is not None and new_until < old_until):
        return (
            f"metered until went back from {old_until.isoformat()} "
            f"to {new_until.isoformat() if new_until else None}"
        )
    new_starts = {_parse(value["startTime"]) for value in new}
    missing = [
        value["startTime"]
        for value in old
        if _parse(value["startTime"]) not in new_starts
    ]
    if missing:
        return f"{len(missing)} metered intervals disappeared, first {missing[0]}"
    return None


def hourly_totals(series: list[dict[str, Any]], tz: tzinfo) -> dict[datetime, float]:
    """Sum consumption per clock hour, so 15-minute values count like hours."""

    totals: dict[datetime, float] = {}
    for value in series:
        start = _parse(value["startTime"]).astimezone(tz)
        hour = start.replace(minute=0, second=0, microsecond=0)
        totals[hour] = totals.get(hour, 0.0) + value["value"]
    return totals


# --- Capacity step (effekttrinn) --------------------------------------------


def daily_max_hours(
    maxhours: dict[str, dict[str, Any]],
    series: list[dict[str, Any]],
    now: datetime,
) -> dict[date, float]:
    """Highest hour per day this month, from max hours and meter values.

    Elvia's max hours lag behind the meter values, so both are combined and
    the highest value per day wins.
    """

    tz = now.tzinfo
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days: dict[date, float] = {}

    for index in ("1", "2", "3"):
        hour = maxhours["current_month"][index]
        if hour["value"] is None or hour["startTime"] is None:
            continue
        day = _parse(hour["startTime"]).astimezone(tz).date()
        days[day] = max(days.get(day, 0.0), hour["value"])

    for hour, total in hourly_totals(series, tz).items():
        if hour >= month_start:
            days[hour.date()] = max(days.get(hour.date(), 0.0), total)

    return days


def _level_for(levels: list[PriceLevel], average: float) -> PriceLevel | None:
    for level in levels:
        low = float(level.valueMin or 0)
        high = level.valueMax
        if average >= low and (high is None or average < float(high)):
            return level
    return None


def capacity_status(
    days: dict[date, float],
    levels: list[PriceLevel],
    now: datetime,
    count: int = MAX_HOUR_COUNT,
) -> dict[str, Any] | None:
    """Work out the capacity step and how much the current hour may use.

    The step is set by the average of the `count` highest days (one hour per
    day). `headroom` is the most kWh the current hour can use without moving
    the average into the next step; None on the top step.
    """

    if not levels:
        return None

    today = now.date()
    others = sorted(
        (value for day, value in days.items() if day != today), reverse=True
    )
    today_value = days.get(today, 0.0)

    top = sorted([*others, today_value] if today in days else others, reverse=True)[
        :count
    ]
    average = sum(top) / len(top) if top else 0.0

    level = _level_for(levels, average)
    if level is None:
        return None

    status: dict[str, Any] = {
        "average": round(average, 3),
        "level_info": level.levelInfo,
        "monthly_price": level.monthlyTotal,
        "next_step_threshold": None,
        "next_step_monthly_price": None,
        "headroom": None,
    }

    if level.valueMax is None:
        return status

    threshold = float(level.valueMax)
    next_level = next((other for other in levels if other.id == level.nextIdUp), None)
    status["next_step_threshold"] = threshold
    if next_level is not None:
        status["next_step_monthly_price"] = next_level.monthlyTotal

    # The current hour can only count through today's entry. If today makes
    # the top list, it competes with the best `count - 1` other days; if not
    # yet, it may push out the lowest of the top `count`.
    rest = others[: count - 1] if len(others) >= count - 1 else others
    slots = len(rest) + 1
    headroom = threshold * slots - sum(rest)
    # Round down so the value never promises more room than there is.
    status["headroom"] = math.floor(max(headroom, 0.0) * 1000) / 1000
    return status


# --- Cost this month --------------------------------------------------------


def month_cost(
    series: list[dict[str, Any]],
    tariff_price: TariffPrice,
    monthly_fixed: float | None,
    now: datetime,
) -> dict[str, Any] | None:
    """Grid cost so far this month and a forecast for the whole month.

    Energy cost uses the price of each metered interval. The fixed part is
    the current step's monthly price, spread evenly over the month.
    """

    if monthly_fixed is None:
        return None

    tz = now.tzinfo
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    month_seconds = (next_month - month_start).total_seconds()

    hours = tariff_price.hours
    energy_kwh = 0.0
    energy_cost = 0.0
    data_until: datetime | None = None
    missing_price = 0

    for value in series:
        start = _parse(value["startTime"]).astimezone(tz)
        end = _parse(value["endTime"]).astimezone(tz)
        if start < month_start or start >= next_month:
            continue
        hour = interval_at(hours, start)
        if hour is None:
            missing_price += 1
            continue
        energy_kwh += value["value"]
        energy_cost += value["value"] * hour.energyPrice.total
        data_until = end if data_until is None else max(data_until, end)

    elapsed = (now - month_start).total_seconds() / month_seconds
    fixed_cost = monthly_fixed * elapsed

    forecast_energy = None
    if data_until is not None and data_until > month_start:
        covered = (data_until - month_start).total_seconds()
        forecast_energy = energy_cost * month_seconds / covered

    return {
        "cost": round(energy_cost + fixed_cost, 2),
        "energy_cost": round(energy_cost, 2),
        "fixed_cost": round(fixed_cost, 2),
        "energy_kwh": round(energy_kwh, 3),
        "data_until": data_until,
        "missing_price": missing_price,
        "forecast": (
            None
            if forecast_energy is None
            else round(forecast_energy + monthly_fixed, 2)
        ),
    }


# --- Live consumption from a power sensor -----------------------------------


class HourEnergyAccumulator:
    """Integrate a power reading (kW) into kWh for the current clock hour.

    `complete` is False for an hour that started before the first reading
    (e.g. after a restart), since the energy used before then is unknown.
    """

    def __init__(self) -> None:
        """Initialize."""
        self.hour: datetime | None = None
        self.energy = 0.0
        self.complete = False
        self._last_time: datetime | None = None
        self._last_power: float | None = None

    @property
    def power(self) -> float | None:
        """Return the last power reading in kW."""
        return self._last_power

    def update(self, when: datetime, power: float | None) -> None:
        """Add a reading. Pass the previous power to just advance the clock."""

        hour = when.replace(minute=0, second=0, microsecond=0)
        if self.hour != hour:
            previous = self.hour
            carried = (
                previous is not None
                and hour - previous == timedelta(hours=1)
                and self._last_power is not None
            )
            self.energy = 0.0
            if carried:
                # Power held from the last reading across the hour boundary.
                self.energy = self._last_power * (when - hour).total_seconds() / 3600
            self.complete = carried
            self.hour = hour
        elif self._last_time is not None and self._last_power is not None:
            self.energy += (
                self._last_power * (when - self._last_time).total_seconds() / 3600
            )
        self._last_time = when
        self._last_power = power

    def used(self, now: datetime) -> float:
        """Return kWh used so far this hour."""
        if self._last_time is None or self._last_power is None:
            return self.energy
        return (
            self.energy
            + self._last_power * max((now - self._last_time).total_seconds(), 0) / 3600
        )

    def projected(self, now: datetime) -> float:
        """Return kWh this hour will end at if power stays as it is now."""
        hour_end = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        remaining = (hour_end - now).total_seconds() / 3600
        return self.used(now) + (self._last_power or 0.0) * remaining
