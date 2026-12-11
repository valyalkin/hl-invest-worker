"""Each company's single primary listing in 002 (research R-106). Pure: the decision only; the
repository stamps dates and writes it."""

__all__ = [
    "Create",
    "Delist",
    "PrimaryTicker",
    "Unchanged",
    "Update",
    "primary_ticker",
    "reconcile",
]

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from client.edgar.payloads import TickerRow
from model.domain.listing import Listing, PrimaryTicker
from model.rules.universe_rules import UniverseRules


@dataclass(frozen=True)
class Create:
    primary: PrimaryTicker


@dataclass(frozen=True)
class Update:
    listing_id: UUID
    primary: PrimaryTicker
    former_ticker: str | None  # set when the ticker changed: it goes to the history
    former_since: date | None


@dataclass(frozen=True)
class Delist:
    listing_id: UUID


@dataclass(frozen=True)
class Unchanged:
    pass


type ListingAction = Create | Update | Delist | Unchanged


def primary_ticker(
    rules: UniverseRules, company_rows: Sequence[tuple[int, TickerRow]]
) -> PrimaryTicker | None:
    """The first of the company's rows (SEC order, with their file positions) on NYSE/Nasdaq whose
    ticker is a common share (`SEC_FIRST_LISTED`)."""
    for position, row in company_rows:
        mic = rules.exchanges.get(row.exchange or "")
        if mic is not None and not rules.ticker_excluded(row.ticker):
            return PrimaryTicker(ticker=row.ticker, exchange_mic=mic, sec_order=position)
    return None


def reconcile(current: Listing | None, primary: PrimaryTicker | None) -> ListingAction:
    live = current if current is not None and current.delisted_on is None else None
    if live is None:
        return Create(primary) if primary is not None else Unchanged()
    if primary is None:
        return Delist(live.id)
    if (primary.ticker, primary.exchange_mic, primary.sec_order) == (
        live.ticker,
        live.exchange_mic,
        live.sec_order,
    ):
        return Unchanged()
    changed = primary.ticker != live.ticker
    return Update(
        live.id,
        primary,
        former_ticker=live.ticker if changed else None,
        former_since=live.ticker_since if changed else None,
    )
