"""The trading calendar (T028, research R-204, R-208): which days to read in bulk, and which days
count as trading days."""

from datetime import date, timedelta

import pytest

from config.edgar import PROJECT_ROOT
from model.rules.market_rules import load_market_rules
from service.prices.calendar import (
    is_trading_day,
    missed_weekdays,
    plan_bulk_dates,
    trading_days_from_reference,
)
from tests.support.synthetic_prices import series

RULES = load_market_rules(PROJECT_ROOT / "rules")

# December 2026: Thursday 24th is a trading day, Friday 25th a holiday.
MON_14, TUE_15, WED_16, THU_17, FRI_18 = (date(2026, 12, d) for d in range(14, 19))
MON_21, TUE_22, WED_23, THU_24, FRI_25 = (date(2026, 12, d) for d in range(21, 26))
MON_28 = date(2026, 12, 28)
KNOWN = [MON_14, TUE_15, WED_16, THU_17, FRI_18, MON_21, TUE_22, WED_23, THU_24]


def test_the_reference_symbols_bars_give_the_past_trading_days() -> None:
    bars, _ = series("halted")

    days = trading_days_from_reference(bars)

    assert days == sorted({b.trade_date for b in bars})
    assert date(2026, 8, 3) not in days  # a day the reference symbol has no bar for


@pytest.mark.parametrize(
    ("rows", "trading"), [(1_000, True), (49_270, True), (999, False), (0, False)]
)
def test_a_bulk_day_with_fewer_than_min_bulk_rows_is_not_a_trading_day(
    rows: int,
    trading: bool,  # noqa: FBT001 - a parametrized case
) -> None:
    assert is_trading_day(rows, RULES) is trading


def test_missed_weekdays_skip_the_weekend() -> None:
    assert missed_weekdays(FRI_18, TUE_22) == (MON_21, TUE_22)


def test_nothing_is_missed_when_the_calendar_is_current() -> None:
    assert missed_weekdays(TUE_22, TUE_22) == ()


def test_a_normal_day_reads_the_new_day_and_the_four_before_it() -> None:
    known = [day for day in KNOWN if day <= MON_21]

    plan = plan_bulk_dates(known, TUE_22, RULES)

    assert plan.dates == (WED_16, THU_17, FRI_18, MON_21, TUE_22)
    assert plan.new_dates == (TUE_22,)
    assert not plan.overflow


def test_the_trailing_days_skip_a_holiday_the_calendar_knows() -> None:
    # Thanksgiving, Thursday 26 November 2026, is not in the calendar.
    known = [date(2026, 11, d) for d in (20, 23, 24, 25, 27)]

    plan = plan_bulk_dates(known, date(2026, 11, 30), RULES)

    assert date(2026, 11, 26) not in plan.dates
    assert plan.dates == tuple(date(2026, 11, d) for d in (23, 24, 25, 27, 30))


def test_missed_days_after_a_gap_are_all_read_with_no_trailing_days_beyond_the_window() -> None:
    known = [MON_14, TUE_15]

    plan = plan_bulk_dates(known, TUE_22, RULES)

    assert plan.new_dates == (WED_16, THU_17, FRI_18, MON_21, TUE_22)
    assert plan.dates == plan.new_dates


def test_a_future_holiday_is_read_and_left_to_the_row_count() -> None:
    # The calendar cannot know Friday 25th is a holiday until its bulk file comes back nearly empty.
    plan = plan_bulk_dates(KNOWN, MON_28, RULES)

    assert plan.new_dates == (FRI_25, MON_28)


def test_more_missed_days_than_the_catch_up_limit_overflow() -> None:
    known = [date(2026, 11, 2)]
    through = known[0] + timedelta(days=35)  # 25 weekdays missed, over the 20-day limit

    plan = plan_bulk_dates(known, through, RULES)

    assert plan.overflow
    assert plan.dates == ()
    assert plan.new_dates == ()


def test_a_plan_needs_a_calendar() -> None:
    with pytest.raises(ValueError, match="calendar"):
        plan_bulk_dates([], TUE_22, RULES)


def test_days_after_through_are_ignored() -> None:
    plan = plan_bulk_dates(KNOWN, MON_21, RULES)

    assert plan.dates == (TUE_15, WED_16, THU_17, FRI_18, MON_21)
    assert plan.new_dates == ()
