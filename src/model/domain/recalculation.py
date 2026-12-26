"""What `recalculate-company-measures` reports per company (contracts/worker-cli.md
"Recalculating company measures")."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class LatestCap(BaseModel):
    """A company's `company_market_latest` market cap, as shown in the app."""

    model_config = ConfigDict(frozen=True)

    ticker: str
    trade_date: date
    market_cap: Decimal | None
    partial: bool
    assumed: bool


class CompanyRecalculated(BaseModel):
    model_config = ConfigDict(frozen=True)

    cik: int
    before: LatestCap | None
    after: LatestCap | None
    deleted: int = 0
    written: int = 0
    # Still waiting for its per-class share counts, so nothing was written (analysis I1); the
    # daily run fills it in once they arrive.
    waiting: bool = False
