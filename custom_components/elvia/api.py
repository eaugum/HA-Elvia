"""Elvia library."""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import urlencode

import aiohttp

from .const import (
    API_HEADERS,
    LOGGER,
    MAX_HOURS_PATH,
    METER_VALUES_PATH,
    METERINGPOINT_PATH,
    PING_PATH,
    SECURE_PATH,
    TARIFFQUERY_PATH,
    TARIFFTYPES_PATH,
)
from .models import GridTariff, GridTariffCollection, TariffType

REQUEST_TIMEOUT = 20


class ApiClientException(Exception):
    """Api Client Exception."""


class ApiClientAuthException(ApiClientException):
    """The API key or token was rejected."""


class ElviaApiClient:
    """Client for the Elvia grid tariff and meter value APIs."""

    def __init__(
        self,
        api_key: str,
        metering_point_id: str,
        token: str,
        session: aiohttp.ClientSession,
    ) -> None:
        """Initialize connection with Elvia."""

        self._session = session
        self._api_key = api_key
        self._metering_point_id = metering_point_id
        self._token = token

    @property
    def metering_point_id(self) -> str:
        """Return the metering point id."""
        return self._metering_point_id

    async def get(self, url: str, headers: dict[str, str] | None = None) -> Any:
        """Get request."""
        return await self.api_wrapper(
            method="GET",
            url=url,
            headers=self.headers_with_api_key() if headers is None else headers,
        )

    async def post(self, url: str, data: dict[str, Any]) -> Any:
        """Post request."""
        return await self.api_wrapper(
            method="POST",
            url=url,
            headers=self.headers_with_api_key(),
            data=json.dumps(data),
        )

    async def api_wrapper(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        data: str | None = None,
    ) -> Any:
        """Do a request and return the decoded JSON body.

        Raises ApiClientAuthException on 401/403 and ApiClientException on any
        other failure, so callers never see a half-valid response.
        """

        # Headers carry the API key and token, so they are never logged.
        LOGGER.debug("%s-request to url=%s", method, url)

        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                response = await self._session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    data=data,
                )

                status = response.status
                if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                    raise ApiClientAuthException(
                        f"Elvia rejected the credentials for {url} (HTTP {status})"
                    )
                if status != HTTPStatus.OK:
                    body = await response.text()
                    raise ApiClientException(
                        f"Unexpected HTTP {status} from {url}: {body[:200]}"
                    )

                return await response.json()

        except ApiClientException:
            raise
        except TimeoutError as exception:
            raise ApiClientException(
                f"Timeout error fetching information from {url}"
            ) from exception
        except (aiohttp.ClientError, socket.gaierror, ValueError) as exception:
            raise ApiClientException(
                f"Error fetching information from {url} - {exception}"
            ) from exception

    async def ping(self) -> bool:
        """Ping endpoint."""
        await self.get(PING_PATH)
        return True

    async def secure(self) -> Any:
        """Secure endpoint."""
        return await self.get(SECURE_PATH)

    async def tarifftypes(self) -> list[TariffType]:
        """Get all available private tariff types."""
        response = await self.get(TARIFFTYPES_PATH)
        return [TariffType.from_dict(tariff) for tariff in response["tariffTypes"]]

    async def tariffquery(
        self, tariff_key: str, start: datetime, end: datetime
    ) -> GridTariff:
        """Get prices for a tariff between two times (any span, e.g. a month)."""
        query = urlencode(
            {
                "TariffKey": tariff_key,
                "StartTime": start.isoformat(timespec="seconds"),
                "EndTime": end.isoformat(timespec="seconds"),
            }
        )
        response = await self.get(f"{TARIFFQUERY_PATH}?{query}")
        try:
            return GridTariff.from_dict(response["gridTariff"])
        except (KeyError, TypeError) as exception:
            raise ApiClientException(
                f"Unexpected tariffquery response: {exception!r}"
            ) from exception

    async def meteringpoint(self) -> GridTariffCollection:
        """Return tariff and price level for the configured metering point."""
        response = await self.post(
            METERINGPOINT_PATH,
            {"range": "today", "meteringPointIds": [str(self._metering_point_id)]},
        )
        try:
            return GridTariffCollection.from_dict(response["gridTariffCollections"][0])
        except (KeyError, IndexError, TypeError) as exception:
            raise ApiClientException(
                f"Unexpected meteringpoint response: {exception!r}"
            ) from exception

    async def maxhours(self) -> dict[str, Any]:
        """Return the max hours for the configured metering point."""
        return await self.get(
            f"{MAX_HOURS_PATH}?meteringPointIds={self._metering_point_id}",
            headers=self.headers_with_token(),
        )

    async def metervalues(self, start: datetime, end: datetime) -> dict[str, Any]:
        """Return consumption for the configured metering point."""
        query = urlencode(
            {
                "meteringPointIds": self._metering_point_id,
                "startTime": start.isoformat(timespec="seconds"),
                "endTime": end.isoformat(timespec="seconds"),
            }
        )
        return await self.get(
            f"{METER_VALUES_PATH}?{query}", headers=self.headers_with_token()
        )

    def headers_with_api_key(self) -> dict[str, str]:
        """Get headers with api_key added."""
        return {**API_HEADERS, "X-API-Key": self._api_key}

    def headers_with_token(self) -> dict[str, str]:
        """Get headers with the meter value token added."""
        return {**API_HEADERS, "Authorization": f"Bearer {self._token}"}
