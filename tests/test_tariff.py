"""Tests for the Home Assistant-free tariff helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
import types

# Load custom_components/elvia as a bare package so __init__.py (which needs
# Home Assistant) is not executed; tariff.py and models.py only need attrs.
_PACKAGE_DIR = Path(__file__).parent.parent / "custom_components" / "elvia"
_package = types.ModuleType("elvia_pure")
_package.__path__ = [str(_PACKAGE_DIR)]
sys.modules.setdefault("elvia_pure", _package)

tariff = importlib.import_module("elvia_pure.tariff")
models = importlib.import_module("elvia_pure.models")


def max_hour(value, start):
    return {
        "startTime": start,
        "endTime": start,
        "value": value,
        "uom": "kWh",
        "noOfMonthsBack": 0,
        "production": False,
        "verified": True,
    }


def maxhours_response(*aggregates):
    return {"meteringpoints": [{"maxHoursAggregate": list(aggregates)}]}


def test_max_hours_are_sorted_highest_first():
    data = maxhours_response(
        {
            "averageValue": 0.538,
            "uom": "kWh",
            "noOfMonthsBack": 0,
            "maxHours": [
                max_hour(0.317, "2026-12-04T21:00:00+01:00"),
                max_hour(1.047, "2026-12-05T15:00:00+01:00"),
                max_hour(0.25, "2026-12-01T19:00:00+01:00"),
            ],
        }
    )

    month = tariff.map_max_hours(data)["current_month"]

    assert [month[i]["value"] for i in ("1", "2", "3")] == [1.047, 0.317, 0.25]
    assert month["1"]["startTime"] == "2026-12-05T15:00:00+01:00"
    assert month["average"] == 0.538
    assert month["uom"] == "kWh"


def test_missing_month_and_hours_give_placeholders():
    # Start of a month: only one hour so far, no previous month in response.
    data = maxhours_response(
        {
            "averageValue": 0.4,
            "uom": "kWh",
            "noOfMonthsBack": 0,
            "maxHours": [max_hour(0.4, "2026-12-01T01:00:00+01:00")],
        }
    )

    mapped = tariff.map_max_hours(data)

    assert mapped["current_month"]["1"]["value"] == 0.4
    assert mapped["current_month"]["2"]["value"] is None
    assert mapped["current_month"]["3"]["value"] is None
    assert mapped["previous_month"]["average"] is None
    assert mapped["previous_month"]["1"]["value"] is None


def test_empty_response_gives_placeholders():
    mapped = tariff.map_max_hours({"meteringpoints": []})
    assert set(mapped) == {"current_month", "previous_month"}
    assert mapped["current_month"]["average"] is None


def tariff_hour(start, end, energy_total, fixed_id="F1"):
    return {
        "startTime": start,
        "expiredAt": end,
        "shortName": "",
        "isPublicHoliday": False,
        "fixedPrice": {"id": fixed_id, "hourId": "H"},
        "powerPrice": None,
        "energyPrice": {"id": "E", "total": energy_total, "totalExVat": 0},
    }


def price_level(level_id, hourly, monthly, info):
    return {
        "id": level_id,
        "valueMin": "0",
        "valueMax": "2",
        "nextIdDown": None,
        "nextIdUp": None,
        "valueUnitOfMeasure": "kWh/h",
        "monthlyTotal": monthly,
        "monthlyTotalExVat": 0,
        "monthlyExTaxes": 0,
        "monthlyTaxes": 0,
        "monthlyUnitOfMeasure": "kr/month",
        "hourPrices": [
            {"id": "HP", "numberOfDaysInMonth": 31, "total": hourly, "totalExVat": 0}
        ],
        "levelInfo": info,
        "currency": "NOK",
        "monetaryUnitOfMeasure": "kr",
    }


def collection(hours, level_id="L1"):
    return models.GridTariffCollection.from_dict(
        {
            "gridTariff": {
                "tariffType": {
                    "tariffKey": "K",
                    "product": "P",
                    "companyName": "Elvia AS",
                    "companyOrgNo": "1",
                    "title": "Nettleie",
                    "consumptionFlag": True,
                    "lastUpdated": "",
                    "usePublicHolidayPrices": True,
                    "useWeekendPrices": True,
                    "fixedPriceConfiguration": {
                        "basis": "",
                        "maxhoursPerDay": 1,
                        "daysPerMonth": 3,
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
                                    price_level("L0", 0.1, 100.0, "0-2"),
                                    price_level("L1", 0.2016, 150.0, "2-5"),
                                ],
                            }
                        ],
                        "energyPrices": [],
                    },
                },
            },
            "meteringPointsAndPriceLevels": [
                {
                    "currentFixedPriceLevel": {"id": "C", "levelId": level_id},
                    "meteringPoints": [
                        {"meteringPointId": "1", "levelValue": "", "lastUpdated": ""}
                    ],
                }
            ],
        }
    )


HOURS = [
    tariff_hour("2026-12-04T21:00:00+01:00", "2026-12-04T22:00:00+01:00", 0.464),
    tariff_hour("2026-12-04T22:00:00+01:00", "2026-12-04T23:00:00+01:00", 0.314),
]


def test_current_prices_pick_the_hour_containing_now():
    prices = tariff.current_prices(
        collection(HOURS), datetime.fromisoformat("2026-12-04T22:00:00+01:00")
    )
    assert prices == {
        "energy_price": 0.314,
        "fixed_price_hourly": 0.2016,
        "fixed_price_level_info": "2-5",
        "fixed_price_level": 150.0,
    }


def test_current_prices_compare_instants_not_strings():
    # 20:30 UTC is 21:30 in Oslo, so the 21:00 hour applies.
    prices = tariff.current_prices(
        collection(HOURS), datetime.fromisoformat("2026-12-04T20:30:00+00:00")
    )
    assert prices["energy_price"] == 0.464


def test_current_prices_without_matching_hour_are_none():
    prices = tariff.current_prices(
        collection(HOURS), datetime.fromisoformat("2026-12-05T12:00:00+01:00")
    )
    assert set(prices.values()) == {None}


def test_collection_can_be_read_more_than_once():
    data = collection(HOURS)
    first = tariff.daily_tariff(data)
    second = tariff.daily_tariff(data)
    assert first == second
    assert len(first) == 2


# --- Price level and next price change ----------------------------------------


def window(*hours):
    """A TariffPrice with energy levels for CHEAP (0.314) and EXPENSIVE (0.464)."""
    data = collection(list(hours)).gridTariff.tariffPrice
    data.priceInfo.energyPrices = [
        models.EnergyPrice.from_dict(energy_price("CHEAP_ID", "CHEAP", 0.314)),
        models.EnergyPrice.from_dict(energy_price("EXP_ID", "EXPENSIVE", 0.464)),
    ]
    for hour in data.hours:
        hour.energyPrice.id = (
            "CHEAP_ID" if hour.energyPrice.total == 0.314 else "EXP_ID"
        )
    return data


def energy_price(price_id, level, total):
    return {
        "id": price_id,
        "startDate": "",
        "endDate": "",
        "season": "winter",
        "level": level,
        "total": total,
        "totalExVat": 0,
        "energyExTaxes": 0,
        "taxes": 0,
        "currency": "NOK",
        "monetaryUnitOfMeasure": "kr/kWh",
    }


WEEKEND = [
    tariff_hour("2026-12-06T22:00:00+01:00", "2026-12-06T23:00:00+01:00", 0.314),
    tariff_hour("2026-12-06T23:00:00+01:00", "2026-12-07T00:00:00+01:00", 0.314),
    tariff_hour("2026-12-07T00:00:00+01:00", "2026-12-07T06:00:00+01:00", 0.314),
    tariff_hour("2026-12-07T06:00:00+01:00", "2026-12-07T07:00:00+01:00", 0.464),
]


def test_next_price_change_crosses_midnight():
    data = window(*WEEKEND)
    now = datetime.fromisoformat("2026-12-06T22:30:00+01:00")

    change = tariff.next_price_change(data, now)

    assert change["time"] == datetime.fromisoformat("2026-12-07T06:00:00+01:00")
    assert change["energy_price"] == 0.464
    assert change["level"] == "EXPENSIVE"
    assert tariff.energy_level(data, tariff.interval_at(data.hours, now)) == "CHEAP"


def test_next_price_change_none_when_price_stays():
    data = window(*WEEKEND[:3])
    now = datetime.fromisoformat("2026-12-06T22:30:00+01:00")
    assert tariff.next_price_change(data, now) is None


def test_quarter_hour_intervals_are_followed():
    data = window(
        tariff_hour("2026-12-07T05:45:00+01:00", "2026-12-07T06:00:00+01:00", 0.314),
        tariff_hour("2026-12-07T06:00:00+01:00", "2026-12-07T06:15:00+01:00", 0.464),
    )
    before = datetime.fromisoformat("2026-12-07T05:59:00+01:00")
    after = datetime.fromisoformat("2026-12-07T06:01:00+01:00")
    assert tariff.interval_at(data.hours, before).energyPrice.total == 0.314
    assert tariff.interval_at(data.hours, after).energyPrice.total == 0.464


# --- Capacity step ------------------------------------------------------------

OSLO = timezone(timedelta(hours=1))


def levels():
    data = collection(HOURS).gridTariff.tariffPrice.priceInfo.fixedPrices[0]
    low, high = data.priceLevels
    low.valueMin, low.valueMax, low.nextIdUp = 0, 2.0001, high.id
    high.valueMin, high.valueMax, high.nextIdUp = 2.0001, None, None
    return [low, high]


def meter(start, value):
    end = datetime.fromisoformat(start) + timedelta(hours=1)
    return {
        "startTime": start,
        "endTime": end.isoformat(),
        "value": value,
        "uom": "kWh",
        "production": False,
        "verified": True,
    }


def test_daily_max_combines_max_hours_and_newer_meter_values():
    maxhours = tariff.map_max_hours(
        maxhours_response(
            {
                "averageValue": 0.538,
                "uom": "kWh",
                "noOfMonthsBack": 0,
                "maxHours": [
                    max_hour(0.25, "2026-12-01T23:00:00+01:00"),
                    max_hour(0.317, "2026-12-04T20:00:00+01:00"),
                    max_hour(1.047, "2026-12-05T15:00:00+01:00"),
                ],
            }
        )
    )
    series = [
        meter("2026-12-05T17:00:00+01:00", 1.25),
        meter("2026-11-30T17:00:00+01:00", 9.0),  # last month: ignored
    ]
    now = datetime(2026, 12, 5, 19, 30, tzinfo=OSLO)

    days = tariff.daily_max_hours(maxhours, series, now)

    assert days == {
        date(2026, 12, 1): 0.25,
        date(2026, 12, 4): 0.317,
        date(2026, 12, 5): 1.25,
    }


def test_quarter_hour_meter_values_are_summed_per_hour():
    series = [
        meter("2026-12-05T17:00:00+01:00", 0.5),
        meter("2026-12-05T17:15:00+01:00", 0.5),
        meter("2026-12-05T17:30:00+01:00", 0.5),
    ]
    totals = tariff.hourly_totals(series, OSLO)
    assert totals == {datetime(2026, 12, 5, 17, tzinfo=OSLO): 1.5}


def test_capacity_headroom_when_today_is_in_the_top_three():
    days = {date(2026, 12, 1): 0.25, date(2026, 12, 4): 0.317, date(2026, 12, 5): 1.25}
    now = datetime(2026, 12, 5, 19, 30, tzinfo=OSLO)

    status = tariff.capacity_status(days, levels(), now)

    assert status["average"] == 0.606
    assert status["level_info"] == "0-2"
    assert status["next_step_threshold"] == 2.0001
    assert status["next_step_monthly_price"] == 150.0
    # 2.0001 * 3 - (0.317 + 0.25)
    assert status["headroom"] == 5.433


def test_capacity_headroom_when_today_is_not_yet_in_the_top_three():
    days = {
        date(2026, 12, 1): 1.0,
        date(2026, 12, 2): 1.5,
        date(2026, 12, 3): 1.8,
        date(2026, 12, 5): 0.2,
    }
    now = datetime(2026, 12, 5, 19, 30, tzinfo=OSLO)

    status = tariff.capacity_status(days, levels(), now)

    # Today would replace 1.0; the other two are 1.8 and 1.5.
    assert status["headroom"] == 2.7


def test_capacity_headroom_on_the_first_day():
    now = datetime(2026, 12, 1, 0, 30, tzinfo=OSLO)
    status = tariff.capacity_status({}, levels(), now)
    assert status["average"] == 0
    assert status["headroom"] == 2.0


def test_capacity_on_top_step_has_no_headroom():
    days = {date(2026, 12, 1): 3.0}
    now = datetime(2026, 12, 5, 19, 30, tzinfo=OSLO)
    status = tariff.capacity_status(days, levels(), now)
    assert status["level_info"] == "2-5"
    assert status["headroom"] is None


# --- Cost this month ----------------------------------------------------------


def test_month_cost_and_forecast():
    data = window(
        tariff_hour("2026-12-01T00:00:00+01:00", "2026-12-01T01:00:00+01:00", 0.314),
        tariff_hour("2026-12-01T06:00:00+01:00", "2026-12-01T07:00:00+01:00", 0.464),
    )
    series = [
        meter("2026-12-01T00:00:00+01:00", 1.0),
        meter("2026-12-01T06:00:00+01:00", 2.0),
    ]
    # Half-way through the 31-day month.
    now = datetime(2026, 12, 16, 12, 0, tzinfo=OSLO)

    cost = tariff.month_cost(series, data, 150.0, now)

    assert cost["energy_kwh"] == 3.0
    assert cost["energy_cost"] == round(0.314 + 2 * 0.464, 2)
    assert cost["fixed_cost"] == 75.0
    assert cost["data_until"] == datetime(2026, 12, 1, 7, tzinfo=OSLO)
    # Energy cost scaled from 7 metered hours to 744, plus the full fixed part.
    assert cost["forecast"] == round((0.314 + 0.928) * 744 / 7 + 150.0, 2)


def test_month_cost_counts_intervals_without_price():
    data = window(
        tariff_hour("2026-12-01T00:00:00+01:00", "2026-12-01T01:00:00+01:00", 0.314)
    )
    series = [meter("2026-12-01T05:00:00+01:00", 1.0)]
    now = datetime(2026, 12, 2, tzinfo=OSLO)
    cost = tariff.month_cost(series, data, 150.0, now)
    assert cost["missing_price"] == 1
    assert cost["energy_kwh"] == 0


# --- Live consumption ---------------------------------------------------------


def test_accumulator_integrates_power_within_the_hour():
    acc = tariff.HourEnergyAccumulator()
    acc.update(datetime(2026, 12, 5, 18, 0, tzinfo=OSLO), 2.0)
    acc.update(datetime(2026, 12, 5, 18, 30, tzinfo=OSLO), 4.0)

    now = datetime(2026, 12, 5, 18, 45, tzinfo=OSLO)
    assert acc.used(now) == 1.0 + 1.0  # 2 kW for 30 min + 4 kW for 15 min
    assert acc.projected(now) == 2.0 + 1.0  # plus 4 kW for the last 15 min
    assert acc.complete is False  # started without the previous hour


def test_accumulator_carries_power_into_the_next_hour():
    acc = tariff.HourEnergyAccumulator()
    acc.update(datetime(2026, 12, 5, 18, 50, tzinfo=OSLO), 3.0)
    acc.update(datetime(2026, 12, 5, 19, 10, tzinfo=OSLO), 3.0)

    assert acc.hour == datetime(2026, 12, 5, 19, tzinfo=OSLO)
    assert acc.complete is True
    assert round(acc.used(datetime(2026, 12, 5, 19, 10, tzinfo=OSLO)), 6) == 0.5
