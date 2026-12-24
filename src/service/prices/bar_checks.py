"""Bar checks (003 research R-207, FR-005). Pure: one bar in, the first failed check out.

A failing bar is still stored, with `check_failed` set; it is left out of measures and charts.
"""

from collections.abc import Callable, Sequence
from decimal import Decimal
from fractions import Fraction

from model.domain.corporate_action import Split
from model.domain.price_bar import PriceBar
from model.domain.split_factor import factor
from model.rules.market_rules import BarCheck, CheckName, MarketRules


def first_failed_check(
    bar: PriceBar,
    previous_close: Decimal | None,
    rules: MarketRules,
    *,
    split_factor: Fraction = Fraction(1),
) -> CheckName | None:
    """The first check, in rule order, that `bar` fails; None when it passes all.

    `previous_close` is the listing's last valid close before `bar`, as traded (None for its
    first bar), and `split_factor` the splits effective in (that day, bar's day]: the move is
    measured on bar's basis, so a split day is no move.
    """
    previous = None if previous_close is None else Fraction(previous_close) / split_factor
    for check in rules.checks:
        if not _CHECKS[check.name](bar, previous, check):
            return check.name
    return None


def _positive_prices(bar: PriceBar, _previous: Fraction | None, _check: BarCheck) -> bool:
    return min(bar.open, bar.high, bar.low, bar.close) > 0


def _high_low_order(bar: PriceBar, _previous: Fraction | None, _check: BarCheck) -> bool:
    return bar.high >= bar.low


def _close_in_range(bar: PriceBar, _previous: Fraction | None, check: BarCheck) -> bool:
    tolerance = check.tolerance or Decimal(0)
    return bar.low * (1 - tolerance) <= bar.close <= bar.high * (1 + tolerance)


def _volume_non_negative(bar: PriceBar, _previous: Fraction | None, _check: BarCheck) -> bool:
    return bar.volume >= 0


def _max_daily_move(bar: PriceBar, previous: Fraction | None, check: BarCheck) -> bool:
    if previous is None or previous <= 0 or check.limit is None:
        return True
    return abs(Fraction(bar.close) / previous - 1) <= Fraction(check.limit)


_CHECKS: dict[CheckName, Callable[[PriceBar, Fraction | None, BarCheck], bool]] = {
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
    (`previous` for the first). Returns the bars with `check_failed` set."""
    checked: list[PriceBar] = []
    for bar in sorted(bars, key=lambda b: b.trade_date):
        moved = (
            Fraction(1) if previous is None else factor(splits, previous.trade_date, bar.trade_date)
        )
        failed = first_failed_check(
            bar,
            None if previous is None else previous.close,
            rules,
            split_factor=moved,
        )
        result = bar.model_copy(update={"check_failed": None if failed is None else str(failed)})
        checked.append(result)
        if failed is None:
            previous = result
    return checked
