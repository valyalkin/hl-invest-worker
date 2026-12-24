"""The US trading calendar and the bulk days a run reads (003 research R-204, R-206, R-208). Pure.

`trading_days` is filled from the reference symbol's history at first load, then by every bulk
day that returns at least `min_bulk_rows` rows. A run reads, by bulk download:
- every weekday after the last known trading day, up to `through` (the missed days; a holiday
  among them is read once and then left out by its row count), and
- enough of the latest known trading days that `correction_window_days` days are re-read in all
  (R-206), so a normal day reads the new day and the 4 before it: 5 x 100 calls.
More than `bulk_catch_up_max_days` missed days overflow: the listings reload per listing instead.
"""

from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict

from model.domain.price_bar import PriceBar
from model.rules.market_rules import MarketRules

SATURDAY = 5


class BulkPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    # Every date to read prices for, oldest first.
    dates: tuple[date, ...]
    # The dates after the last known trading day: their splits and dividends are read too.
    new_dates: tuple[date, ...]
    # Too many missed days for bulk catch-up.
    overflow: bool = False


def trading_days_from_reference(bars: Iterable[PriceBar]) -> list[date]:
    """The reference symbol trades every US trading day, so its bar dates are the calendar."""
    return sorted({bar.trade_date for bar in bars})


def is_trading_day(bulk_rows: int, rules: MarketRules) -> bool:
    """A holiday's bulk file holds a handful of OTC rows, not the market."""
    return bulk_rows >= rules.min_bulk_rows


def missed_weekdays(last_known: date, through: date) -> tuple[date, ...]:
    """Weekdays in (last_known, through]."""
    days: list[date] = []
    day = last_known + timedelta(days=1)
    while day <= through:
        if day.weekday() < SATURDAY:
            days.append(day)
        day += timedelta(days=1)
    return tuple(days)


def plan_bulk_dates(trading_days: Sequence[date], through: date, rules: MarketRules) -> BulkPlan:
    known = sorted(day for day in trading_days if day <= through)
    if not known:
        raise ValueError("the trading calendar is empty: load the reference symbol first")
    missed = missed_weekdays(known[-1], through)
    if len(missed) > rules.bulk_catch_up_max_days:
        return BulkPlan(dates=(), new_dates=(), overflow=True)
    trailing_count = max(rules.correction_window_days - len(missed), 0)
    trailing = tuple(known[-trailing_count:]) if trailing_count else ()
    return BulkPlan(dates=trailing + missed, new_dates=missed)
