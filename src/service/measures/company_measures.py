"""Company market capitalisation and enterprise value for one trading day (003 research R-210,
FR-008, FR-008a). Pure.

- market cap = shares (on the day's basis) x the primary listing's close, rounded half-even to
  cents. No share count filed by the day: no market cap.
- several classes (US2): the sum over the latest filing's classes of class shares x that class's
  close; an unlisted class through its conversion rule (shares x ratio x the listed class's
  close). An unlisted common class with neither (market-rules 1.3.0) counts one for one at the
  primary close and is named as assumed, when it cannot be one of the live listings (one live
  listing, or every live listing matched to another class by ticker) and is not excluded. Any
  other class without a price is left out and the value is partial, naming the class. A class
  row without a trading symbol (pre-2019 cover pages) takes its member's ticker from any filing
  that names it: identity only, no later value is used. A cover-page symbol matches a listing
  ignoring punctuation (Brown-Forman files `BFB` for the listing `BF-B`). A cover page that still
  carries a ticker the listing has changed from (EchoStar files `SATS` for `ECHO`, 1.4.0): when
  exactly one class's cover ticker names no live listing and exactly one live listing is matched
  by no class, they are the same security. A live listing named in the rules as not a share class
  (Meta's `METAM`, 1.4.0) takes no part in the matching.
  Before the first per-class count: no market cap, never the company-wide total priced as one
  class (Berkshire's total is in class A equivalents; T111 finding).
- enterprise value = market cap + total debt - cash, from the latest annual facts filed on or
  before the day, both of the same fiscal year (market-rules 1.5.0). Banks and insurers:
  NOT_MEANINGFUL. Any missing input: UNAVAILABLE with the
  reason, never computed as if it were zero. Leases, preferred equity and minority interests are
  not added in this feature.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from model.domain.class_share import ClassCount
from model.domain.corporate_action import Split
from model.domain.fact import StoredValue
from model.domain.market_measure import CompanyMeasure, EvReason, EvStatus
from model.rules.market_rules import ClassConversion, MarketRules
from model.rules.universe_rules import Scorecard
from service.measures.listing_measures import CENT_PLACES, round_half_even
from service.measures.share_counts import (
    latest_class_counts,
    on_basis,
    single_class_shares,
)

NOT_MEANINGFUL = {Scorecard.BANK: EvReason.BANK, Scorecard.INSURANCE: EvReason.INSURANCE}


class CompanyInputs(BaseModel):
    """Everything a company's daily measure reads besides the close: all versions, any date."""

    model_config = ConfigDict(frozen=True)

    company_id: UUID
    primary_listing_id: UUID
    scorecard: Scorecard
    shares: Sequence[StoredValue]
    total_debt: Sequence[StoredValue]
    cash: Sequence[StoredValue]
    # The primary listing's splits.
    splits: Sequence[Split]
    # Several classes (US2): every filing's class rows, each live class's splits by ticker, and
    # this company's conversion rules for unlisted classes.
    class_counts: Sequence[ClassCount] = ()
    class_splits: Mapping[str, Sequence[Split]] = {}
    conversions: Sequence[ClassConversion] = ()
    # Members never counted one for one at the primary close (rule unlisted_class_exclusions).
    exclusions: Sequence[str] = ()
    # Live listings that are not one of the share classes (rule non_class_listings, 1.4.0).
    non_class_tickers: Sequence[str] = ()
    # Reviewed as carrying no debt from this fiscal year (rule debt_free, 1.6.0).
    debt_free_since: int | None = None


_Resolved = tuple[ClassCount, str | None, Fraction, bool]


def _renamed(resolved: list[_Resolved], closes: Mapping[str, Decimal]) -> list[_Resolved]:
    """Pair the one cover ticker that names no live listing with the one live listing no class
    names: the cover page still carries the listing's old ticker."""
    matched = {ticker for _, ticker, _, _ in resolved if ticker in closes}
    unmatched = [
        i
        for i, (_, ticker, _, cover) in enumerate(resolved)
        if cover and ticker is not None and ticker not in closes
    ]
    free = [ticker for ticker in closes if ticker not in matched]
    if len(unmatched) != 1 or len(free) != 1:
        return resolved
    i = unmatched[0]
    count, _, ratio, cover = resolved[i]
    return [*resolved[:i], (count, free[0], ratio, cover), *resolved[i + 1 :]]


@dataclass(frozen=True)
class _Cap:
    value: Decimal | None
    as_of: date | None
    accessions: tuple[str, ...]
    partial: bool = False
    missing: tuple[str, ...] = ()
    assumed: tuple[str, ...] = ()


_COMMON = re.compile(r"common|ordinary", re.IGNORECASE)
_NOT_COMMON = re.compile(r"preferred", re.IGNORECASE)


def _common_member(member: str) -> bool:
    local = member.rsplit(":", 1)[-1]
    return bool(_COMMON.search(local)) and not _NOT_COMMON.search(local)


def latest_annual(facts: Sequence[StoredValue], day: date) -> StoredValue | None:
    """The latest fiscal year among values filed on or before `day`; a restatement wins."""
    known = [fact for fact in facts if fact.filed_on <= day]
    return max(known, key=lambda f: (f.period.fiscal_year, f.filed_on), default=None)


def _single(inputs: CompanyInputs, day: date, close: Decimal, *, partial: bool) -> _Cap:
    count = single_class_shares(inputs.shares, inputs.splits, day)
    if count is None:
        return _Cap(value=None, as_of=None, accessions=())
    value = round_half_even(Fraction(close) * count.shares, CENT_PLACES)
    return _Cap(value=value, as_of=count.as_of, accessions=(count.accession,), partial=partial)


def _conversion(inputs: CompanyInputs, member: str, day: date) -> ClassConversion | None:
    rules = [
        c
        for c in inputs.conversions
        if c.member == member and (c.valid_from is None or c.valid_from <= day)
    ]
    return max(rules, key=lambda c: c.valid_from or date.min, default=None)


def _member_symbols(counts: Sequence[ClassCount]) -> dict[str, str]:
    """Each class member's trading symbol, from the latest filing that names one."""
    symbols: dict[str, str] = {}
    for count in sorted(counts, key=lambda c: (c.filed_on, c.accession)):
        if count.member is not None and count.trading_symbol is not None:
            symbols[count.member] = count.trading_symbol
    return symbols


def _key(ticker: str) -> str:
    return "".join(ch for ch in ticker.upper() if ch.isalnum())


def _listed(ticker: str | None, closes: Mapping[str, Decimal]) -> str | None:
    """The live listing a cover-page symbol names: exact, else the one equal without punctuation."""
    if ticker is None or ticker in closes:
        return ticker
    same = [k for k in closes if _key(k) == _key(ticker)]
    return same[0] if len(same) == 1 else ticker


def _by_class(
    inputs: CompanyInputs,
    day: date,
    close: Decimal,
    closes: Mapping[str, Decimal],
    *,
    assume_unlisted: bool,
) -> _Cap:
    counts = latest_class_counts(inputs.class_counts, day)
    if not counts:
        return _Cap(value=None, as_of=None, accessions=())
    symbols = _member_symbols(inputs.class_counts)
    closes = {k: v for k, v in closes.items() if k not in inputs.non_class_tickers}
    several_listed = len(closes) > 1
    resolved: list[_Resolved] = []
    for count in counts:
        ticker = count.trading_symbol or (symbols.get(count.member) if count.member else None)
        cover = ticker is not None
        ratio = Fraction(1)
        if ticker is None and count.member is not None:
            rule = _conversion(inputs, count.member, day)
            if rule is not None:
                ticker, ratio = rule.converts_to, Fraction(rule.ratio)
        resolved.append((count, _listed(ticker, closes), ratio, cover))
    resolved = _renamed(resolved, closes)
    matched = {ticker for _, ticker, _, _ in resolved if ticker in closes}
    # An unmatched class cannot be a live listing when every live listing is matched already,
    # or when there is only one (then it may be that one, valued at its own close anyway).
    can_assume = assume_unlisted and (not several_listed or matched >= set(closes))
    total = Fraction(0)
    used: list[ClassCount] = []
    missing: list[str] = []
    assumed: list[str] = []
    for count, ticker, ratio, _ in resolved:
        if ticker is None and count.member is None and not several_listed:
            price: Decimal | None = close  # a cover page without class members: the primary
            splits: Sequence[Split] = inputs.splits
        elif (
            ticker is None
            and count.member is not None
            and can_assume
            and _common_member(count.member)
            and count.member not in inputs.exclusions
        ):
            price, splits = close, inputs.splits  # one for one at the primary close (1.3.0)
            assumed.append(count.member)
        else:
            price = closes.get(ticker) if ticker is not None else None
            splits = inputs.class_splits.get(ticker, ()) if ticker is not None else ()
        if price is None:
            missing.append(count.member or ticker or "unknown")
            continue
        total += Fraction(price) * on_basis(count.shares, count.as_of, splits, day) * ratio
        used.append(count)
    if not used:
        return _Cap(value=None, as_of=None, accessions=(), partial=True, missing=tuple(missing))
    return _Cap(
        value=round_half_even(total, CENT_PLACES),
        as_of=min(c.as_of for c in used),
        accessions=(used[0].accession,),
        partial=bool(missing),
        missing=tuple(missing),
        assumed=tuple(assumed),
    )


def compute_company_measure(
    inputs: CompanyInputs,
    day: date,
    close: Decimal,
    rules: MarketRules,
    closes: Mapping[str, Decimal] | None = None,
) -> CompanyMeasure:
    """`close` is the primary listing's; `closes` every live class's close that day, by ticker
    (several classes only)."""
    cap = (
        _by_class(inputs, day, close, closes or {}, assume_unlisted=rules.unlisted_common_default)
        if inputs.class_counts
        else _single(inputs, day, close, partial=False)
    )
    market_cap = cap.value
    debt = latest_annual(inputs.total_debt, day)
    cash = latest_annual(inputs.cash, day)
    no_debt = _reviewed_no_debt(inputs.debt_free_since, debt, cash)

    status, reason = (
        _ev_status(inputs.scorecard, market_cap, debt, cash, same_year=rules.ev_same_fiscal_year)
        if not no_debt
        else _ev_status_no_debt(inputs.scorecard, market_cap)
    )
    enterprise_value = None
    debt_value: Decimal | None = None if debt is None else debt.value
    debt_year: int | None = None if debt is None else debt.period.fiscal_year
    if no_debt and cash is not None:
        debt_value, debt_year = Decimal(0), cash.period.fiscal_year
    if (
        status is EvStatus.VALUE
        and market_cap is not None
        and debt_value is not None
        and cash is not None
    ):
        enterprise_value = round_half_even(
            Fraction(market_cap) + Fraction(debt_value) - Fraction(cash.value), CENT_PLACES
        )

    return CompanyMeasure(
        company_id=inputs.company_id,
        trade_date=day,
        primary_listing_id=inputs.primary_listing_id,
        market_cap=market_cap,
        market_cap_partial=cap.partial,
        missing_classes=cap.missing,
        assumed_classes=cap.assumed,
        shares_as_of=cap.as_of,
        shares_accessions=cap.accessions,
        enterprise_value=enterprise_value,
        ev_status=status,
        ev_reason=reason,
        total_debt=debt_value,
        cash=None if cash is None else cash.value,
        debt_fiscal_year=debt_year,
        debt_reviewed_none=no_debt,
        cash_fiscal_year=None if cash is None else cash.period.fiscal_year,
        rules_version=rules.versioned_name,
    )


def _ev_status(
    scorecard: Scorecard,
    market_cap: Decimal | None,
    debt: StoredValue | None,
    cash: StoredValue | None,
    *,
    same_year: bool,
) -> tuple[EvStatus, EvReason | None]:
    if scorecard in NOT_MEANINGFUL:
        return EvStatus.NOT_MEANINGFUL, NOT_MEANINGFUL[scorecard]
    if market_cap is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_MARKET_CAP
    if debt is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_TOTAL_DEBT
    if cash is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_CASH
    stale = _older_of(debt, cash) if same_year else None
    if stale is not None:
        return EvStatus.UNAVAILABLE, stale
    return EvStatus.VALUE, None


def _reviewed_no_debt(
    since: int | None, debt: StoredValue | None, cash: StoredValue | None
) -> bool:
    """A reviewed debt-free company's cash year without a debt fact counts debt as zero (1.6.0).
    A debt fact for the cash year, or a later one, always wins."""
    if since is None or cash is None or cash.period.fiscal_year < since:
        return False
    return debt is None or debt.period.fiscal_year < cash.period.fiscal_year


def _ev_status_no_debt(
    scorecard: Scorecard, market_cap: Decimal | None
) -> tuple[EvStatus, EvReason | None]:
    if scorecard in NOT_MEANINGFUL:
        return EvStatus.NOT_MEANINGFUL, NOT_MEANINGFUL[scorecard]
    if market_cap is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_MARKET_CAP
    return EvStatus.VALUE, None


def _older_of(debt: StoredValue, cash: StoredValue) -> EvReason | None:
    """A debt line that stopped years ago (Digital Realty: fiscal 2011 beside 2025 cash) is not
    this year's debt: the older of the two is "not reported" (market-rules 1.5.0)."""
    debt_year, cash_year = debt.period.fiscal_year, cash.period.fiscal_year
    if debt_year < cash_year:
        return EvReason.NO_TOTAL_DEBT
    if cash_year < debt_year:
        return EvReason.NO_CASH
    return None
