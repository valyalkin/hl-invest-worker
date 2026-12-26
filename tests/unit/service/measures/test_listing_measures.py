"""Golden tests for the daily listing measures (T026, research R-209, rule-files.md): the 52-week
high on split-adjusted closes, drawdown, and the typical daily traded value."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from config.edgar import PROJECT_ROOT
from model.domain.corporate_action import Split
from model.domain.market_measure import HighWindowKind, ListingMeasure
from model.domain.price_bar import PriceBar
from model.rules.market_rules import MarketRules, load_market_rules
from service.measures.listing_measures import compute_listing_measures
from tests.support.synthetic_prices import LISTING_ID, series

RULES = load_market_rules(PROJECT_ROOT / "rules")
END = date(2026, 12, 18)


def weekdays_ending(end: date, count: int) -> list[date]:
    days: list[date] = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return days[::-1]


def bar(day: date, close: str, volume: int = 1_000_000, failed: str | None = None) -> PriceBar:
    price = Decimal(close)
    return PriceBar(
        listing_id=LISTING_ID,
        trade_date=day,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=volume,
        currency="USD",
        check_failed=failed,
    )


def flat(closes: list[str], end: date = END) -> list[PriceBar]:
    return [
        bar(day, close)
        for day, close in zip(weekdays_ending(end, len(closes)), closes, strict=True)
    ]


def measures(
    bars: list[PriceBar],
    splits: list[Split] | None = None,
    *,
    truncated: bool = False,
    since: date | None = None,
    rules: MarketRules = RULES,
) -> dict[date, ListingMeasure]:
    rows = compute_listing_measures(
        bars, splits or [], rules, history_truncated=truncated, since=since
    )
    return {row.trade_date: row for row in rows}


# ------------------------------------------------------------------ 52-week high and drawdown


def test_a_flat_series_has_no_drawdown() -> None:
    rows = measures(flat(["100"] * 300))

    assert {row.drawdown for row in rows.values()} == {Decimal(0)}
    assert rows[END].high_52w == Decimal("100")


def test_the_35_percent_crash_reads_minus_0_35_at_the_trough() -> None:
    bars, splits = series("crash_35")
    rows = measures(bars, splits)

    trough = rows[date(2026, 8, 28)]
    assert trough.close == Decimal("65")
    assert trough.high_52w == Decimal("100")
    assert trough.drawdown == Decimal("-0.350000")
    assert rows[END].drawdown == Decimal("-0.100000")


def test_a_new_high_has_no_drawdown_and_is_its_own_high() -> None:
    rows = measures(flat(["100"] * 30 + ["90"] * 10 + ["120"]))

    assert rows[END].drawdown == Decimal(0)
    assert rows[END].high_52w == Decimal("120")
    assert rows[END].high_52w_date == END


@pytest.mark.parametrize(("days_back", "high"), [(364, "200"), (365, "100")])
def test_the_window_holds_364_calendar_days_back_but_not_365(days_back: int, high: str) -> None:
    # END is a Friday: 364 days back is a Friday, 365 back a Thursday, both trading days.
    peak_day = END - timedelta(days=days_back)
    bars = [bar(day, "200" if day == peak_day else "100") for day in weekdays_ending(END, 270)]
    assert any(b.trade_date == peak_day for b in bars)

    row = measures(bars)[END]

    assert row.high_52w == Decimal(high)
    assert row.drawdown == Decimal(100) / Decimal(high) - 1


def test_a_4_for_1_split_inside_the_window_is_no_drop() -> None:
    bars, splits = series("split_4_1")
    rows = measures(bars, splits)
    split_day = date(2026, 8, 3)

    # Traded prices fall to a quarter; on the split day's basis the old highs are quartered too.
    assert rows[split_day].close < Decimal("110")
    assert rows[split_day].high_52w < Decimal("110")
    assert all(row.drawdown > Decimal("-0.05") for row in rows.values())


def test_a_1_for_10_reverse_split_is_no_gain() -> None:
    bars, splits = series("reverse_1_10")
    rows = measures(bars, splits)
    split_day = date(2026, 8, 3)
    day_before = max(day for day in rows if day < split_day)

    # The old highs move onto the new basis (x10), so the jump in the traded price is no new high.
    assert rows[split_day].high_52w == rows[day_before].high_52w * 10
    assert all(row.drawdown > Decimal("-0.05") for row in rows.values())


def test_a_listing_younger_than_the_window_uses_its_high_since_listing() -> None:
    bars, splits = series("young_listing")
    rows = measures(bars, splits)

    assert len(rows) == len(bars)
    assert {row.high_window_kind for row in rows.values()} == {HighWindowKind.SINCE_LISTING}


def test_the_window_becomes_full_once_the_listing_is_364_days_old() -> None:
    bars = flat(["100"] * 300)
    first = bars[0].trade_date
    rows = measures(bars)

    assert rows[first].high_window_kind is HighWindowKind.SINCE_LISTING
    assert rows[first + timedelta(days=364)].high_window_kind is HighWindowKind.FULL


def test_no_row_is_stored_while_the_window_is_cut_by_the_history_start() -> None:
    # The listing traded before the history start: its first stored bar is not its listing day,
    # so a high "since listing" would be wrong.
    bars = flat(["100"] * 300)
    first = bars[0].trade_date
    rows = measures(bars, truncated=True)

    assert min(rows) == first + timedelta(days=364)
    assert {row.high_window_kind for row in rows.values()} == {HighWindowKind.FULL}


def test_a_failed_bar_is_skipped_and_gets_no_row() -> None:
    bars, splits = series("bad_tick")
    rows = measures(bars, splits)
    failed_day = date(2026, 10, 12)

    assert failed_day not in rows
    assert len(rows) == len(bars) - 1
    assert {row.high_52w for row in rows.values()} == {Decimal("50")}


def test_since_limits_the_rows_but_not_the_window() -> None:
    bars = flat(["200"] + ["100"] * 99)
    since = bars[-5].trade_date

    rows = measures(bars, since=since)

    assert sorted(rows) == [b.trade_date for b in bars[-5:]]
    assert rows[END].high_52w == Decimal("200")


def test_the_rows_carry_the_rules_version() -> None:
    assert measures(flat(["100"] * 3))[END].rules_version == "market-rules@1.4.0"


@pytest.mark.parametrize(
    ("close", "high", "drawdown"),
    [
        ("1", "3", "-0.666667"),
        # -0.0000005 rounds half-even to 0, not to -0.000001.
        ("7.999996", "8", "0.000000"),
        # -0.0000015 rounds half-even to -0.000002.
        ("7.999988", "8", "-0.000002"),
    ],
)
def test_drawdown_rounds_half_even_to_6_decimals(close: str, high: str, drawdown: str) -> None:
    rows = measures(flat([high, close]))

    assert rows[END].drawdown == Decimal(drawdown)


# ------------------------------------------------------------------ typical daily traded value


def traded(volumes: list[int], close: str = "10") -> list[PriceBar]:
    return [
        bar(day, close, volume)
        for day, volume in zip(weekdays_ending(END, len(volumes)), volumes, strict=True)
    ]


def test_fewer_than_21_bars_have_no_typical_traded_value() -> None:
    rows = measures(traded([1_000] * 20))

    assert rows[END].adtv_usd is None


def test_the_typical_traded_value_is_the_median_of_an_odd_count() -> None:
    volumes = [100 * (i + 1) for i in range(21)]  # median volume 1,100

    assert measures(traded(volumes))[END].adtv_usd == Decimal("11000.00")


def test_the_typical_traded_value_averages_the_middle_pair_of_an_even_count() -> None:
    volumes = [100 * (i + 1) for i in range(22)]  # middle pair 1,100 and 1,200

    assert measures(traded(volumes))[END].adtv_usd == Decimal("11500.00")


def test_one_block_trade_does_not_move_the_typical_traded_value() -> None:
    volumes = [1_000] * 62 + [10_000_000]

    assert measures(traded(volumes))[END].adtv_usd == Decimal("10000.00")


def test_the_typical_traded_value_uses_only_the_last_63_valid_bars() -> None:
    # 40 old days at volume 9,000 then 63 at 1,000: the old days are out of the window.
    volumes = [9_000] * 40 + [1_000] * 63

    assert measures(traded(volumes))[END].adtv_usd == Decimal("10000.00")


def test_the_typical_traded_value_skips_failed_bars() -> None:
    days = weekdays_ending(END, 22)
    bars = [bar(day, "10", 1_000) for day in days[:-1]] + [
        bar(days[-1], "10", 50_000, "max_daily_move")
    ]
    bars.insert(0, bar(days[0] - timedelta(days=3), "10", 1_000))

    row = measures(bars)[days[-2]]

    assert row.adtv_usd == Decimal("10000.00")
    assert days[-1] not in measures(bars)


def test_the_thin_series_is_below_the_10_million_threshold() -> None:
    bars, splits = series("thin")

    assert measures(bars, splits)[END].adtv_usd == Decimal("6000000.00")
