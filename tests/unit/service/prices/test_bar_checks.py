"""Golden tests for the bar checks (T027, research R-207): one passing and one failing case each,
in the order the rules file runs them."""

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from config.edgar import PROJECT_ROOT
from model.domain.price_bar import PriceBar
from model.rules.market_rules import CheckName, load_market_rules
from service.prices.bar_checks import first_failed_check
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


def test_an_80_percent_tick_fails_max_daily_move() -> None:
    tick = bar(open_="90", high="90", low="90", close="90")

    assert first_failed_check(tick, Decimal("50"), RULES) is CheckName.MAX_DAILY_MOVE


def test_a_50_percent_move_is_the_limit_and_passes() -> None:
    move = bar(open_="150", high="150", low="150", close="150")

    assert first_failed_check(move, Decimal("100"), RULES) is None


def test_a_quarter_price_on_a_4_for_1_split_day_passes_after_adjustment() -> None:
    after_split = bar(open_="100", high="101", low="99", close="100")

    assert first_failed_check(after_split, Decimal("400"), RULES) is CheckName.MAX_DAILY_MOVE
    assert first_failed_check(after_split, Decimal("400"), RULES, split_factor=Fraction(4)) is None


def test_the_first_failing_check_in_rule_order_is_named() -> None:
    # Fails positive_prices and volume_non_negative: positive_prices runs first.
    assert first_failed_check(bar(low="0", volume=-1), None, RULES) is CheckName.POSITIVE_PRICES


def test_the_bad_tick_series_fails_only_on_its_tick() -> None:
    bars, _ = series("bad_tick")
    failed = []
    previous: Decimal | None = None
    for current in bars:
        clean = current.model_copy(update={"check_failed": None})
        result = first_failed_check(clean, previous, RULES)
        if result is None:
            previous = current.close
        else:
            failed.append((current.trade_date, result))

    assert failed == [(date(2026, 10, 12), CheckName.MAX_DAILY_MOVE)]
