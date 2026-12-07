"""Elvia data coordinator."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiClientAuthException, ApiClientException, ElviaApiClient
from .const import CONF_POWER_SENSOR, DOMAIN, LOGGER
from .models import GridTariffCollection, TariffPrice
from .tariff import (
    MONTHS,
    HourEnergyAccumulator,
    capacity_status,
    current_prices,
    daily_max_hours,
    daily_tariff,
    empty_month,
    energy_level,
    interval_at,
    map_max_hours,
    maxhours_regression,
    meter_series,
    metervalues_regression,
    month_cost,
    next_price_change,
)

# Wait this long before trying a failed request again. Four requests retried
# every 5 minutes stay well under Elvia's limit of 200 calls per hour.
RETRY_DELAY = timedelta(minutes=5)
# A response that goes back in time is rejected for at most this long. If
# Elvia keeps sending it, it is a real correction and is taken in.
MAX_REJECT_PERIOD = timedelta(hours=3)
# How far ahead to fetch prices, so the next price change is found even
# across a weekend.
PRICES_AHEAD = timedelta(days=3)


class _StaleResponse(Exception):
    """A response older than the data already held."""


class _Fetch:
    """Schedule for one API request: once per hour, retry after a delay."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.next_attempt: datetime | None = None
        self.warned_hour: datetime | None = None
        # True while the last attempt succeeded.
        self.ok = False
        # Responses rejected for going back in time.
        self.rejected_count = 0
        self.last_rejected: dict[str, Any] | None = None
        self.first_rejected: datetime | None = None

    def due(self, now: datetime) -> bool:
        return self.next_attempt is None or now >= self.next_attempt

    def succeeded(self, hour: datetime) -> None:
        self.next_attempt = hour + timedelta(hours=1)
        self.ok = True
        self.first_rejected = None

    def check(self, reason: str | None, now: datetime) -> None:
        """Raise _StaleResponse for a response that goes back in time.

        After MAX_REJECT_PERIOD of the same story the response is accepted.
        """
        if reason is None:
            return
        if (
            self.first_rejected is not None
            and now - self.first_rejected >= MAX_REJECT_PERIOD
        ):
            LOGGER.warning(
                "Accepting Elvia %s after rejecting it since %s: %s",
                self.name,
                self.first_rejected.isoformat(),
                reason,
            )
            return
        raise _StaleResponse(reason)

    def rejected(self, now: datetime, hour: datetime, reason: _StaleResponse) -> None:
        """Keep the previous data, which stays available, and retry soon."""
        self.next_attempt = now + RETRY_DELAY
        if self.first_rejected is None:
            self.first_rejected = now
        self.rejected_count += 1
        self.last_rejected = {"time": now.isoformat(), "reason": str(reason)}
        if self.warned_hour != hour:
            LOGGER.warning("Ignoring stale Elvia %s: %s", self.name, reason)
            self.warned_hour = hour
        else:
            LOGGER.debug("Ignoring stale Elvia %s: %s", self.name, reason)

    def failed(self, now: datetime, hour: datetime, error: Exception) -> None:
        self.next_attempt = now + RETRY_DELAY
        self.ok = False
        if self.warned_hour != hour:
            LOGGER.warning("Error fetching Elvia %s: %s", self.name, error)
            self.warned_hour = hour
        else:
            LOGGER.debug("Error fetching Elvia %s: %s", self.name, error)


class ElviaDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetch Elvia data hourly and recompute derived values every minute."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: ElviaApiClient,
    ) -> None:
        """Initialize."""

        self.api = api

        # Raw data, refreshed about once per hour.
        self.meteringpoint: GridTariffCollection | None = None
        self.maxhours: dict[str, Any] | None = None
        self.metervalues: dict[str, Any] | None = None
        # Start of the month self.metervalues was fetched for.
        self._metervalues_month: datetime | None = None
        self.tariff_window: TariffPrice | None = None

        # Values derived every minute, so prices follow the tariff's own
        # intervals (hourly today, 15 minutes if Elvia changes resolution).
        self.energy_price: float | None = None
        self.fixed_price_hourly: float | None = None
        self.fixed_price_level_info: str | None = None
        self.fixed_price_level: float | None = None
        self.tariff_prices: list[dict[str, Any]] = []
        self.energy_level: str | None = None
        self.next_price_change: dict[str, Any] | None = None
        self.capacity: dict[str, Any] | None = None
        self.month_cost: dict[str, Any] | None = None

        self.mapped_maxhours: dict[str, dict[str, Any]] = {
            month: empty_month() for month in MONTHS
        }
        self.power_sensor: str | None = entry.options.get(CONF_POWER_SENSOR)
        self.hour_energy = HourEnergyAccumulator()

        self._fetch_prices = _Fetch("tariff")
        self._fetch_maxhours = _Fetch("max hours")
        self._fetch_metervalues = _Fetch("meter values")
        self._fetch_tariff_window = _Fetch("tariff for the month")
        self._token_reauth_started = False

        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
        )

    @property
    def maxhours_available(self) -> bool:
        """Return True while max hours are being fetched successfully."""
        return self._fetch_maxhours.ok

    @property
    def metervalues_available(self) -> bool:
        """Return True while meter values are being fetched successfully."""
        return self._fetch_metervalues.ok

    @property
    def rejected(self) -> dict[str, dict[str, Any]]:
        """Return how often responses were rejected for going back in time."""
        return {
            key: {
                "count": fetch.rejected_count,
                "time": (fetch.last_rejected or {}).get("time"),
                "reason": (fetch.last_rejected or {}).get("reason"),
            }
            for key, fetch in (
                ("maxhours", self._fetch_maxhours),
                ("metervalues", self._fetch_metervalues),
            )
        }

    @property
    def tariff_window_available(self) -> bool:
        """Return True while the month's tariff is being fetched successfully."""
        return self._fetch_tariff_window.ok

    # --- Fetching ------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch what is due, then recompute everything for the current time."""

        now = dt_util.now()
        hour = now.replace(minute=0, second=0, microsecond=0)

        if self._fetch_prices.due(now):
            await self._update_prices(hour)

        await self._optional_fetch(
            self._fetch_maxhours, lambda: self._update_maxhours(now), now, hour
        )
        await self._optional_fetch(
            self._fetch_metervalues, lambda: self._update_metervalues(now), now, hour
        )
        await self._optional_fetch(
            self._fetch_tariff_window,
            lambda: self._update_tariff_window(now),
            now,
            hour,
        )

        self._recompute(now)
        return {"meteringpoint": self.meteringpoint, "maxhours": self.maxhours}

    async def _update_prices(self, hour: datetime) -> None:
        """Fetch the tariff for the metering point. Required: raises on failure."""

        try:
            self.meteringpoint = await self.api.meteringpoint()
        except ApiClientAuthException as error:
            # Starts Home Assistant's re-authentication flow.
            raise ConfigEntryAuthFailed(
                f"{error}. Enter a new API key for Elvia."
            ) from error
        except ApiClientException as error:
            self._fetch_prices.next_attempt = None  # retry next minute
            raise UpdateFailed(f"Error fetching tariff: {error}") from error
        self._fetch_prices.succeeded(hour)

    async def _optional_fetch(
        self,
        fetch: _Fetch,
        update: Callable[[], Awaitable[None]],
        now: datetime,
        hour: datetime,
    ) -> None:
        """Run an optional fetch when due; a failure only affects its own sensors."""

        if not fetch.due(now):
            return
        try:
            await update()
        except _StaleResponse as error:
            fetch.rejected(now, hour, error)
        except ApiClientAuthException as error:
            fetch.failed(now, hour, error)
            self._start_token_reauth()
        except (ApiClientException, AttributeError, KeyError, TypeError) as error:
            fetch.failed(now, hour, error)
        else:
            fetch.succeeded(hour)

    def _start_token_reauth(self) -> None:
        """Ask for a new meter value token, without stopping the price sensors."""
        if not self._token_reauth_started:
            self._token_reauth_started = True
            self.config_entry.async_start_reauth(self.hass)

    async def _update_maxhours(self, now: datetime) -> None:
        maxhours = await self.api.maxhours()
        self._fetch_maxhours.check(maxhours_regression(self.maxhours, maxhours), now)
        self.mapped_maxhours = map_max_hours(maxhours)
        self.maxhours = maxhours

    async def _update_metervalues(self, now: datetime) -> None:
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        metervalues = await self.api.metervalues(month_start, now)
        # Only compare within a month; a new month starts from nothing.
        if self.metervalues is not None and self._metervalues_month == month_start:
            self._fetch_metervalues.check(
                metervalues_regression(
                    meter_series(self.metervalues), meter_series(metervalues)
                ),
                now,
            )
        self.metervalues = metervalues
        self._metervalues_month = month_start

    async def _update_tariff_window(self, now: datetime) -> None:
        if self.meteringpoint is None:
            raise ApiClientException("tariff key not known yet")
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        tariff = await self.api.tariffquery(
            self.meteringpoint.gridTariff.tariffType.tariffKey,
            month_start,
            day_start + PRICES_AHEAD,
        )
        self.tariff_window = tariff.tariffPrice

    # --- Derived values ------------------------------------------------------

    def _recompute(self, now: datetime) -> None:
        """Derive all sensor values from the cached data for `now`."""

        if self.meteringpoint is not None:
            prices = current_prices(self.meteringpoint, now)
            self.energy_price = prices["energy_price"]
            self.fixed_price_hourly = prices["fixed_price_hourly"]
            self.fixed_price_level_info = prices["fixed_price_level_info"]
            self.fixed_price_level = prices["fixed_price_level"]
            self.tariff_prices = daily_tariff(self.meteringpoint)

        # Prefer the longer window, fall back to today's tariff.
        tariff = self.tariff_window
        if tariff is None or interval_at(tariff.hours, now) is None:
            tariff = (
                self.meteringpoint.gridTariff.tariffPrice
                if self.meteringpoint is not None
                else None
            )
        if tariff is not None:
            self.energy_level = energy_level(tariff, interval_at(tariff.hours, now))
            self.next_price_change = next_price_change(tariff, now)

        series = meter_series(self.metervalues) if self.metervalues else []

        levels = self._price_levels(tariff, now)
        if levels and (self.maxhours_available or self.metervalues_available):
            days = daily_max_hours(self.mapped_maxhours, series, now)
            self.capacity = capacity_status(days, levels, now)
        else:
            self.capacity = None

        if self.tariff_window is not None and self.metervalues is not None:
            monthly_fixed = (
                self.capacity["monthly_price"]
                if self.capacity is not None
                else self.fixed_price_level
            )
            self.month_cost = month_cost(series, self.tariff_window, monthly_fixed, now)
        else:
            self.month_cost = None

        if self.power_sensor is not None:
            self.hour_energy.update(now, self.hour_energy.power)

    @staticmethod
    def _price_levels(tariff: TariffPrice | None, now: datetime) -> list:
        if tariff is None:
            return []
        hour = interval_at(tariff.hours, now)
        if hour is None:
            return []
        fixed = next(
            (
                fixed
                for fixed in tariff.priceInfo.fixedPrices
                if fixed.id == hour.fixedPrice.id
            ),
            None,
        )
        return fixed.priceLevels if fixed is not None else []

    # --- Live power ----------------------------------------------------------

    @callback
    def async_track_power(self) -> Callable[[], None] | None:
        """Follow the configured power sensor. Returns the unsubscribe callback."""

        if self.power_sensor is None:
            return None

        @callback
        def _power_changed(event: Event[EventStateChangedData]) -> None:
            self.hour_energy.update(dt_util.now(), _power_kw(event.data["new_state"]))
            self.async_update_listeners()

        state = self.hass.states.get(self.power_sensor)
        self.hour_energy.update(dt_util.now(), _power_kw(state))
        return async_track_state_change_event(
            self.hass, self.power_sensor, _power_changed
        )

    def capacity_live(self, now: datetime) -> dict[str, Any] | None:
        """Combine the hour's headroom with live consumption from the power sensor."""

        if self.power_sensor is None or self.capacity is None:
            return None
        used = self.hour_energy.used(now)
        projected = self.hour_energy.projected(now)
        headroom = self.capacity["headroom"]
        return {
            "used": round(used, 3),
            "projected": round(projected, 3),
            "power": self.hour_energy.power,
            "complete": self.hour_energy.complete,
            "remaining": None if headroom is None else round(headroom - used, 3),
            "at_risk": headroom is not None and projected > headroom,
        }


def _power_kw(state: Any) -> float | None:
    """Read a power state as kW; None when unavailable or not a number."""

    if state is None:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    unit = state.attributes.get("unit_of_measurement")
    if unit == UnitOfPower.WATT:
        return value / 1000
    if unit == UnitOfPower.KILO_WATT:
        return value
    if unit == UnitOfPower.MEGA_WATT:
        return value * 1000
    return None
