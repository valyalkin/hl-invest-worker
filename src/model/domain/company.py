"""A company of the US universe, as the universe job stores it (data-model.md `companies`)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from model.rules.universe_rules import Scorecard, SizeMeasure


class CompanyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class InactiveReason(StrEnum):
    """The first universe rule a company fails (research R-105); values match the DB CHECK."""

    NOT_LISTED = "NOT_LISTED"
    BELOW_SIZE_THRESHOLD = "BELOW_SIZE_THRESHOLD"
    NOT_A_10K_FILER = "NOT_A_10K_FILER"
    NO_RECENT_ANNUAL_REPORT = "NO_RECENT_ANNUAL_REPORT"
    EXCLUDED_TYPE = "EXCLUDED_TYPE"
    # 003 (R-214): the most-traded class stayed below the liquidity threshold too long.
    BELOW_LIQUIDITY_THRESHOLD = "BELOW_LIQUIDITY_THRESHOLD"


class PublicFloat(BaseModel):
    """The latest `dei:EntityPublicFloat` in USD and the quarter-end it is as of (R-103)."""

    model_config = ConfigDict(frozen=True)

    amount: Decimal
    as_of: date


class Company(BaseModel):
    """Every column the universe job owns. `id` is None until the row is inserted."""

    model_config = ConfigDict(frozen=True)

    id: UUID | None = None
    cik: int
    name: str
    former_names: tuple[str, ...] = ()
    sic_code: int | None
    sic_description: str | None
    scorecard_model: Scorecard
    cyclical: bool
    fiscal_year_end: str | None
    public_float: PublicFloat | None
    status: CompanyStatus
    inactive_reason: InactiveReason | None = None
    inactive_since: date | None = None
    size_unknown: bool = False
    below_retain_count: int = 0
    universe_rules_version: str
    latest_annual_accession: str | None
    # 003 (R-214): what size was judged on, and since when the company has been below the
    # market-cap or liquidity retain threshold (None while at or above).
    size_measure: SizeMeasure = SizeMeasure.PUBLIC_FLOAT
    size_below_since: date | None = None
    liquidity_below_since: date | None = None

    @model_validator(mode="after")
    def _reason_iff_inactive(self) -> Self:
        inactive = self.status is CompanyStatus.INACTIVE
        if inactive != (self.inactive_reason is not None) or inactive != (
            self.inactive_since is not None
        ):
            raise ValueError("inactive_reason and inactive_since are set exactly when INACTIVE")
        return self


class FactsTarget(BaseModel):
    """An active company whose facts need loading (contracts/worker-cli.md fundamentals step 2)."""

    model_config = ConfigDict(frozen=True)

    company_id: UUID
    cik: int
    scorecard: Scorecard
    latest_annual_accession: str | None
    # 003: live listings, for the per-class share counts selection (R-211).
    live_listings: int = 1
