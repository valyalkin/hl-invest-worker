"""`rules/market-rules.yaml`: how prices become measures (003 contracts/rule-files.md, research
R-203, R-207..R-210, R-215, R-221)."""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator

from model.rules.loading import SEMVER, load_rule_file

FILE_NAME = "market-rules.yaml"
# FR-002 / SC-001: at least 10 years of history must be requested.
MIN_HISTORY_YEARS = 10
# The currencies the ECB publishes reference rates for (Frankfurter's list).
ECB_CURRENCIES = frozenset(
    [
        "AUD",
        "BGN",
        "BRL",
        "CAD",
        "CHF",
        "CNY",
        "CZK",
        "DKK",
        "EUR",
        "GBP",
        "HKD",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "ISK",
        "JPY",
        "KRW",
        "MXN",
        "MYR",
        "NOK",
        "NZD",
        "PHP",
        "PLN",
        "RON",
        "SEK",
        "SGD",
        "THB",
        "TRY",
        "USD",
        "ZAR",
    ]
)
REQUIRED_CURRENCIES = frozenset({"USD", "CAD"})
TICKER = re.compile(r"^[A-Z][A-Z0-9.-]{0,15}$")
PROVIDER_SYMBOL = re.compile(r"^[A-Z][A-Z0-9-]*\.[A-Z]+$")


class CheckName(StrEnum):
    """The bar checks (R-207), in the order they run."""

    POSITIVE_PRICES = "positive_prices"
    HIGH_LOW_ORDER = "high_low_order"
    CLOSE_IN_RANGE = "close_in_range"
    VOLUME_NON_NEGATIVE = "volume_non_negative"
    MAX_DAILY_MOVE = "max_daily_move"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BarCheck(_Frozen):
    name: CheckName
    # close_in_range: how far outside [low, high] a close may sit, as a fraction.
    tolerance: Decimal | None = Field(default=None, ge=0)
    # max_daily_move: the largest split-adjusted close-to-close move, as a fraction.
    limit: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _parameters(self) -> Self:
        if self.name is CheckName.CLOSE_IN_RANGE and self.tolerance is None:
            raise ValueError("close_in_range needs a tolerance")
        if self.name is CheckName.MAX_DAILY_MOVE and self.limit is None:
            raise ValueError("max_daily_move needs a limit")
        return self


class ClassConversion(_Frozen):
    """An unlisted class valued through the listed class it converts into (R-210)."""

    cik: PositiveInt
    member: str = Field(min_length=1, max_length=96)
    converts_to: str
    ratio: Decimal = Field(gt=0)
    valid_from: date | None = None
    source: str = Field(min_length=1)

    @field_validator("converts_to")
    @classmethod
    def _ticker(cls, value: str) -> str:
        if not TICKER.match(value):
            raise ValueError(f"converts_to must be an upper-case ticker, got {value!r}")
        return value


class ClassExclusion(_Frozen):
    """An unlisted class never counted one for one at the primary close (R-210, 1.3.0)."""

    cik: PositiveInt
    member: str = Field(min_length=1, max_length=96)
    reason: str = Field(min_length=1)


class DebtFree(_Frozen):
    """A company reviewed as carrying no debt from a fiscal year on (1.6.0)."""

    cik: PositiveInt
    since_fiscal_year: int = Field(ge=1990, le=2100)
    source: str = Field(min_length=1)


class NonClassListing(_Frozen):
    """A live listing of the company that is not one of its share classes (R-210, 1.4.0)."""

    cik: PositiveInt
    ticker: str
    reason: str = Field(min_length=1)

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, value: str) -> str:
        if not TICKER.match(value):
            raise ValueError(f"ticker must be an upper-case ticker, got {value!r}")
        return value


class MarketRules(_Frozen):
    version: str
    history_start: date
    reference_symbol: str
    min_bulk_rows: PositiveInt
    price_basis: Literal["CLOSE"]
    drawdown_window_days: PositiveInt
    adtv_window_trading_days: PositiveInt
    adtv_min_bars: PositiveInt
    correction_window_days: PositiveInt
    bulk_catch_up_max_days: PositiveInt
    stale_trading_days: PositiveInt
    fx_stale_days: PositiveInt
    fx_currencies: list[str] = Field(min_length=1)
    checks: list[BarCheck] = Field(min_length=1)
    class_conversions: list[ClassConversion] = Field(default_factory=list)
    # 1.3.0: an unlisted common class without a conversion rule counts one for one at the
    # primary close, named in assumed_classes, unless excluded.
    unlisted_common_default: bool = False
    unlisted_class_exclusions: list[ClassExclusion] = Field(default_factory=list)
    # 1.4.0: live listings left out of a company's class matching.
    non_class_listings: list[NonClassListing] = Field(default_factory=list)
    # 1.5.0: enterprise value only from total debt and cash of the same fiscal year; an older
    # debt (or cash) figure is "not reported" rather than mixed with a newer one.
    ev_same_fiscal_year: bool = False
    # 1.6.0: reviewed debt-free companies; a cash year without a total_debt fact counts as zero.
    debt_free: list[DebtFree] = Field(default_factory=list)

    @field_validator("debt_free")
    @classmethod
    def _one_debt_free_per_company(cls, value: list[DebtFree]) -> list[DebtFree]:
        ciks = [entry.cik for entry in value]
        if len(ciks) != len(set(ciks)):
            raise ValueError("debt_free names each company once")
        return value

    @field_validator("version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not SEMVER.match(value):
            raise ValueError("version must be MAJOR.MINOR.PATCH")
        return value

    @field_validator("history_start")
    @classmethod
    def _ten_years(cls, value: date) -> date:
        today = date.today()  # noqa: DTZ011 - a calendar bound on a file, not a timestamp
        latest = today.replace(year=today.year - MIN_HISTORY_YEARS)
        if value > latest:
            raise ValueError(f"history_start must be on or before {latest} (10 years of history)")
        return value

    @field_validator("reference_symbol")
    @classmethod
    def _symbol(cls, value: str) -> str:
        if not PROVIDER_SYMBOL.match(value):
            raise ValueError("reference_symbol must be a provider symbol such as SPY.US")
        return value

    @field_validator("fx_currencies")
    @classmethod
    def _currencies(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - ECB_CURRENCIES)
        if unknown:
            raise ValueError(f"fx_currencies has codes the ECB does not publish: {unknown}")
        missing = sorted(REQUIRED_CURRENCIES - set(value))
        if missing:
            raise ValueError(f"fx_currencies must include {missing}")
        return value

    @field_validator("checks")
    @classmethod
    def _unique_checks(cls, value: list[BarCheck]) -> list[BarCheck]:
        names = [check.name for check in value]
        if len(names) != len(set(names)):
            raise ValueError("checks must not repeat a name")
        return value

    @model_validator(mode="after")
    def _adtv_window(self) -> Self:
        if self.adtv_min_bars > self.adtv_window_trading_days:
            raise ValueError("adtv_min_bars must not exceed adtv_window_trading_days")
        return self

    @property
    def versioned_name(self) -> str:
        """`market-rules@1.0.0`, stored on every measure row."""
        return f"market-rules@{self.version}"

    def check(self, name: CheckName) -> BarCheck:
        for check in self.checks:
            if check.name is name:
                return check
        raise KeyError(name)


def load_market_rules(rules_dir: Path) -> MarketRules:
    return load_rule_file(rules_dir / FILE_NAME, MarketRules)
