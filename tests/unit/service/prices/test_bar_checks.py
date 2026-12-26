"""Golden tests for the bar checks (T027, research R-207): one passing and one failing case each,
in the order the rules file runs them. `max_daily_move` flags a one-day spike, never a lasting
move."""

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from config.edgar import PROJECT_ROOT
from model.domain.price_bar import PriceBar
from model.rules.market_rules import CheckName, load_market_rules
from service.prices.bar_checks import check_series, first_failed_check
from tests.support.synthetic_prices import LISTING_ID, series

RULES = load_market_rules(PROJECT_ROOT / "rules")


def bar(
    open_: str = "100", high: str = "102", low: str = "98", close: str = "101", volume: int = 1_000
) -> PriceBar:
    return PriceBar(
        listing_id=LISTING_ID,
        trade_date=date(2026, 12, 18),
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=volume,
        currency="USD",
    )


def test_a_normal_bar_passes_every_check() -> None:
    assert first_failed_check(bar(), Decimal("100"), RULES) is None


def test_a_first_bar_without_a_previous_close_skips_the_move_check() -> None:
    assert first_failed_check(bar(close="101"), None, RULES) is None


@pytest.mark.parametrize(
    "prices",
    [
        ("0", "102", "98", "101"),
        ("100", "0", "98", "101"),
        ("100", "102", "0", "101"),
        ("100", "102", "98", "0"),
    ],
    ids=["open", "high", "low", "close"],
)
def test_a_zero_price_fails_positive_prices(prices: tuple[str, str, str, str]) -> None:
    open_, high, low, close = prices

    assert first_failed_check(bar(open_, high, low, close), Decimal("100"), RULES) is (
        CheckName.POSITIVE_PRICES
    )


def test_high_below_low_fails_high_low_order() -> None:
    assert first_failed_check(bar(high="97", low="98", close="97"), None, RULES) is (
        CheckName.HIGH_LOW_ORDER
    )


def test_high_equal_to_low_passes_high_low_order() -> None:
    assert first_failed_check(bar(open_="98", high="98", low="98", close="98"), None, RULES) is None


@pytest.mark.parametrize(
    ("close", "failed"),
    [
        ("102.51", None),  # 0.5% above the high is provider rounding
        ("97.51", None),  # 0.5% below the low
        ("102.52", CheckName.CLOSE_IN_RANGE),
        ("97.50", CheckName.CLOSE_IN_RANGE),
    ],
)
def test_close_in_range_allows_half_a_percent(close: str, failed: CheckName | None) -> None:
    assert first_failed_check(bar(close=close), None, RULES) is failed


def test_a_negative_volume_fails_volume_non_negative() -> None:
    assert first_failed_check(bar(volume=-1), None, RULES) is CheckName.VOLUME_NON_NEGATIVE


def test_a_zero_volume_passes() -> None:
    assert first_failed_check(bar(volume=0), None, RULES) is None


def flat(close: str) -> PriceBar:
    return bar(open_=close, high=close, low=close, close=close)


def test_an_80_percent_tick_that_reverses_the_next_day_fails_max_daily_move() -> None:
    assert first_failed_check(flat("90"), Decimal("50"), RULES, next_close=Decimal("50")) is (
        CheckName.MAX_DAILY_MOVE
    )


def test_an_80_percent_tick_without_a_next_bar_passes_until_the_next_bar_arrives() -> None:
    assert first_failed_check(flat("90"), Decimal("50"), RULES) is None


def test_a_lasting_crash_passes_max_daily_move() -> None:
    # AIG, 12 -> 15 Sep 2008: -61% in a day, and the next close stays down (3.75).
    crash = flat("4.76")

    assert first_failed_check(crash, Decimal("12.14"), RULES, next_close=Decimal("3.75")) is None


def test_a_big_move_followed_by_a_partial_return_passes() -> None:
    # 100 -> 160 -> 140: the next close is near the spike, so the move held.
    assert first_failed_check(flat("160"), Decimal("100"), RULES, next_close=Decimal("140")) is (
        None
    )


def test_a_50_percent_move_is_the_limit_and_passes() -> None:
    assert first_failed_check(flat("150"), Decimal("100"), RULES, next_close=Decimal("100")) is (
        None
    )


def test_a_quarter_price_on_a_4_for_1_split_day_passes_after_adjustment() -> None:
    after_split = bar(open_="100", high="101", low="99", close="100")

    assert (
        first_failed_check(after_split, Decimal("400"), RULES, next_close=Decimal("400"))
        is CheckName.MAX_DAILY_MOVE
    )
    assert (
        first_failed_check(
            after_split,
            Decimal("400"),
            RULES,
            split_factor=Fraction(4),
            next_close=Decimal("101"),
        )
        is None
    )


def test_a_split_the_day_after_is_no_return() -> None:
    # 100, then 100 the next day after a 1:4 reverse split (400 as traded): on today's basis
    # the next close is 100, so today's 100 is no spike against a previous close of 100.
    assert (
        first_failed_check(
            flat("100"),
            Decimal("100"),
            RULES,
            next_close=Decimal("400"),
            next_split_factor=Fraction(1, 4),
        )
        is None
    )


def test_the_first_failing_check_in_rule_order_is_named() -> None:
    # Fails positive_prices and volume_non_negative: positive_prices runs first.
    assert first_failed_check(bar(low="0", volume=-1), None, RULES) is CheckName.POSITIVE_PRICES


def test_the_bad_tick_series_fails_only_on_its_tick() -> None:
    bars, splits = series("bad_tick")
    clean = [b.model_copy(update={"check_failed": None}) for b in bars]

    failed = [
        (b.trade_date, b.check_failed) for b in check_series(clean, splits, RULES) if b.check_failed
    ]

    assert failed == [(date(2026, 10, 12), CheckName.MAX_DAILY_MOVE)]


def test_a_crash_in_a_series_rejects_nothing_after_it() -> None:
    # The cascade this rule replaces: every close after a real crash was measured against the
    # close before it and failed, for years.
    closes = ["17.50", "17.55", "12.14", "4.76", "3.75", "2.05", "2.69", "3.85", "4.72"]
    days = [date(2008, 9, d) for d in (10, 11, 12, 15, 16, 17, 18, 19, 22)]
    history = [
        flat(c).model_copy(update={"trade_date": d}) for c, d in zip(closes, days, strict=True)
    ]

    assert [b.check_failed for b in check_series(history, [], RULES)] == [None] * len(closes)


def test_the_last_bar_of_a_series_is_checked_without_a_next_bar() -> None:
    days = [date(2026, 12, d) for d in (16, 17, 18)]
    history = [
        flat(c).model_copy(update={"trade_date": d})
        for c, d in zip(["50", "50", "90"], days, strict=True)
    ]

    assert [b.check_failed for b in check_series(history, [], RULES)] == [None, None, None]


def test_a_series_continues_from_the_previous_valid_bar() -> None:
    before = flat("50").model_copy(update={"trade_date": date(2026, 12, 15)})
    days = [date(2026, 12, d) for d in (16, 17)]
    history = [
        flat(c).model_copy(update={"trade_date": d})
        for c, d in zip(["90", "50"], days, strict=True)
    ]

    assert [b.check_failed for b in check_series(history, [], RULES, before)] == [
        CheckName.MAX_DAILY_MOVE,
        None,
    ]
