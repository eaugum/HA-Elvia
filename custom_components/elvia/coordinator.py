"""Elvia data coordinator."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiClientAuthException, ApiClientException, ElviaApiClient
from .const import DOMAIN, LOGGER
from .models import GridTariffCollection
from .tariff import MONTHS, current_prices, daily_tariff, empty_month, map_max_hours


class ElviaDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetch Elvia data once per hour, retrying every minute until it succeeds."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: ElviaApiClient,
    ) -> None:
        """Initialize."""

        self.api = api

        self.meteringpoint: GridTariffCollection | None = None
        self.energy_price: float | None = None
        self.fixed_price_hourly: float | None = None
        self.fixed_price_level_info: str | None = None
        self.fixed_price_level: float | None = None
        self.tariff_prices: list[dict[str, Any]] = []

        self.maxhours: dict[str, Any] | None = None
        self.mapped_maxhours: dict[str, dict[str, Any]] = {
            month: empty_month() for month in MONTHS
        }
        # False while the last max hours request failed, so those sensors
        # show as unavailable instead of silently keeping old values.
        self.maxhours_available = False

        # Start of the hour each part was last fetched successfully.
        self._prices_hour: datetime | None = None
        self._maxhours_hour: datetime | None = None
        self._maxhours_warned_hour: datetime | None = None

        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch whatever has not been fetched successfully this hour."""

        now = dt_util.now()
        hour = now.replace(minute=0, second=0, microsecond=0)

        if self._prices_hour != hour:
            await self._update_prices(now)
            self._prices_hour = hour

        if self._maxhours_hour != hour:
            if await self._update_maxhours(hour):
                self._maxhours_hour = hour

        return {"meteringpoint": self.meteringpoint, "maxhours": self.maxhours}

    async def _update_prices(self, now: datetime) -> None:
        """Fetch tariff prices; raise UpdateFailed so the next minute retries."""

        try:
            meteringpoint = await self.api.meteringpoint()
            prices = current_prices(meteringpoint, now)
            tariff_prices = daily_tariff(meteringpoint)
        except ApiClientAuthException as error:
            raise UpdateFailed(
                f"{error}. Check the API key in the Elvia integration."
            ) from error
        except ApiClientException as error:
            raise UpdateFailed(f"Error fetching tariff: {error}") from error
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise UpdateFailed(f"Unexpected tariff data: {error!r}") from error

        if prices["energy_price"] is None:
            LOGGER.warning("Elvia tariff has no price for %s", now.isoformat())

        self.meteringpoint = meteringpoint
        self.tariff_prices = tariff_prices
        self.energy_price = prices["energy_price"]
        self.fixed_price_hourly = prices["fixed_price_hourly"]
        self.fixed_price_level_info = prices["fixed_price_level_info"]
        self.fixed_price_level = prices["fixed_price_level"]

    async def _update_maxhours(self, hour: datetime) -> bool:
        """Fetch max hours. A failure here leaves the price sensors working."""

        try:
            maxhours = await self.api.maxhours()
            mapped = map_max_hours(maxhours)
        except (ApiClientException, AttributeError, KeyError, TypeError) as error:
            self.maxhours_available = False
            hint = (
                " Check the meter value token in the Elvia integration."
                if isinstance(error, ApiClientAuthException)
                else ""
            )
            # Retried every minute; warn once per hour to keep the log readable.
            if self._maxhours_warned_hour != hour:
                LOGGER.warning("Error fetching Elvia max hours: %s.%s", error, hint)
                self._maxhours_warned_hour = hour
            else:
                LOGGER.debug("Error fetching Elvia max hours: %s", error)
            return False

        self.maxhours = maxhours
        self.mapped_maxhours = mapped
        self.maxhours_available = True
        return True
