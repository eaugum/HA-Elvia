"""Tests for the HTTP client: URLs, parameters and error handling."""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.elvia.api import (
    ApiClientAuthException,
    ApiClientException,
    ElviaApiClient,
)
from custom_components.elvia.const import (
    MAX_HOURS_PATH,
    METER_VALUES_PATH,
    METERINGPOINT_PATH,
    TARIFFQUERY_PATH,
)

from .test_init import METERINGPOINT, grid_tariff

START = datetime.fromisoformat("2026-12-01T00:00:00+01:00")
END = datetime.fromisoformat("2026-12-05T20:00:00+01:00")


def client(hass: HomeAssistant) -> ElviaApiClient:
    return ElviaApiClient("key", "123", "token", async_get_clientsession(hass))


async def test_meteringpoint_posts_to_the_tariff_api(hass, aioclient_mock) -> None:
    aioclient_mock.post(
        METERINGPOINT_PATH, json={"gridTariffCollections": [METERINGPOINT]}
    )

    result = await client(hass).meteringpoint()

    assert result.gridTariff.tariffType.tariffKey == "standard"
    _, _, body, headers = aioclient_mock.mock_calls[0]
    assert headers["X-API-Key"] == "key"
    assert '"meteringPointIds": ["123"]' in body


async def test_metervalues_uses_v1_and_the_token(hass, aioclient_mock) -> None:
    aioclient_mock.get(METER_VALUES_PATH, json={"meteringpoints": []})

    await client(hass).metervalues(START, END)

    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert "/api/v1/metervalues" in str(url)
    assert url.query["meteringPointIds"] == "123"
    assert url.query["startTime"] == "2026-12-01T00:00:00+01:00"
    assert headers["Authorization"] == "Bearer token"


async def test_tariffquery_sends_key_and_period(hass, aioclient_mock) -> None:
    aioclient_mock.get(TARIFFQUERY_PATH, json={"gridTariff": grid_tariff([])})

    await client(hass).tariffquery("standard", START, END)

    _, url, _, _ = aioclient_mock.mock_calls[0]
    assert url.query["TariffKey"] == "standard"
    assert url.query["EndTime"] == "2026-12-05T20:00:00+01:00"


@pytest.mark.parametrize("status", [HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN])
async def test_rejected_credentials(hass, aioclient_mock, status) -> None:
    aioclient_mock.get(f"{MAX_HOURS_PATH}?meteringPointIds=123", status=status)
    with pytest.raises(ApiClientAuthException):
        await client(hass).maxhours()


async def test_server_error_is_not_parsed(hass, aioclient_mock) -> None:
    aioclient_mock.get(
        f"{MAX_HOURS_PATH}?meteringPointIds=123",
        status=HTTPStatus.INTERNAL_SERVER_ERROR,
        json={"meteringpoints": []},
    )
    with pytest.raises(ApiClientException) as error:
        await client(hass).maxhours()
    assert not isinstance(error.value, ApiClientAuthException)
