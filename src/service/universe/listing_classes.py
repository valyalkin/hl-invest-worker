"""Every common share class as a listing (research R-205). Pure: the decision only; the
repository writes it.

- A company's SEC tickers on NYSE/Nasdaq (not warrants, units, rights or preferred by suffix)
  become listings when the price provider lists the same code as a common stock.
- A live listing whose ticker left the SEC file while exactly one new ticker appeared is a rename
  (FB -> META): the listing keeps its bars and takes the new ticker; its provider symbol follows
  once the provider lists the new code (until then the old symbol stays: "symbol pending").
- A listing missing from **both** the SEC file and the provider's symbol list is delisted on its
  last bar date. Missing from only one is a lag or a halt, never a delisting.
- A company none of whose tickers the provider lists keeps (or gets) its first SEC ticker as a
  listing without a provider symbol ("not in price provider").
- With the company's latest 10-K cover page read (`cover_symbols`, 003 T117): an SEC ticker that
  is not a share class on it is a note, unit or right sharing the CIK (Alphabet's GOOGM, Duke's
  DUKB), whatever the provider calls it. It gets no listing, and a live one is removed with its
  prices. Only when every class ticker on the cover page is in the SEC file: a cover page still
  carrying an old ticker says nothing about the new one.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from client.edgar.payloads import TickerRow
from model.rules.universe_rules import Mic, UniverseRules

PROVIDER_SUFFIX = ".US"


@dataclass(frozen=True)
class SecTicker:
    ticker: str
    exchange_mic: Mic
    sec_order: int  # position of the row in the SEC tickers file


@dataclass(frozen=True)
class CurrentListing:
    """A live listing of the company, as stored."""

    id: UUID
    ticker: str
    exchange_mic: Mic
    sec_order: int
    provider_symbol: str | None
    ticker_since: date
    last_bar_date: date | None = None


@dataclass(frozen=True)
class AddListing:
    ticker: str
    exchange_mic: Mic
    sec_order: int
    provider_symbol: str | None


@dataclass(frozen=True)
class ChangeListing:
    listing_id: UUID
    ticker: str
    exchange_mic: Mic
    sec_order: int
    provider_symbol: str | None
    # Set on a rename: the former ticker goes to the ticker history.
    former_ticker: str | None = None
    former_since: date | None = None


@dataclass(frozen=True)
class DelistListing:
    listing_id: UUID
    on: date


@dataclass(frozen=True)
class RemoveListing:
    """Not a share class (a note or unit): removed with its prices and measures."""

    listing_id: UUID
    ticker: str


type ListingChange = AddListing | ChangeListing | DelistListing | RemoveListing


@dataclass(frozen=True)
class ListingPlan:
    changes: tuple[ListingChange, ...] = ()
    # Tickers live after the plan, for the primary rule.
    live: tuple[str, ...] = ()
    not_in_provider: tuple[str, ...] = field(default=())
    symbol_pending: tuple[str, ...] = field(default=())


def non_class_tickers(sec: Sequence[SecTicker], cover_symbols: frozenset[str] | None) -> set[str]:
    """The SEC tickers that are not a share class on the latest cover page, or none when that
    cannot be told (no cover page read, or one naming a ticker the SEC no longer lists)."""
    if not cover_symbols:
        return set()
    tickers = {t.ticker for t in sec}
    if not cover_symbols <= tickers:
        return set()
    return tickers - cover_symbols


def provider_symbol(ticker: str) -> str:
    return f"{ticker}{PROVIDER_SUFFIX}"


def sec_tickers(rules: UniverseRules, rows: Sequence[tuple[int, TickerRow]]) -> list[SecTicker]:
    """The company's NYSE/Nasdaq tickers in SEC order, without suffix-excluded ones."""
    found: dict[str, SecTicker] = {}
    for position, row in rows:
        mic = rules.exchanges.get(row.exchange or "")
        if mic is None or rules.ticker_excluded(row.ticker) or row.ticker in found:
            continue
        found[row.ticker] = SecTicker(ticker=row.ticker, exchange_mic=mic, sec_order=position)
    return sorted(found.values(), key=lambda t: t.sec_order)


@dataclass
class _Plan:
    """Mutable while the plan is built."""

    changes: list[ListingChange] = field(default_factory=list)
    live: list[str] = field(default_factory=list)
    not_in_provider: list[str] = field(default_factory=list)
    symbol_pending: list[str] = field(default_factory=list)

    def symbol_for(self, ticker: str, *, is_common: bool, current: str | None) -> str | None:
        """The provider symbol a live listing should carry, noting why when it has none yet."""
        if is_common:
            return provider_symbol(ticker)
        if current is None:
            self.not_in_provider.append(ticker)
        elif current != provider_symbol(ticker):
            self.symbol_pending.append(ticker)
        return current

    def freeze(self) -> ListingPlan:
        return ListingPlan(
            changes=tuple(self.changes),
            live=tuple(self.live),
            not_in_provider=tuple(self.not_in_provider),
            symbol_pending=tuple(self.symbol_pending),
        )


def plan_listings(
    rules: UniverseRules,
    sec: Sequence[SecTicker],
    provider_types: Mapping[str, str],
    current: Sequence[CurrentListing],
    today: date,
    *,
    cover_symbols: frozenset[str] | None = None,
) -> ListingPlan:
    """`provider_types` maps each code in the provider's symbol list to its `Type`;
    `cover_symbols` the class tickers on the company's latest 10-K cover page, when read."""

    def is_common(ticker: str) -> bool:
        return provider_types.get(ticker) in rules.listings.security_types

    plan = _Plan()
    not_classes = non_class_tickers(sec, cover_symbols)
    if not_classes:
        sec = [t for t in sec if t.ticker not in not_classes]
        plan.changes.extend(
            RemoveListing(listing.id, listing.ticker)
            for listing in current
            if listing.ticker in not_classes
        )
        current = [listing for listing in current if listing.ticker not in not_classes]
    by_ticker = {t.ticker: t for t in sec}
    held = {listing.ticker for listing in current}
    vanished = [listing for listing in current if listing.ticker not in by_ticker]
    # A rename's new code is absent from the provider or listed as common, never a known
    # non-common security (a note or fund sharing the CIK).
    appeared = [
        t
        for t in sec
        if t.ticker not in held and (t.ticker not in provider_types or is_common(t.ticker))
    ]
    renamed: dict[UUID, SecTicker] = {}
    if len(vanished) == 1 and len(appeared) == 1:
        renamed[vanished[0].id] = appeared[0]

    for listing in current:
        target = renamed.get(listing.id) or by_ticker.get(listing.ticker)
        if target is None:
            if listing.ticker in provider_types:  # still quoted: an SEC lag, not a delisting
                plan.live.append(listing.ticker)
                continue
            plan.changes.append(DelistListing(listing.id, listing.last_bar_date or today))
            continue
        symbol = plan.symbol_for(
            target.ticker, is_common=is_common(target.ticker), current=listing.provider_symbol
        )
        plan.live.append(target.ticker)
        rename = target.ticker != listing.ticker
        if rename or (target.exchange_mic, target.sec_order, symbol) != (
            listing.exchange_mic,
            listing.sec_order,
            listing.provider_symbol,
        ):
            plan.changes.append(
                ChangeListing(
                    listing_id=listing.id,
                    ticker=target.ticker,
                    exchange_mic=target.exchange_mic,
                    sec_order=target.sec_order,
                    provider_symbol=symbol,
                    former_ticker=listing.ticker if rename else None,
                    former_since=listing.ticker_since if rename else None,
                )
            )

    taken = set(plan.live) | {t.ticker for t in renamed.values()}
    for ticker in sec:
        if ticker.ticker not in taken and is_common(ticker.ticker):
            plan.changes.append(
                AddListing(
                    ticker.ticker,
                    ticker.exchange_mic,
                    ticker.sec_order,
                    provider_symbol(ticker.ticker),
                )
            )
            plan.live.append(ticker.ticker)

    if not plan.live and sec:
        first = sec[0]
        plan.changes.append(AddListing(first.ticker, first.exchange_mic, first.sec_order, None))
        plan.live.append(first.ticker)
        plan.not_in_provider.append(first.ticker)
    return plan.freeze()
