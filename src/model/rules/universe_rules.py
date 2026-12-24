"""`rules/universe-rules.yaml`: who is in the US universe and how each company is classified
(002 contracts/rule-files.md, research R-101..R-107; 2.0.0 from 003 rule-files.md, R-205, R-213,
R-214)."""

import re
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from model.rules.loading import SEMVER, load_rule_file

FILE_NAME = "universe-rules.yaml"
MIN_SIC = 100
MAX_SIC = 9999

type Mic = Literal["XNYS", "XNAS"]
type SicRange = Annotated[tuple[int, int], Field(description="Inclusive [from, to]")]


class Scorecard(StrEnum):
    GENERAL = "GENERAL"
    BANK = "BANK"
    INSURANCE = "INSURANCE"
    REIT = "REIT"


class PrimaryListingRule(StrEnum):
    # 003: the listing with the highest typical daily traded value (R-213)...
    MOST_TRADED = "MOST_TRADED"
    # ...or, without one, the first NYSE/Nasdaq ticker in the SEC tickers file (002 R-106).
    SEC_FIRST_LISTED = "SEC_FIRST_LISTED"


class SizeMeasure(StrEnum):
    """What a company's size is judged on (R-214); the first one the company has wins."""

    MARKET_CAP = "MARKET_CAP"
    PUBLIC_FLOAT = "PUBLIC_FLOAT"


def _check_range(sic_range: tuple[int, int]) -> tuple[int, int]:
    low, high = sic_range
    if not MIN_SIC <= low <= high <= MAX_SIC:
        raise ValueError(
            f"SIC range {list(sic_range)} must be ordered and within {MIN_SIC}-{MAX_SIC}"
        )
    return sic_range


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ClassificationRule(_Frozen):
    scorecard: Scorecard
    sic: list[SicRange] = Field(min_length=1)

    @field_validator("sic")
    @classmethod
    def _ranges(cls, value: list[tuple[int, int]]) -> list[tuple[int, int]]:
        return [_check_range(r) for r in value]

    def matches(self, sic: int) -> bool:
        return any(low <= sic <= high for low, high in self.sic)


class ClassificationException(_Frozen):
    cik: int = Field(gt=0)
    scorecard: Scorecard
    name: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class ListingOverride(_Frozen):
    """A listing for a company the SEC's tickers file leaves out. Used only while the file has
    no row for the CIK, so the SEC's own data wins again once it lists the company (1.2.0)."""

    cik: int = Field(gt=0)
    ticker: str = Field(min_length=1)
    exchange: str = Field(min_length=1)  # the tickers file's name, e.g. NYSE
    name: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class MarketCapSize(_Frozen):
    retain_usd: Decimal = Field(gt=0)
    # Dropped only after market cap stayed below `retain_usd` on every run for this long.
    retain_period_months: int = Field(ge=1)
    # A latest market cap older than this is not used; the company falls back to its float.
    max_measure_age_trading_days: int = Field(ge=1)


class PublicFloatSize(_Frozen):
    """002's rule, unchanged."""

    retain_usd: Decimal = Field(gt=0)
    retain_consecutive_reports: int = Field(ge=1)


class SizeRules(_Frozen):
    measure_preference: list[SizeMeasure] = Field(min_length=1)
    admission_usd: Decimal = Field(gt=0)
    market_cap: MarketCapSize
    public_float: PublicFloatSize
    # Quarters of SEC shares-outstanding frames read to estimate a newcomer's market cap.
    candidate_shares_frames_quarters: int = Field(ge=1, le=16)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len(set(self.measure_preference)) != len(self.measure_preference):
            raise ValueError("size.measure_preference lists a measure more than once")
        if self.market_cap.retain_usd > self.admission_usd:
            raise ValueError("size.market_cap.retain_usd must not exceed size.admission_usd")
        if self.public_float.retain_usd > self.admission_usd:
            raise ValueError("size.public_float.retain_usd must not exceed size.admission_usd")
        return self


class LiquidityRules(_Frozen):
    # The most-traded listing's typical daily traded value (USD) needed for admission.
    admission_adtv_usd: Decimal = Field(gt=0)
    retain_period_months: int = Field(ge=1)
    # Days of bars read for a newcomer to measure its traded value.
    candidate_history_days: int = Field(ge=1)


class ListingRules(_Frozen):
    # EODHD's `Type` strings that become listings (confirmed in the Phase 0 check).
    security_types: list[str] = Field(min_length=1)
    primary_listing_rule: PrimaryListingRule
    # Another class becomes primary only when it trades this much more than the current one.
    primary_switch_margin: Decimal = Field(ge=0, lt=1)


class UniverseRules(_Frozen):
    version: str
    size: SizeRules
    liquidity: LiquidityRules
    listings: ListingRules
    public_float_lookback_quarters: int = Field(ge=1, le=16)
    max_annual_report_age_months: int = Field(ge=1)
    exchanges: dict[str, Mic] = Field(min_length=1)
    annual_report_forms: list[str] = Field(min_length=1)
    excluded_sic_codes: list[int]
    exclude_missing_sic: bool
    allowed_entity_types: list[str] = Field(min_length=1)
    excluded_ticker_patterns: list[re.Pattern[str]]
    classification: list[ClassificationRule]
    classification_exceptions: list[ClassificationException] = []
    listing_overrides: list[ListingOverride] = []
    cyclical_sic_ranges: list[SicRange]

    @field_validator("version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not SEMVER.match(value):
            raise ValueError("must be a semantic version such as 1.0.0")
        return value

    @field_validator("cyclical_sic_ranges")
    @classmethod
    def _cyclical_ranges(cls, value: list[tuple[int, int]]) -> list[tuple[int, int]]:
        return [_check_range(r) for r in value]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ciks = [e.cik for e in self.classification_exceptions]
        if len(ciks) != len(set(ciks)):
            raise ValueError("classification_exceptions lists a CIK more than once")
        overrides = [o.cik for o in self.listing_overrides]
        if len(overrides) != len(set(overrides)):
            raise ValueError("listing_overrides lists a CIK more than once")
        for override in self.listing_overrides:
            if override.exchange not in self.exchanges:
                raise ValueError(f"listing_overrides: exchange {override.exchange!r} is not listed")
        return self

    @property
    def rule_set_version(self) -> str:
        return f"universe-rules@{self.version}"

    # 002's names for the public-float rule, which 2.0.0 keeps as the fallback.
    @property
    def size_threshold_usd(self) -> Decimal:
        return self.size.admission_usd

    @property
    def retain_threshold_usd(self) -> Decimal:
        return self.size.public_float.retain_usd

    @property
    def retain_consecutive_reports(self) -> int:
        return self.size.public_float.retain_consecutive_reports

    def scorecard_for(self, cik: int, sic: int | None) -> Scorecard:
        """Exceptions first, then the SIC table (first match wins), else GENERAL (R-107)."""
        for exception in self.classification_exceptions:
            if exception.cik == cik:
                return exception.scorecard
        if sic is not None:
            for rule in self.classification:
                if rule.matches(sic):
                    return rule.scorecard
        return Scorecard.GENERAL

    def is_cyclical(self, sic: int | None) -> bool:
        return sic is not None and any(low <= sic <= high for low, high in self.cyclical_sic_ranges)

    def ticker_excluded(self, ticker: str) -> bool:
        return any(pattern.search(ticker) for pattern in self.excluded_ticker_patterns)


def load_universe_rules(rules_dir: Path) -> UniverseRules:
    return load_rule_file(rules_dir / FILE_NAME, UniverseRules)
