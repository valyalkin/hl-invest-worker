"""Frankfurter's time-series response (003 research R-215): ECB reference rates against EUR.

`{"base": "EUR", "start_date": ..., "end_date": ..., "rates": {"2026-12-17": {"CAD": 1.6243,
"USD": 1.1836}, ...}}`. Rates are parsed as exact decimals; unknown fields are ignored.
"""

import json
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from model.domain.fx_rate import FxRow


def _positive(value: Decimal) -> Decimal:
    if not value.is_finite() or value <= 0:
        raise ValueError("must be a positive rate")
    return value


type Rate = Annotated[Decimal, AfterValidator(_positive)]


class TimeSeries(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    base: str
    rates: dict[date, dict[str, Rate]]


def parse_time_series(body: bytes) -> TimeSeries:
    """A `ValueError` (pydantic's ValidationError is one) for anything but a time series."""
    return TimeSeries.model_validate(json.loads(body, parse_float=Decimal))


def rows(series: TimeSeries, quotes: frozenset[str]) -> list[FxRow]:
    """The rates for [quotes], oldest date first. A quote the response lacks is left out."""
    return [
        FxRow(base=series.base, quote=quote, rate_date=day, rate=rate)
        for day in sorted(series.rates)
        for quote, rate in sorted(series.rates[day].items())
        if quote in quotes
    ]
