"""Corporate actions a listing's prices and share counts depend on (003 data-model
`corporate_actions`, research R-202). Stored as reported, insert only."""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Split(BaseModel):
    """A split: 4:1 is `numerator=4, denominator=1`; 1:10 reverse is `1, 10`. `effective_date`
    is the first trading day on the new basis."""

    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    effective_date: date
    numerator: int = Field(gt=0)
    denominator: int = Field(gt=0)

    @property
    def ratio(self) -> Fraction:
        return Fraction(self.numerator, self.denominator)


class CashDividend(BaseModel):
    """A cash dividend per share, as traded, on its ex-date."""

    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    ex_date: date
    amount: Decimal = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
