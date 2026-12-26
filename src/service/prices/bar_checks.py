"""Bar checks (003 research R-207, FR-005). Pure: one bar in, the first failed check out.

A failing bar is still stored, with `check_failed` set; it is left out of measures and charts.

`max_daily_move` flags a one-day spike, not a move: a close more than `limit` away from the
last valid close fails only when the next close returns to within `limit` of that close and
is nearer to it than to the spike (by ratio, so up and down count the same). A lasting move
(a crash, a squeeze) is real and passes, so it becomes the close the next bar is measured
against. The latest bar has no next
bar yet: it passes until the next day's bar arrives and the series is checked again
(`recheck_bars`). A spike lasting two days or more is not caught.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from model.domain.corporate_action import Split
from model.domain.price_bar import PriceBar
from model.domain.split_factor import factor
from model.rules.market_rules import BarCheck, CheckName, MarketRules


@dataclass(frozen=True)
class _Neighbours:
    # The last valid close before the bar and the next bar's close, both on the bar's split
    # basis; None when there is none.
    previous: Fraction | None
    following: Fraction | None


def first_failed_check(
    bar: PriceBar,
    previous_close: Decimal | None,
    rules: MarketRules,
    *,
    split_factor: Fraction = Fraction(1),
    next_close: Decimal | None = None,
    next_split_factor: Fraction = Fraction(1),
) -> CheckName | None:
    """The first check, in rule order, that `bar` fails; None when it passes all.

    `previous_close` is the listing's last valid close before `bar`, as traded (None for its
    first bar), and `split_factor` the splits effective in (that day, bar's day]. `next_close`
    is the next bar's close, as traded (None for the latest bar), and `next_split_factor` the
    splits effective in (bar's day, that day]. Moves are measured on bar's basis, so a split
    day is no move.
    """
    neighbours = _Neighbours(
        previous=None if previous_close is None else Fraction(previous_close) / split_factor,
        following=None if next_close is None else Fraction(next_close) * next_split_factor,
    )
    for check in rules.checks:
        if not _CHECKS[check.name](bar, neighbours, check):
            return check.name
    return None


def _positive_prices(bar: PriceBar, _neighbours: _Neighbours, _check: BarCheck) -> bool:
    return min(bar.open, bar.high, bar.low, bar.close) > 0


def _high_low_order(bar: PriceBar, _neighbours: _Neighbours, _check: BarCheck) -> bool:
    return bar.high >= bar.low


def _close_in_range(bar: PriceBar, _neighbours: _Neighbours, check: BarCheck) -> bool:
    tolerance = check.tolerance or Decimal(0)
    return bar.low * (1 - tolerance) <= bar.close <= bar.high * (1 + tolerance)


def _volume_non_negative(bar: PriceBar, _neighbours: _Neighbours, _check: BarCheck) -> bool:
    return bar.volume >= 0


def _max_daily_move(bar: PriceBar, neighbours: _Neighbours, check: BarCheck) -> bool:
    previous, following = neighbours.previous, neighbours.following
    if previous is None or previous <= 0 or following is None or check.limit is None:
        return True
    limit = Fraction(check.limit)
    close = Fraction(bar.close)
    if close <= 0:
        return True

    if following <= 0 or abs(close / previous - 1) <= limit:
        return True
    returned = abs(following / previous - 1) <= limit
    return not (returned and _ratio(following, previous) < _ratio(following, close))


def _ratio(a: Fraction, b: Fraction) -> Fraction:
    """How far apart two prices are, the same up or down: 50 and 90 are 1.8 apart either way."""
    return max(a / b, b / a)


_CHECKS: dict[CheckName, Callable[[PriceBar, _Neighbours, BarCheck], bool]] = {
    CheckName.POSITIVE_PRICES: _positive_prices,
    CheckName.HIGH_LOW_ORDER: _high_low_order,
    CheckName.CLOSE_IN_RANGE: _close_in_range,
    CheckName.VOLUME_NON_NEGATIVE: _volume_non_negative,
    CheckName.MAX_DAILY_MOVE: _max_daily_move,
}


def check_series(
    bars: Sequence[PriceBar],
    splits: Sequence[Split],
    rules: MarketRules,
    previous: PriceBar | None = None,
) -> list[PriceBar]:
    """Checks one listing's bars in date order, each against the last valid close before it
    (`previous` for the first) and the bar after it. Returns the bars with `check_failed` set."""
    ordered = sorted(bars, key=lambda b: b.trade_date)
    checked: list[PriceBar] = []
    for index, bar in enumerate(ordered):
        following = ordered[index + 1] if index + 1 < len(ordered) else None
        failed = first_failed_check(
            bar,
            None if previous is None else previous.close,
            rules,
            split_factor=(
                Fraction(1)
                if previous is None
                else factor(splits, previous.trade_date, bar.trade_date)
            ),
            next_close=None if following is None else following.close,
            next_split_factor=(
                Fraction(1)
                if following is None
                else factor(splits, bar.trade_date, following.trade_date)
            ),
        )
        result = bar.model_copy(update={"check_failed": None if failed is None else str(failed)})
        checked.append(result)
        if failed is None:
            previous = result
    return checked
