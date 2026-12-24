"""Golden tests for price coverage per listing (003 task T105, research R-208)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

import pytest

from model.domain.price_bar import PriceBar
from model.domain.price_coverage import BarStats, CoverageInputs, HistoryStatus
from service.prices.coverage import (
    add_months,
    bar_stats,
    compute,
    trading_days_between,
    years_between,
)
from tests.support.synthetic_prices import LISTING_ID, series

TODAY = date(2026, 12, 23)
LOADED_AT = datetime(2026, 12, 20, tzinfo=UTC)


def weekdays(first: date, last: date) -> list[date]:
    """The synthetic series' calendar: weekdays, no holidays (fixtures README)."""
    days = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return [day for day in days if day.weekday() < 5]


def inputs_for(
    bars: list[PriceBar],
    calendar: list[date],
    **overrides: object,
) -> CoverageInputs:
    values: dict[str, object] = {
        "listing_id": LISTING_ID,
        "ticker": "SYN",
        "provider_symbol": "SYN.US",
        "history_loaded_at": LOADED_AT,
        "stats": bar_stats(bars, set(calendar)),
    }
    return CoverageInputs.model_validate(values | overrides)


def test_halted_counts_its_ten_missing_trading_days_as_gaps() -> None:
    bars, _ = series("halted")
    calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)

    coverage = compute(inputs_for(bars, calendar), calendar, TODAY)

    assert coverage.gap_days == 10
    assert coverage.failed_bars == 0
    assert coverage.first_bar_date == date(2025, 10, 27)
    assert coverage.last_bar_date == coverage.last_valid_bar_date == date(2026, 12, 18)


def test_weekends_and_holidays_are_not_gaps() -> None:
    bars, _ = series("crash_35")
    calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)
    # A holiday: no bar and not a trading day.
    holiday = calendar[100]
    kept = [bar for bar in bars if bar.trade_date != holiday]
    calendar = [day for day in calendar if day != holiday]

    assert compute(inputs_for(kept, calendar), calendar, TODAY).gap_days == 0


def test_bad_tick_has_one_failed_bar_and_keeps_its_last_valid_date() -> None:
    bars, _ = series("bad_tick")
    calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)

    coverage = compute(inputs_for(bars, calendar), calendar, TODAY)

    assert coverage.failed_bars == 1
    assert coverage.gap_days == 0
    assert coverage.last_valid_bar_date == bars[-1].trade_date


def test_the_last_valid_bar_is_before_a_failed_last_bar() -> None:
    bars, _ = series("crash_35")
    bars[-1] = bars[-1].model_copy(update={"check_failed": "max_daily_move"})

    stats = bar_stats(bars, set(weekdays(bars[0].trade_date, bars[-1].trade_date)))

    assert stats.last_bar_date == bars[-1].trade_date
    assert stats.last_valid_bar_date == bars[-2].trade_date


def test_corrections_pass_through() -> None:
    bars, _ = series("correction")
    calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)

    coverage = compute(inputs_for(bars, calendar, corrections_30d=1), calendar, TODAY)

    assert coverage.corrections_30d == 1


@pytest.mark.parametrize(
    ("first", "last", "years"),
    [
        (date(2007, 1, 3), date(2026, 12, 18), Decimal("20.0")),
        (date(2026, 8, 20), date(2026, 12, 18), Decimal("0.3")),
        (date(2025, 12, 18), date(2026, 12, 18), Decimal("1.0")),
        (None, None, Decimal("0.0")),
    ],
)
def test_years_to_one_decimal(first: date | None, last: date | None, years: Decimal) -> None:
    assert years_between(first, last) == years


def test_no_bars_means_no_gaps_and_no_dates() -> None:
    coverage = compute(inputs_for([], [], history_loaded_at=None), [], TODAY)

    assert coverage.gap_days == 0
    assert coverage.first_bar_date is None
    assert coverage.years == Decimal("0.0")
    assert coverage.history_status is HistoryStatus.LOADING


@pytest.mark.parametrize(
    ("symbol", "loaded", "status"),
    [
        ("SYN.US", LOADED_AT, HistoryStatus.LOADED),
        ("SYN.US", None, HistoryStatus.LOADING),
        (None, None, HistoryStatus.NOT_IN_PRICE_PROVIDER),
        (None, LOADED_AT, HistoryStatus.NOT_IN_PRICE_PROVIDER),
    ],
)
def test_history_status(symbol: str | None, loaded: datetime | None, status: HistoryStatus) -> None:
    inputs = inputs_for([], [], provider_symbol=symbol, history_loaded_at=loaded)

    assert compute(inputs, [], TODAY).history_status is status


@pytest.mark.parametrize(
    ("ticker", "symbol", "pending"),
    [("META", "META.US", False), ("META", "FB.US", True), ("META", None, False)],
)
def test_symbol_pending_after_a_ticker_change(
    ticker: str, symbol: str | None, *, pending: bool
) -> None:
    inputs = inputs_for([], [], ticker=ticker, provider_symbol=symbol)

    assert compute(inputs, [], TODAY).symbol_pending is pending


class TestSplitMismatch:
    SPLIT = date(2026, 8, 3)  # split_4_1.json

    def coverage_with(self, facts: tuple[date, ...], **overrides: object) -> bool:
        bars, splits = series("split_4_1")
        calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)
        values: dict[str, object] = {
            "splits": tuple((s.effective_date, s.ratio) for s in splits),
            "split_fact_dates": facts,
        }
        inputs = inputs_for(bars, calendar, **(values | overrides))
        return compute(inputs, calendar, TODAY).split_mismatch

    def test_a_split_matched_by_a_split_change_is_fine(self) -> None:
        assert self.coverage_with((date(2027, 2, 15),)) is False

    def test_a_recent_split_waits_for_its_fifteen_months(self) -> None:
        assert self.coverage_with(()) is False

    def test_a_split_without_a_change_after_fifteen_months_is_a_mismatch(self) -> None:
        bars, splits = series("split_4_1")
        calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)
        inputs = inputs_for(
            bars, calendar, splits=tuple((s.effective_date, s.ratio) for s in splits)
        )

        assert compute(inputs, calendar, date(2027, 11, 3)).split_mismatch is True
        assert compute(inputs, calendar, date(2027, 11, 2)).split_mismatch is False

    def test_a_change_too_late_does_not_match(self) -> None:
        bars, splits = series("split_4_1")
        calendar = weekdays(bars[0].trade_date, bars[-1].trade_date)
        inputs = inputs_for(
            bars,
            calendar,
            splits=tuple((s.effective_date, s.ratio) for s in splits),
            split_fact_dates=(date(2027, 11, 4),),
        )

        assert compute(inputs, calendar, date(2027, 12, 1)).split_mismatch is True

    def test_a_split_change_without_a_provider_split_is_a_mismatch(self) -> None:
        assert self.coverage_with((date(2026, 11, 2),), splits=()) is True

    def test_facts_before_the_first_bar_are_not_compared(self) -> None:
        assert self.coverage_with((date(2010, 5, 1),), splits=()) is False

    def test_multi_class_companies_are_not_compared(self) -> None:
        assert self.coverage_with((date(2026, 11, 2),), splits=(), single_listing=False) is False

    def test_a_listing_without_bars_is_not_compared(self) -> None:
        inputs = inputs_for([], [], splits=((self.SPLIT, Fraction(4)),), split_fact_dates=())

        assert compute(inputs, [], date(2030, 1, 1)).split_mismatch is False


def test_trading_days_between_includes_both_ends() -> None:
    calendar = weekdays(date(2026, 12, 14), date(2026, 12, 18))

    assert trading_days_between(calendar, date(2026, 12, 14), date(2026, 12, 18)) == 5
    assert trading_days_between(calendar, date(2026, 12, 13), date(2026, 12, 13)) == 0


@pytest.mark.parametrize(
    ("day", "months", "moved"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
        (date(2026, 8, 3), 15, date(2027, 11, 3)),
        (date(2027, 2, 15), -15, date(2025, 11, 15)),
    ],
)
def test_add_months_clamps_to_the_month_end(day: date, months: int, moved: date) -> None:
    assert add_months(day, months) == moved


def test_stats_of_a_listing_on_another_id() -> None:
    bars, _ = series("crash_35", uuid4())
    assert bar_stats(bars, set()).bars_on_trading_days == 0
    assert BarStats().failed_bars == 0
