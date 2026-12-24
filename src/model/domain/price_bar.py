"""One listing's trading day as traded, never split-adjusted (003 data-model `price_bars`,
research R-202, R-206, R-207)."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PriceBar(BaseModel):
    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    currency: str = Field(min_length=3, max_length=3)
    # 0 for the original; +1 per provider correction (R-206).
    revision: int = Field(default=0, ge=0)
    # The name of the first bar check it failed (R-207); None when valid.
    check_failed: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.check_failed is None

    @property
    def traded_value(self) -> Decimal:
        """close x volume, the day's traded value in the listing's currency."""
        return self.close * self.volume
