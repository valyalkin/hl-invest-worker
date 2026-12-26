"""A bar sent again is new, unchanged or a correction (T038, R-206)."""

from decimal import Decimal

import pytest

from client.eodhd.payloads import EodBar
from service.prices.corrections import BarChange, compare
from tests.support.synthetic_prices import content, to_bar


def correction_pair() -> tuple[EodBar, EodBar]:
    fix = content("correction")["corrections"][0]
    return EodBar.model_validate(fix["before"]), EodBar.model_validate(fix["after"])


def test_a_bar_not_stored_is_new() -> None:
    before, _ = correction_pair()

    assert compare(None, to_bar(before)) is BarChange.NEW


def test_the_same_values_are_unchanged_even_with_more_decimal_places() -> None:
    before, _ = correction_pair()
    stored = to_bar(before).model_copy(update={"close": Decimal("73.880000"), "revision": 2})

    assert compare(stored, to_bar(before)) is BarChange.UNCHANGED


def test_the_fixture_correction_is_corrected() -> None:
    before, after = correction_pair()

    assert compare(to_bar(before), to_bar(after)) is BarChange.CORRECTED


@pytest.mark.parametrize("field", ["open", "high", "low", "close"])
def test_any_changed_price_is_a_correction(field: str) -> None:
    before, _ = correction_pair()
    stored = to_bar(before)
    incoming = stored.model_copy(update={field: getattr(stored, field) + Decimal("0.01")})

    assert compare(stored, incoming) is BarChange.CORRECTED


def test_a_changed_volume_alone_is_volume_only() -> None:
    before, _ = correction_pair()
    stored = to_bar(before)

    assert compare(stored, stored.model_copy(update={"volume": stored.volume + 1})) is (
        BarChange.VOLUME_ONLY
    )


def test_a_changed_price_and_volume_is_a_correction() -> None:
    before, _ = correction_pair()
    stored = to_bar(before)
    incoming = stored.model_copy(
        update={"volume": stored.volume + 1, "close": stored.close + Decimal("0.01")}
    )

    assert compare(stored, incoming) is BarChange.CORRECTED


def test_a_different_check_result_alone_is_no_correction() -> None:
    before, _ = correction_pair()
    stored = to_bar(before)

    assert compare(stored, stored.model_copy(update={"check_failed": "max_daily_move"})) is (
        BarChange.UNCHANGED
    )
