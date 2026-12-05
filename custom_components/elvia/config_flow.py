"""Config flow for Elvia integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiClientAuthException, ApiClientException, ElviaApiClient
from .const import (
    CONF_METERING_POINT_ID,
    CONF_POWER_SENSOR,
    CONF_TOKEN,
    DOMAIN,
    LOGGER,
)

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): str,
        vol.Required(CONF_METERING_POINT_ID): str,
        vol.Required(CONF_TOKEN): str,
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): str,
        vol.Required(CONF_TOKEN): str,
    }
)


async def _validate(hass, data: Mapping[str, Any]) -> str | None:
    """Check the API key and token. Returns an error key, or None if valid."""

    api = ElviaApiClient(
        api_key=data[CONF_API_KEY],
        metering_point_id=data[CONF_METERING_POINT_ID],
        token=data[CONF_TOKEN],
        session=async_get_clientsession(hass),
    )
    try:
        # The API key is used for tariffs, the token for max hours.
        await api.meteringpoint()
        await api.maxhours()
    except ApiClientAuthException:
        return "invalid_auth"
    except ApiClientException:
        return "cannot_connect"
    except Exception:  # noqa: BLE001
        LOGGER.exception("Unexpected error validating Elvia credentials")
        return "unknown"
    return None


class ElviaFlowHandler(ConfigFlow, domain=DOMAIN):
    """Config flow for Elvia."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ElviaOptionsFlow:
        """Return the options flow."""
        return ElviaOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow initialized by the user."""

        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_METERING_POINT_ID])
            self._abort_if_unique_id_configured()

            if (error := await _validate(self.hass, user_input)) is None:
                return self.async_create_entry(title="Elvia", data=user_input)
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication when the API key or token is rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API key and token."""

        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            data = {**entry.data, **user_input}
            if (error := await _validate(self.hass, data)) is None:
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                REAUTH_SCHEMA, user_input or {}
            ),
            errors=errors,
        )


class ElviaOptionsFlow(OptionsFlow):
    """Options for Elvia."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a power sensor for live capacity tracking."""

        if user_input is not None:
            return self.async_create_entry(data=user_input)

        schema = vol.Schema(
            {
                vol.Optional(CONF_POWER_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor", device_class=SensorDeviceClass.POWER
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options
            ),
        )
