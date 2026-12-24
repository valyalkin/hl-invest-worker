"""Price coverage per listing (003 task T107, data-model `price_coverage`, research R-208).

Pure: the repository supplies the stored facts, this decides what they mean.

- `gap_days`: calendar trading days between the first and last bar (both included) without a
  bar. Weekends and exchange holidays are not trading days, so they are never gaps.
- `years`: calendar days between the first and last bar / 365.25, to 1 decimal (half even).
- `split_mismatch`: a provider split with no SPLIT change in share facts filed within 15 months
  after it, or a SPLIT change with no provider split in the 15 months before it. A split is
  judged only once its 15 months have passed, and only splits and changes on or after the first
  bar count (older ones cannot be checked against prices). Only companies with one live listing
  are compared: a class split of a multi-class company (BRK-B 2010) can leave the company's
  share facts, kept on a class A basis, unchanged.
- `history_status`: no provider symbol → NOT_IN_PRICE_PROVIDER; history not loaded → LOADING.
- `symbol_pending`: the provider symbol is not `<current ticker>.US` (R-205, after a ticker
  change EODHD does not list yet).
"""

from bisect import bisect_left, bisect_right
from calendar import monthrange
from collections.abc import Collection, Iterable, Sequence
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from model.domain.price_bar import PriceBar
from model.domain.price_coverage import BarStats, CoverageInputs, HistoryStatus, ListingCoverage

DAYS_PER_YEAR = Decimal("365.25")
TENTH = Decimal("0.1")
SPLIT_MATCH_MONTHS = 15
PROVIDER_SUFFIX = ".US"


def bar_stats(bars: Iterable[PriceBar], calendar: Collection[date]) -> BarStats:
    """What `PriceCoverageRepository.inputs` computes in SQL, for tests and small sets."""
    ordered = sorted(bars, key=lambda bar: bar.trade_date)
    if not ordered:
        return BarStats()
    valid = [bar.trade_date for bar in ordered if bar.is_valid]
    return BarStats(
        first_bar_date=ordered[0].trade_date,
        last_bar_date=ordered[-1].trade_date,
        last_valid_bar_date=valid[-1] if valid else None,
        bars_on_trading_days=sum(1 for bar in ordered if bar.trade_date in calendar),
        failed_bars=len(ordered) - len(valid),
    )


def trading_days_between(calendar: Sequence[date], first: date, last: date) -> int:
    """Trading days in `[first, last]`; `calendar` is sorted."""
    return bisect_right(calendar, last) - bisect_left(calendar, first)


def years_between(first: date | None, last: date | None) -> Decimal:
    if first is None or last is None:
        return Decimal("0.0")
    return (Decimal((last - first).days) / DAYS_PER_YEAR).quantize(TENTH, ROUND_HALF_EVEN)


def add_months(day: date, months: int) -> date:
    """`day` moved by whole months, clamped to the month's last day (31 Jan + 1 → 28/29 Feb)."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def split_mismatch(inputs: CoverageInputs, today: date) -> bool:
    first = inputs.stats.first_bar_date
    if not inputs.single_listing or first is None:
        return False
    facts = [day for day in inputs.split_fact_dates if day >= first]
    splits = [day for day, _ in inputs.splits if day >= first]
    for split in splits:
        deadline = add_months(split, SPLIT_MATCH_MONTHS)
        if deadline <= today and not any(split <= fact <= deadline for fact in facts):
            return True
    return any(
        not any(add_months(fact, -SPLIT_MATCH_MONTHS) <= split <= fact for split in splits)
        for fact in facts
    )


def history_status(inputs: CoverageInputs) -> HistoryStatus:
    if inputs.provider_symbol is None:
        return HistoryStatus.NOT_IN_PRICE_PROVIDER
    if inputs.history_loaded_at is None:
        return HistoryStatus.LOADING
    return HistoryStatus.LOADED


def compute(inputs: CoverageInputs, calendar: Sequence[date], today: date) -> ListingCoverage:
    stats = inputs.stats
    gaps = 0
    if stats.first_bar_date is not None and stats.last_bar_date is not None:
        span = trading_days_between(calendar, stats.first_bar_date, stats.last_bar_date)
        gaps = max(span - stats.bars_on_trading_days, 0)
    symbol = inputs.provider_symbol
    return ListingCoverage(
        listing_id=inputs.listing_id,
        first_bar_date=stats.first_bar_date,
        last_bar_date=stats.last_bar_date,
        last_valid_bar_date=stats.last_valid_bar_date,
        years=years_between(stats.first_bar_date, stats.last_bar_date),
        gap_days=gaps,
        failed_bars=stats.failed_bars,
        corrections_30d=inputs.corrections_30d,
        history_status=history_status(inputs),
        split_mismatch=split_mismatch(inputs, today),
        symbol_pending=symbol is not None and symbol != f"{inputs.ticker}{PROVIDER_SUFFIX}",
    )
