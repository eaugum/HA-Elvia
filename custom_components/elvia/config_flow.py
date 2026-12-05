"""Config flow for Elvia integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiClientAuthException, ApiClientException, ElviaApiClient
from .const import CONF_METERING_POINT_ID, CONF_TOKEN, DOMAIN, LOGGER

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): str,
        vol.Required(CONF_METERING_POINT_ID): str,
        vol.Required(CONF_TOKEN): str,
    }
)


class ElviaFlowHandler(ConfigFlow, domain=DOMAIN):
    """Config flow for Elvia."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow initialized by the user."""

        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_METERING_POINT_ID])
            self._abort_if_unique_id_configured()

            api = ElviaApiClient(
                api_key=user_input[CONF_API_KEY],
                metering_point_id=user_input[CONF_METERING_POINT_ID],
                token=user_input[CONF_TOKEN],
                session=async_get_clientsession(self.hass),
            )

            try:
                # The API key is used for tariffs, the token for max hours.
                await api.meteringpoint()
                await api.maxhours()
            except ApiClientAuthException:
                errors["base"] = "invalid_auth"
            except ApiClientException:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected error validating Elvia credentials")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(title="Elvia", data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=SCHEMA,
            errors=errors,
        )
