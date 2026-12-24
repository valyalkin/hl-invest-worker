"""What `prices-daily` works on (003 worker-cli.md steps 4-6)."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from model.rules.universe_rules import Scorecard


class PriceListing(BaseModel):
    """A listed common share class the price provider covers."""

    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    company_id: UUID
    provider_symbol: str
    # None while its history is still loading (FR-027).
    history_loaded_at: datetime | None
    # Market cap, else public float: the backfill loads the biggest companies first.
    size: Decimal | None


class MarketCompany(BaseModel):
    """An active company and what its daily market measures need."""

    model_config = ConfigDict(frozen=True)

    company_id: UUID
    cik: int
    scorecard: Scorecard
    primary_listing_id: UUID
    # More than one listed common class, or no total share count (Visa): market cap needs
    # per-class counts (R-210, R-211).
    needs_class_counts: bool
    class_facts_loaded_at: datetime | None

    @property
    def waiting_for_class_counts(self) -> bool:
        """Company measures are held back until the class counts are read (analysis I1)."""
        return self.needs_class_counts and self.class_facts_loaded_at is None
