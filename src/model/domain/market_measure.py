"""Daily measures computed from prices (003 data-model `listing_market_measures`,
`company_market_measures`, research R-209, R-210). Stored once, never recomputed (R-206)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class HighWindowKind(StrEnum):
    # The 52-week window is full of the listing's own bars.
    FULL = "FULL"
    # The listing is younger than the window: the high is the high since listing.
    SINCE_LISTING = "SINCE_LISTING"


class ListingMeasure(BaseModel):
    """One listing on one trading day with a valid bar."""

    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    trade_date: date
    close: Decimal
    # The highest split-adjusted close in the window, on trade_date's basis, and its date.
    high_52w: Decimal
    high_52w_date: date
    # close / high_52w - 1, rounded half-even to 6 decimals; never above 0.
    drawdown: Decimal = Field(le=0, ge=-1)
    high_window_kind: HighWindowKind
    # Typical daily traded value: the median close x volume of the last 63 valid bars; None
    # while fewer than 21 bars exist.
    adtv_usd: Decimal | None = Field(default=None, ge=0)
    rules_version: str


class EvStatus(StrEnum):
    VALUE = "VALUE"
    # An input is missing: never computed as if it were zero.
    UNAVAILABLE = "UNAVAILABLE"
    # Banks and insurers: debt and cash are their operating business.
    NOT_MEANINGFUL = "NOT_MEANINGFUL"


class EvReason(StrEnum):
    NO_TOTAL_DEBT = "NO_TOTAL_DEBT"
    NO_CASH = "NO_CASH"
    NO_MARKET_CAP = "NO_MARKET_CAP"
    BANK = "BANK"
    INSURANCE = "INSURANCE"


class CompanyMeasure(BaseModel):
    """One company on one trading day (R-210)."""

    model_config = ConfigDict(frozen=True)

    company_id: UUID
    trade_date: date
    primary_listing_id: UUID
    # None only when no class has both a share count and a price.
    market_cap: Decimal | None
    market_cap_currency: str = "USD"
    market_cap_partial: bool = False
    # XBRL class members left out of a partial market cap.
    missing_classes: tuple[str, ...] = ()
    # Unlisted common classes counted one for one at the primary close (R-210, 1.3.0).
    assumed_classes: tuple[str, ...] = ()
    # The oldest share-count date used, and the filings it came from.
    shares_as_of: date | None
    shares_accessions: tuple[str, ...] = ()
    enterprise_value: Decimal | None
    ev_status: EvStatus
    ev_reason: EvReason | None
    total_debt: Decimal | None
    cash: Decimal | None
    debt_fiscal_year: int | None
    # Debt counted as zero for a company reviewed as debt-free (rule debt_free, 1.6.0).
    debt_reviewed_none: bool = False
    cash_fiscal_year: int | None
    rules_version: str

    @model_validator(mode="after")
    def _consistent(self) -> CompanyMeasure:
        # The same rules the table's CHECK constraints hold.
        if (self.enterprise_value is not None) != (self.ev_status is EvStatus.VALUE):
            raise ValueError("enterprise_value is set exactly when ev_status is VALUE")
        if (self.ev_reason is None) != (self.ev_status is EvStatus.VALUE):
            raise ValueError("ev_reason is set exactly when ev_status is not VALUE")
        if self.debt_reviewed_none and self.total_debt != 0:
            raise ValueError("debt_reviewed_none needs total_debt 0")
        if self.missing_classes and not self.market_cap_partial:
            raise ValueError("missing_classes needs market_cap_partial")
        return self
