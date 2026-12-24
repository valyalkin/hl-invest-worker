"""One published ECB reference rate (003 R-215)."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class FxRow(BaseModel):
    """1 [base] = [rate] [quote] on [rate_date], as the ECB published it."""

    model_config = ConfigDict(frozen=True)

    base: str
    quote: str
    rate_date: date
    rate: Decimal
