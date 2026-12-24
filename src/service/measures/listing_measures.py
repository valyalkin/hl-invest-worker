"""Daily listing measures (003 research R-209, FR-007, FR-009). Pure: bars and splits in, rows out.

For each trading day t with a valid bar:
- `high_52w`: the highest split-adjusted close (on t's basis) over valid bars dated in
  [t - drawdown_window_days, t], and its date (the latest, on a tie);
- `drawdown` = close / high_52w - 1, exact, then rounded half-even to 6 decimals;
- `high_window_kind`: SINCE_LISTING while the listing is younger than the window;
- `adtv_usd`: the median close x volume of the last `adtv_window_trading_days` valid bars,
  rounded half-even to cents; None with fewer than `adtv_min_bars`.

A failed bar (R-207) gets no row and is not in any window: the previous valid close carries.
When the stored history was cut by `history_start` (the listing traded before it), no row is
made until the window lies wholly inside the stored history, so nothing is mislabelled.
"""

import statistics
from collections import deque
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from model.domain.corporate_action import Split
from model.domain.market_measure import HighWindowKind, ListingMeasure
from model.domain.price_bar import PriceBar
from model.domain.split_factor import factor
from model.rules.market_rules import MarketRules

DRAWDOWN_PLACES = 6
CENT_PLACES = 2


def round_half_even(value: Fraction, places: int) -> Decimal:
    """Exact: a Fraction rounded half-even to `places` decimals (Python rounds Fractions so)."""
    return Decimal(round(value * 10**places)).scaleb(-places)


def compute_listing_measures(
    bars: Sequence[PriceBar],
    splits: Sequence[Split],
    rules: MarketRules,
    *,
    history_truncated: bool,
    since: date | None = None,
    first_bar_date: date | None = None,
) -> list[ListingMeasure]:
    """Rows for every valid bar dated on or after `since` (all when None). Earlier bars are still
    read, so the windows are complete. `first_bar_date` is the listing's first stored bar, when
    `bars` starts later (a daily run reads only the last window of history)."""
    ordered = sorted(bars, key=lambda b: b.trade_date)
    if not ordered:
        return []
    first_day = first_bar_date or ordered[0].trade_date
    window = timedelta(days=rules.drawdown_window_days)
    basis = ordered[-1].trade_date

    highs: deque[tuple[PriceBar, Fraction]] = deque()  # adjusted closes on `basis`, decreasing
    traded: deque[Decimal] = deque(maxlen=rules.adtv_window_trading_days)
    rows: list[ListingMeasure] = []

    for current in ordered:
        if not current.is_valid:
            continue
        t = current.trade_date
        on_basis = Fraction(current.close) / factor(splits, t, basis)
        while highs and highs[-1][1] <= on_basis:
            highs.pop()
        highs.append((current, on_basis))
        while highs[0][0].trade_date < t - window:
            highs.popleft()
        traded.append(current.traded_value)

        young = t - first_day < window
        if (since is not None and t < since) or (young and history_truncated):
            continue

        peak = highs[0][0]
        high = Fraction(peak.close) / factor(splits, peak.trade_date, t)
        rows.append(
            ListingMeasure(
                listing_id=current.listing_id,
                trade_date=t,
                close=current.close,
                high_52w=round_half_even(high, DRAWDOWN_PLACES),
                high_52w_date=peak.trade_date,
                drawdown=round_half_even(Fraction(current.close) / high - 1, DRAWDOWN_PLACES),
                high_window_kind=HighWindowKind.SINCE_LISTING if young else HighWindowKind.FULL,
                adtv_usd=_typical_traded_value(traded, rules),
                rules_version=rules.versioned_name,
            )
        )
    return rows


def _typical_traded_value(traded: deque[Decimal], rules: MarketRules) -> Decimal | None:
    if len(traded) < rules.adtv_min_bars:
        return None
    return round_half_even(Fraction(statistics.median(traded)), CENT_PLACES)
