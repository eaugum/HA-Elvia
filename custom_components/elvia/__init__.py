"""The Elvia integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ElviaApiClient
from .const import CONF_METERING_POINT_ID, CONF_POWER_SENSOR, CONF_TOKEN, PLATFORMS
from .coordinator import ElviaDataUpdateCoordinator

type ElviaConfigEntry = ConfigEntry[ElviaDataUpdateCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ElviaConfigEntry) -> bool:
    """Set up Elvia from a config entry."""

    api = ElviaApiClient(
        api_key=entry.data[CONF_API_KEY],
        metering_point_id=entry.data[CONF_METERING_POINT_ID],
        token=entry.data[CONF_TOKEN],
        session=async_get_clientsession(hass),
    )

    coordinator = ElviaDataUpdateCoordinator(hass=hass, entry=entry, api=api)

    # Raises ConfigEntryNotReady if the tariff cannot be fetched, so Home
    # Assistant retries setup instead of failing for good, and
    # ConfigEntryAuthFailed if the API key is rejected.
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    if unsubscribe := coordinator.async_track_power():
        entry.async_on_unload(unsubscribe)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def _async_options_updated(hass: HomeAssistant, entry: ElviaConfigEntry) -> None:
    """Reload when the power sensor option changes (adds or removes entities)."""

    if entry.options.get(CONF_POWER_SENSOR) != entry.runtime_data.power_sensor:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ElviaConfigEntry) -> bool:
    """Unload a config entry."""

    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
