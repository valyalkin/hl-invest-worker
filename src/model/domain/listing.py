"""A company's listing on NYSE or Nasdaq (data-model.md `listings`, research R-106)."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from model.rules.universe_rules import Mic


class Listing(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    company_id: UUID
    exchange_mic: Mic
    ticker: str
    sec_order: int
    listed_from: date
    # The day the current ticker took effect: `listed_from`, or the last ticker change.
    ticker_since: date
    delisted_on: date | None = None


class TickerHistoryEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    listing_id: UUID
    ticker: str
    valid_from: date
    valid_to: date


@dataclass(frozen=True)
class PrimaryTicker:
    """The ticker the company's primary listing should carry (rule `SEC_FIRST_LISTED`)."""

    ticker: str
    exchange_mic: Mic
    sec_order: int  # position of the row in the SEC tickers file
