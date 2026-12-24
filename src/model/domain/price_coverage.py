"""One listing's price data health (003 data-model `price_coverage`, research R-208, FR-021)."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class HistoryStatus(StrEnum):
    LOADING = "LOADING"
    LOADED = "LOADED"
    NOT_IN_PRICE_PROVIDER = "NOT_IN_PRICE_PROVIDER"


class BarStats(BaseModel):
    """What the stored bars of one listing add up to."""

    model_config = ConfigDict(frozen=True)

    first_bar_date: date | None = None
    last_bar_date: date | None = None
    last_valid_bar_date: date | None = None
    # Bars on a calendar trading day between the first and last bar, both ends included.
    bars_on_trading_days: int = Field(default=0, ge=0)
    failed_bars: int = Field(default=0, ge=0)


class CoverageInputs(BaseModel):
    """Everything the coverage of one listing is computed from."""

    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    ticker: str
    provider_symbol: str | None
    history_loaded_at: datetime | None
    stats: BarStats
    corrections_30d: int = Field(default=0, ge=0)
    # Provider splits of this listing (effective date, ratio).
    splits: tuple[tuple[date, Fraction], ...] = ()
    # When a SPLIT change was recorded in the company's share facts (filed_on).
    split_fact_dates: tuple[date, ...] = ()
    # Splits are compared with share facts only when the company has one live listing.
    single_listing: bool = True


class ListingCoverage(BaseModel):
    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    first_bar_date: date | None
    last_bar_date: date | None
    last_valid_bar_date: date | None
    years: Decimal
    gap_days: int = Field(ge=0)
    failed_bars: int = Field(ge=0)
    corrections_30d: int = Field(ge=0)
    history_status: HistoryStatus
    split_mismatch: bool
    symbol_pending: bool
