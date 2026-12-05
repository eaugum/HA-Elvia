"""Tests for the Home Assistant-free tariff helpers."""

from __future__ import annotations

from datetime import datetime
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
