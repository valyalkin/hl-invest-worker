"""The EODHD responses the price jobs read (003 research R-201), parsed into typed models.

Prices and amounts are `Decimal`: JSON numbers are parsed with `parse_float=Decimal`, strings are
converted exactly, and a Python float (which could only come from a caller, never from [loads]) is
refused rather than rounded. `adjusted_close` is ignored on purpose: prices are stored as traded
and adjusted on read with split factors (R-202). Unknown fields are ignored, so a provider
addition never breaks a run. From `/api/user` only the call counter is read: the account's name
and email are never parsed, stored or logged.
"""

import json
import re
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from fractions import Fraction
from typing import Annotated

from pydantic import AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

SPLIT_RATIO = re.compile(r"^(?P<numerator>\d+(?:\.\d+)?)/(?P<denominator>\d+(?:\.\d+)?)$")


def loads(body: bytes) -> object:
    """JSON with exact decimals."""
    return json.loads(body, parse_float=Decimal)


def _exact_decimal(value: object) -> object:
    if isinstance(value, float):
        # A ValueError, not a TypeError: pydantic reports only ValueError as a field error.
        raise ValueError("must be an exact decimal (parsed with loads), not a float")  # noqa: TRY004
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("must be a decimal number") from exc
    return value


def _whole_number(value: object) -> object:
    """A share count. Past bulk days carry a few fractional volumes (TSLA on 2020-08-31:
    355123588.04, where `/api/eod` has 355123588); they round half-even to whole shares."""
    if isinstance(value, Decimal | str):
        number = Decimal(value)
        if not number.is_finite():
            raise ValueError("must be a number")
        return int(number.to_integral_value(rounding=ROUND_HALF_EVEN))
    return value


type Amount = Annotated[Decimal, BeforeValidator(_exact_decimal)]


class _Payload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)


def parse_list[T: BaseModel](model: type[T], body: bytes) -> list[T]:
    """A JSON array of [model] rows; anything else is a `ValueError`."""
    raw = loads(body)
    if not isinstance(raw, list):
        raise ValueError(  # noqa: TRY004 - callers treat any bad body as one ValueError
            f"expected a list of {model.__name__}, got {type(raw).__name__}"
        )
    return [model.model_validate(row) for row in raw]


# --------------------------------------------------------------------------------- prices


class EodBar(_Payload):
    """One row of `/api/eod/{symbol}`: a day as traded."""

    date: date
    open: Amount
    high: Amount
    low: Amount
    close: Amount
    # Zero is allowed here; the volume_non_negative check rejects negatives (R-207).
    volume: Annotated[int, BeforeValidator(_whole_number)]


class BulkBar(EodBar):
    """One row of `/api/eod-bulk-last-day/US`: every US symbol for one day."""

    code: str
    exchange_short_name: str


# ------------------------------------------------------------------------- corporate actions


class _SplitRatio(_Payload):
    date: date
    split: str
    numerator: int = 0
    denominator: int = 0

    @model_validator(mode="after")
    def _ratio(self) -> _SplitRatio:
        match = SPLIT_RATIO.match(self.split)
        if match is None:
            raise ValueError(
                f"split must look like 4.000000/1.000000 or 101.375/100, got {self.split!r}"
            )
        numerator = Decimal(match["numerator"])
        denominator = Decimal(match["denominator"])
        if numerator <= 0 or denominator <= 0:
            raise ValueError("split ratio parts must be positive")
        # Exact and in lowest terms: 4.000000/1.000000 is 4/1, 101.375000/100.000000 is 811/800.
        ratio = Fraction(numerator) / Fraction(denominator)
        object.__setattr__(self, "numerator", ratio.numerator)
        object.__setattr__(self, "denominator", ratio.denominator)
        return self


class Split(_SplitRatio):
    """One row of `/api/splits/{symbol}`: 4:1 is `numerator=4, denominator=1`; `date` is the
    first day on the new basis."""


class BulkSplit(_SplitRatio):
    """One row of `/api/eod-bulk-last-day/US?type=splits`."""

    code: str


class Dividend(_Payload):
    """One row of `/api/div/{symbol}`. `unadjustedValue` is the amount as traded; `value` is
    split-adjusted and used only when the unadjusted amount is missing."""

    ex_date: date = Field(validation_alias="date")
    amount: Amount = Field(validation_alias=AliasChoices("unadjustedValue", "value"))
    currency: str = Field(min_length=3, max_length=3)


class BulkDividend(_Payload):
    """One row of `/api/eod-bulk-last-day/US?type=dividends`."""

    code: str
    ex_date: date = Field(validation_alias="date")
    amount: Amount = Field(validation_alias=AliasChoices("unadjustedValue", "dividend", "value"))
    currency: str = Field(default="USD", min_length=3, max_length=3)


# ------------------------------------------------------------------------------- symbols


class SymbolRow(_Payload):
    """One row of `/api/exchange-symbol-list/US`. `type` is e.g. "Common Stock" (R-205)."""

    code: str = Field(validation_alias="Code")
    name: str = Field(validation_alias="Name")
    exchange: str = Field(validation_alias="Exchange")
    type: str = Field(validation_alias="Type")
    currency: str | None = Field(default=None, validation_alias="Currency")
    isin: str | None = Field(default=None, validation_alias="Isin")


class UserInfo(_Payload):
    """`/api/user`: the call counter only (free to call, confirmed P0 2026-12-21)."""

    api_requests: int = Field(validation_alias="apiRequests", ge=0)
    daily_rate_limit: int = Field(validation_alias="dailyRateLimit", ge=0)
