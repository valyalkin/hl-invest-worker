"""Frankfurter time-series parsing (T097): exact decimals, quotes filtered, oldest date first."""

import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from client.frankfurter.payloads import parse_time_series, rows
from config.edgar import PROJECT_ROOT

RECORDED = PROJECT_ROOT / "tests" / "fixtures" / "frankfurter" / "timeseries.json"


def test_a_time_series_becomes_rows_of_exact_rates_oldest_first() -> None:
    body = json.dumps(
        {
            "amount": 1.0,
            "base": "EUR",
            "rates": {
                "2026-12-18": {"CAD": 1.6243, "USD": 1.1836, "GBP": 0.87},
                "2026-12-17": {"CAD": 1.6201, "USD": 1.18},
            },
        }
    ).encode()

    result = rows(parse_time_series(body), frozenset({"USD", "CAD"}))

    assert [(r.rate_date, r.quote, r.rate) for r in result] == [
        (date(2026, 12, 17), "CAD", Decimal("1.6201")),
        (date(2026, 12, 17), "USD", Decimal("1.18")),
        (date(2026, 12, 18), "CAD", Decimal("1.6243")),
        (date(2026, 12, 18), "USD", Decimal("1.1836")),
    ]
    assert {r.base for r in result} == {"EUR"}


@pytest.mark.parametrize(
    "body",
    [
        b"[]",
        b'{"base": "EUR"}',
        b'{"base": "EUR", "rates": {"2026-12-18": {"USD": 0}}}',
        b'{"base": "EUR", "rates": {"not-a-date": {"USD": 1.1}}}',
    ],
)
def test_anything_but_a_time_series_of_positive_rates_is_refused(body: bytes) -> None:
    with pytest.raises(ValidationError):
        parse_time_series(body)


def test_the_recorded_series_is_daily_ecb_history_since_2007() -> None:
    series = parse_time_series(RECORDED.read_bytes())
    days = sorted(series.rates)

    assert series.base == "EUR"
    assert days[0] <= date(2007, 1, 2)
    assert days[-1] >= date(2026, 12, 18)
    # About 255 ECB dates a year: daily, not sampled.
    assert len(days) > 5_000
    assert all(set(quotes) == {"CAD", "USD"} for quotes in series.rates.values())
