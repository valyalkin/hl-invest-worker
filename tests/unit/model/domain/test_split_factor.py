"""Golden tests for the split factor (T025, research R-202, R-212, rule-files.md "Split factors").

factor(splits, t, D) = product of numerator/denominator over splits with t < effective_date <= D,
as an exact Fraction. An adjusted price is price / factor; an adjusted share count is
shares x factor.
"""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

import pytest
from pydantic import ValidationError

from model.domain.corporate_action import Split
from model.domain.price_bar import PriceBar
from model.domain.split_factor import adjust_price, adjust_shares, factor

LISTING = uuid4()
T = date(2020, 8, 28)
D = date(2026, 12, 18)


def split(day: date, numerator: int, denominator: int = 1) -> Split:
    return Split(
        listing_id=LISTING, effective_date=day, numerator=numerator, denominator=denominator
    )


def test_no_split_is_one() -> None:
    assert factor([], T, D) == 1


def test_a_four_for_one_split_between_t_and_d_is_four() -> None:
    assert factor([split(date(2020, 8, 31), 4)], T, D) == 4


def test_a_split_on_t_is_excluded_and_a_split_on_d_is_included() -> None:
    on_t = split(T, 4)
    on_d = split(D, 3)

    assert factor([on_t], T, D) == 1
    assert factor([on_d], T, D) == 3


def test_a_split_outside_the_window_is_ignored() -> None:
    assert factor([split(date(2019, 1, 2), 2), split(date(2027, 1, 4), 5)], T, D) == 1


def test_a_one_for_ten_reverse_split_is_one_tenth() -> None:
    assert factor([split(date(2021, 3, 1), 1, 10)], T, D) == Fraction(1, 10)


def test_two_splits_multiply() -> None:
    splits = [split(date(2021, 1, 4), 2), split(date(2023, 6, 1), 3)]

    assert factor(splits, T, D) == 6


def test_the_factor_is_exact_for_awkward_ratios() -> None:
    assert factor([split(date(2021, 1, 4), 3, 2), split(date(2022, 1, 3), 2, 3)], T, D) == 1


def test_t_after_d_is_refused() -> None:
    with pytest.raises(ValueError, match="before"):
        factor([], D, T)


def test_an_adjusted_price_divides_and_adjusted_shares_multiply() -> None:
    four = factor([split(date(2020, 8, 31), 4)], T, D)

    assert adjust_price(Decimal("499.23"), four) == Decimal("124.8075")
    assert adjust_shares(4_275_634_000, four) == 17_102_536_000


def test_adjusted_price_rounds_half_even_to_six_decimals() -> None:
    third = Fraction(3)

    assert adjust_price(Decimal("100"), third) == Decimal("33.333333")
    assert adjust_price(Decimal("0.0000025"), Fraction(1)) == Decimal("0.000002")


def test_adjusted_shares_of_a_reverse_split_round_half_even() -> None:
    assert adjust_shares(15, Fraction(1, 10)) == 2
    assert adjust_shares(25, Fraction(1, 10)) == 2


@pytest.mark.parametrize(("numerator", "denominator"), [(0, 1), (1, 0), (-2, 1)])
def test_a_split_needs_positive_ratio_parts(numerator: int, denominator: int) -> None:
    with pytest.raises(ValidationError):
        split(date(2021, 1, 4), numerator, denominator)


def test_a_price_bar_is_exact_and_as_traded() -> None:
    bar = PriceBar(
        listing_id=LISTING,
        trade_date=T,
        open=Decimal("504.05"),
        high=Decimal("505.77"),
        low=Decimal("498.31"),
        close=Decimal("499.23"),
        volume=46_907_479,
        currency="USD",
    )

    assert bar.traded_value == Decimal("499.23") * 46_907_479
    assert bar.check_failed is None
    assert bar.is_valid
