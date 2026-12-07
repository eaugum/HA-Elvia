"""Integration tests: set up Elvia in Home Assistant with a fake API."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.elvia.api import ApiClientAuthException, ApiClientException
from custom_components.elvia.const import (
    CONF_METERING_POINT_ID,
    CONF_POWER_SENSOR,
    CONF_TOKEN,
    DOMAIN,
)
from custom_components.elvia.diagnostics import async_get_config_entry_diagnostics
from custom_components.elvia.models import GridTariff, GridTariffCollection

NOW = "2026-12-07T05:30:00+01:00"  # Monday, half an hour before day price
DATA = {CONF_API_KEY: "key", CONF_METERING_POINT_ID: "123", CONF_TOKEN: "token"}


def hour(start, end, total, energy_id):
    return {
        "startTime": start,
        "expiredAt": end,
        "shortName": "",
        "isPublicHoliday": False,
        "fixedPrice": {"id": "F1", "hourId": "H"},
        "powerPrice": None,
        "energyPrice": {"id": energy_id, "total": total, "totalExVat": 0},
    }


def level(level_id, low, high, monthly, info, up):
    return {
        "id": level_id,
        "valueMin": low,
        "valueMax": high,
        "nextIdDown": None,
        "nextIdUp": up,
        "valueUnitOfMeasure": "kWh/h",
        "monthlyTotal": monthly,
        "monthlyTotalExVat": 0,
        "monthlyExTaxes": 0,
        "monthlyTaxes": 0,
        "monthlyUnitOfMeasure": "kr/month",
        "hourPrices": [
            {
                "id": "HP",
                "numberOfDaysInMonth": 31,
                "total": monthly / 744,
                "totalExVat": 0,
            }
        ],
        "levelInfo": info,
        "currency": "NOK",
        "monetaryUnitOfMeasure": "kr/hour",
    }


def energy(energy_id, lvl, total):
    return {
        "id": energy_id,
        "startDate": "",
        "endDate": "",
        "season": "winter",
        "level": lvl,
        "total": total,
        "totalExVat": 0,
        "energyExTaxes": 0,
        "taxes": 0,
        "currency": "NOK",
        "monetaryUnitOfMeasure": "kr/kWh",
    }


def grid_tariff(hours):
    return {
        "tariffType": {
            "tariffKey": "standard",
            "product": "ST",
            "companyName": "Elvia AS",
            "companyOrgNo": "1",
            "title": "Standard",
            "consumptionFlag": True,
            "lastUpdated": "",
            "usePublicHolidayPrices": True,
            "useWeekendPrices": True,
            "fixedPriceConfiguration": {
                "basis": "monthlymax",
                "maxhoursPerDay": 0,
                "daysPerMonth": 0,
                "allDaysPerMonth": False,
                "maxhoursPerMonth": 3,
                "months": 1,
            },
            "powerPriceConfiguration": None,
            "resolution": 60,
            "description": "",
        },
        "tariffPrice": {
            "hours": hours,
            "priceInfo": {
                "fixedPrices": [
                    {
                        "id": "F1",
                        "startDate": "",
                        "endDate": "",
                        "priceLevels": [
                            level("L0", 0, 2.0001, 150, "0-2 kWh/h", "L1"),
                            level("L1", 2.0001, None, 250, "2+ kWh/h", None),
                        ],
                    }
                ],
                "energyPrices": [
                    energy("CHEAP", "CHEAP", 0.314),
                    energy("EXPENSIVE", "EXPENSIVE", 0.464),
                ],
            },
        },
    }


HOURS = [
    hour("2026-12-01T00:00:00+01:00", "2026-12-01T01:00:00+01:00", 0.314, "CHEAP"),
    hour("2026-12-07T05:00:00+01:00", "2026-12-07T06:00:00+01:00", 0.314, "CHEAP"),
    hour("2026-12-07T06:00:00+01:00", "2026-12-07T07:00:00+01:00", 0.464, "EXPENSIVE"),
]

METERINGPOINT = {
    "gridTariff": grid_tariff(HOURS[1:]),
    "meteringPointsAndPriceLevels": [
        {
            "currentFixedPriceLevel": {"id": "F1", "levelId": "L0"},
            "meteringPoints": [
                {"meteringPointId": "123", "levelValue": None, "lastUpdated": ""}
            ],
        }
    ],
}

MAXHOURS = {
    "meteringpoints": [
        {
            "maxHoursAggregate": [
                {
                    "averageValue": 1.0,
                    "uom": "kWh",
                    "noOfMonthsBack": 0,
                    "maxHours": [
                        {
                            "startTime": "2026-12-01T00:00:00+01:00",
                            "endTime": "2026-12-01T01:00:00+01:00",
                            "value": 1.0,
                            "uom": "kWh",
                        }
                    ],
                }
            ]
        }
    ]
}

METERVALUES = {
    "meteringpoints": [
        {
            "metervalue": {
                "resolutionMinutes": 60,
                "timeSeries": [
                    {
                        "startTime": "2026-12-01T00:00:00+01:00",
                        "endTime": "2026-12-01T01:00:00+01:00",
                        "value": 1.0,
                        "uom": "kWh",
                        "production": False,
                        "verified": True,
                    }
                ],
            }
        }
    ]
}


@pytest.fixture
def api():
    """Patch the Elvia API client used by the integration."""

    with patch(
        "custom_components.elvia.ElviaApiClient", autospec=True
    ) as client, patch(
        "custom_components.elvia.config_flow.ElviaApiClient", new=client
    ):
        instance = client.return_value
        instance.metering_point_id = "123"
        instance.meteringpoint = AsyncMock(
            side_effect=lambda: GridTariffCollection.from_dict(deepcopy(METERINGPOINT))
        )
        instance.maxhours = AsyncMock(return_value=deepcopy(MAXHOURS))
        instance.metervalues = AsyncMock(return_value=deepcopy(METERVALUES))
        instance.tariffquery = AsyncMock(
            side_effect=lambda *_: GridTariff.from_dict(grid_tariff(deepcopy(HOURS)))
        )
        yield instance


async def setup(hass: HomeAssistant, freezer, options=None, now=NOW) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to(now)
    entry = MockConfigEntry(
        domain=DOMAIN, data=DATA, options=options or {}, unique_id="123"
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def state(hass: HomeAssistant, entity_id: str):
    value = hass.states.get(entity_id)
    assert value is not None, f"{entity_id} missing"
    return value


async def test_setup_creates_all_sensors(hass: HomeAssistant, api, freezer) -> None:
    entry = await setup(hass, freezer)
    assert entry.state is ConfigEntryState.LOADED

    assert state(hass, "sensor.standard_energy_price").state == "0.314"
    assert state(hass, "binary_sensor.standard_low_grid_energy_price").state == "on"

    change = state(hass, "sensor.standard_next_energy_price_change")
    assert dt_util.parse_datetime(change.state) == datetime.fromisoformat(
        "2026-12-07T06:00:00+01:00"
    )
    assert change.attributes["energy_price"] == 0.464

    headroom = state(hass, "sensor.standard_capacity_headroom_this_hour")
    # One earlier day at 1.0 kWh: (1.0 + x) / 2 stays below 2.0001 up to x = 3.0.
    assert float(headroom.state) == 3.0
    assert headroom.attributes["next_step_extra_cost_per_month"] == 100

    cost = state(hass, "sensor.standard_grid_cost_this_month")
    assert cost.attributes["energy_cost"] == 0.31
    assert float(cost.state) > 0.31

    # Without a power sensor the live entities are not created.
    assert hass.states.get("sensor.standard_consumption_this_hour") is None
    assert hass.states.get("binary_sensor.standard_capacity_step_at_risk") is None


async def test_price_changes_on_the_hour_without_new_fetch(
    hass: HomeAssistant, api, freezer
) -> None:
    await setup(hass, freezer)
    calls = api.meteringpoint.await_count

    freezer.move_to("2026-12-07T06:01:00+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert state(hass, "sensor.standard_energy_price").state == "0.464"
    assert state(hass, "binary_sensor.standard_low_grid_energy_price").state == "off"
    # A new hour fetches again, but the price came from the cached tariff.
    assert api.meteringpoint.await_count == calls + 1


async def test_failed_meter_values_only_affect_their_sensors(
    hass: HomeAssistant, api, freezer
) -> None:
    api.metervalues.side_effect = ApiClientException("boom")
    await setup(hass, freezer)

    assert state(hass, "sensor.standard_energy_price").state == "0.314"
    assert state(hass, "sensor.standard_grid_cost_this_month").state == "unavailable"


async def test_failed_request_is_retried_after_five_minutes(
    hass: HomeAssistant, api, freezer
) -> None:
    api.maxhours.side_effect = ApiClientException("boom")
    await setup(hass, freezer)
    assert api.maxhours.await_count == 1

    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert api.maxhours.await_count == 1

    api.maxhours.side_effect = None
    freezer.tick(timedelta(minutes=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert api.maxhours.await_count == 2


async def test_rejected_api_key_starts_reauth(
    hass: HomeAssistant, api, freezer
) -> None:
    api.meteringpoint.side_effect = ApiClientAuthException("401")
    entry = await setup(hass, freezer)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_rejected_token_starts_reauth_but_keeps_prices(
    hass: HomeAssistant, api, freezer
) -> None:
    api.maxhours.side_effect = ApiClientAuthException("401")
    entry = await setup(hass, freezer)

    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor.standard_energy_price").state == "0.314"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_reauth_flow_updates_credentials(
    hass: HomeAssistant, api, freezer
) -> None:
    entry = await setup(hass, freezer)

    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "new-key", CONF_TOKEN: "new-token"}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == "new-key"
    assert entry.data[CONF_TOKEN] == "new-token"
    assert entry.data[CONF_METERING_POINT_ID] == "123"


async def test_power_sensor_tracks_the_hour(hass: HomeAssistant, api, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to(NOW)
    hass.states.async_set("sensor.power", "1000", {"unit_of_measurement": "W"})

    await setup(hass, freezer, options={CONF_POWER_SENSOR: "sensor.power"})

    freezer.tick(timedelta(minutes=12))
    hass.states.async_set("sensor.power", "3000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()

    used = state(hass, "sensor.standard_consumption_this_hour")
    # Started at 05:30 (incomplete hour): 1 kW for 12 minutes.
    assert float(used.state) == pytest.approx(0.2)
    assert used.attributes["complete_hour"] is False

    risk = state(hass, "binary_sensor.standard_capacity_step_at_risk")
    # 0.2 kWh + 3 kW for the remaining 18 minutes = 1.1 kWh < 3.0 kWh headroom.
    assert risk.state == "off"

    hass.states.async_set("sensor.power", "12000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    # 0.2 + 12 kW * 0.3 h = 3.8 kWh > 3.0 kWh.
    assert state(hass, "binary_sensor.standard_capacity_step_at_risk").state == "on"


async def test_options_flow_sets_power_sensor(
    hass: HomeAssistant, api, freezer
) -> None:
    hass.states.async_set(
        "sensor.power", "1000", {"unit_of_measurement": "W", "device_class": "power"}
    )
    entry = await setup(hass, freezer)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POWER_SENSOR: "sensor.power"}
    )
    await hass.async_block_till_done()

    assert entry.options[CONF_POWER_SENSOR] == "sensor.power"
    assert hass.states.get("sensor.standard_consumption_this_hour") is not None


# --- Responses that go back in time -------------------------------------------


def hourly_tariff(start, count):
    """Cheap hourly tariff intervals from `start`, so capacity can be computed."""
    first = datetime.fromisoformat(start)
    return [
        hour(
            (first + timedelta(hours=i)).isoformat(),
            (first + timedelta(hours=i + 1)).isoformat(),
            0.314,
            "CHEAP",
        )
        for i in range(count)
    ]


def use_tariff(api, hours) -> None:
    api.tariffquery.side_effect = lambda *_: GridTariff.from_dict(
        grid_tariff(deepcopy(hours))
    )


def maxhours_response(to_time, hours, from_time="2026-12-01T00:00:00+01:00"):
    def max_hour(value, start):
        end = datetime.fromisoformat(start) + timedelta(hours=1)
        return {"startTime": start, "endTime": end.isoformat(), "value": value}

    return {
        "meteringpoints": [
            {
                "maxHoursCalculatedTime": to_time,
                "maxHoursFromTime": from_time,
                "maxHoursToTime": to_time,
                "maxHoursAggregate": [
                    {
                        "averageValue": 0,
                        "uom": "kWh",
                        "noOfMonthsBack": 0,
                        "maxHours": [max_hour(v, s) for v, s in hours],
                    }
                ],
            }
        ]
    }


def metervalues_response(values):
    return {
        "meteringpoints": [
            {
                "metervalue": {
                    "resolutionMinutes": 60,
                    "timeSeries": [
                        {
                            "startTime": start,
                            "endTime": (
                                datetime.fromisoformat(start) + timedelta(hours=1)
                            ).isoformat(),
                            "value": value,
                            "uom": "kWh",
                            "production": False,
                            "verified": True,
                        }
                        for value, start in values
                    ],
                }
            }
        ]
    }


SAT = (1.25, "2026-12-05T17:00:00+01:00")
SUN = (1.749, "2026-12-06T17:00:00+01:00")
FRI = (0.317, "2026-12-04T20:00:00+01:00")
TUE = (0.25, "2026-12-01T23:00:00+01:00")

# Monday 7.12: what Elvia should return, and what it returned at 01:00.
GOOD_MAXHOURS = maxhours_response("2026-12-07T00:00:00+01:00", [SUN, SAT, FRI])
STALE_MAXHOURS = maxhours_response("2026-12-06T00:00:00+01:00", [SAT, FRI, TUE])
GOOD_METERVALUES = metervalues_response(
    [SAT, SUN, (0.1, "2026-12-06T23:00:00+01:00")]  # metered until 7.12 00:00
)
STALE_METERVALUES = metervalues_response(
    [SAT, (0.1, "2026-12-05T23:00:00+01:00")]  # metered until 6.12 00:00
)

HEADROOM = "sensor.standard_capacity_headroom_this_hour"
MONTH_COST = "sensor.standard_grid_cost_this_month"


async def tick_to(hass: HomeAssistant, freezer, when: str) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def setup_monday_night(hass: HomeAssistant, api, freezer) -> MockConfigEntry:
    use_tariff(api, hourly_tariff("2026-12-07T00:00:00+01:00", 8))
    api.maxhours.return_value = deepcopy(GOOD_MAXHOURS)
    api.metervalues.return_value = deepcopy(GOOD_METERVALUES)
    entry = await setup(hass, freezer, now="2026-12-07T00:55:00+01:00")
    # 2.0001 * 3 - (1.749 + 1.25)
    assert float(state(hass, HEADROOM).state) == 3.001
    return entry


async def test_stale_maxhours_and_metervalues_are_rejected_and_retried(
    hass: HomeAssistant, api, freezer
) -> None:
    entry = await setup_monday_night(hass, api, freezer)
    cost = state(hass, MONTH_COST)

    api.maxhours.return_value = deepcopy(STALE_MAXHOURS)
    api.metervalues.return_value = deepcopy(STALE_METERVALUES)
    await tick_to(hass, freezer, "2026-12-07T01:00:30+01:00")
    assert api.maxhours.await_count == 2
    assert api.metervalues.await_count == 2

    # The previous data is kept: no extra headroom, nothing unavailable.
    assert float(state(hass, HEADROOM).state) == 3.001
    for key in ("consumption_kwh", "metered_until", "energy_cost"):
        assert state(hass, MONTH_COST).attributes[key] == cost.attributes[key]
    assert state(hass, MONTH_COST).state != "unavailable"

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["rejected"]["maxhours"]["count"] == 1
    assert diagnostics["rejected"]["metervalues"]["count"] == 1
    assert diagnostics["rejected"]["maxhours"]["reason"]
    assert diagnostics["metervalues_until"] == "2026-12-07T00:00:00+01:00"
    assert diagnostics["available"]["maxhours"] is True

    # Not before five minutes have passed.
    await tick_to(hass, freezer, "2026-12-07T01:03:00+01:00")
    assert api.maxhours.await_count == 2

    # Elvia has caught up: the retry is accepted.
    api.maxhours.return_value = maxhours_response(
        "2026-12-07T01:00:00+01:00", [SUN, SAT, FRI]
    )
    api.metervalues.return_value = metervalues_response(
        [
            SAT,
            SUN,
            (0.1, "2026-12-06T23:00:00+01:00"),
            (0.2, "2026-12-07T00:00:00+01:00"),
        ]
    )
    await tick_to(hass, freezer, "2026-12-07T01:06:00+01:00")
    assert api.maxhours.await_count == 3
    assert api.metervalues.await_count == 3
    assert float(state(hass, HEADROOM).state) == 3.001
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["metervalues_until"] == "2026-12-07T01:00:00+01:00"

    # Then once per hour again.
    await tick_to(hass, freezer, "2026-12-07T01:12:00+01:00")
    assert api.maxhours.await_count == 3


async def test_new_month_is_accepted(hass: HomeAssistant, api, freezer) -> None:
    use_tariff(api, hourly_tariff("2026-12-31T23:00:00+01:00", 3))
    api.maxhours.return_value = deepcopy(GOOD_MAXHOURS)
    api.metervalues.return_value = deepcopy(GOOD_METERVALUES)
    entry = await setup(hass, freezer, now="2026-12-31T23:55:00+01:00")
    assert float(state(hass, HEADROOM).state) == 3.001

    api.maxhours.return_value = maxhours_response(
        "2027-01-01T00:00:00+01:00", [], from_time="2027-01-01T00:00:00+01:00"
    )
    api.metervalues.return_value = metervalues_response([])
    await tick_to(hass, freezer, "2027-01-01T00:00:30+01:00")

    # A new month starts from nothing: (2.0001 * 1) rounded down.
    assert float(state(hass, HEADROOM).state) == 2.0
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["rejected"]["maxhours"]["count"] == 0
    assert diagnostics["rejected"]["metervalues"]["count"] == 0
    assert diagnostics["metervalues_until"] is None


async def test_persistent_regression_is_accepted_after_three_hours(
    hass: HomeAssistant, api, freezer
) -> None:
    entry = await setup_monday_night(hass, api, freezer)

    api.maxhours.return_value = deepcopy(STALE_MAXHOURS)
    api.metervalues.return_value = deepcopy(STALE_METERVALUES)
    await tick_to(hass, freezer, "2026-12-07T01:00:30+01:00")
    await tick_to(hass, freezer, "2026-12-07T03:55:00+01:00")
    assert float(state(hass, HEADROOM).state) == 3.001
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["rejected"]["maxhours"]["count"] == 2

    # Elvia keeps saying so: after three hours its answer is taken as true.
    await tick_to(hass, freezer, "2026-12-07T04:01:00+01:00")
    # 2.0001 * 3 - (1.25 + 0.317)
    assert float(state(hass, HEADROOM).state) == 4.433
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["metervalues_until"] == "2026-12-06T00:00:00+01:00"
