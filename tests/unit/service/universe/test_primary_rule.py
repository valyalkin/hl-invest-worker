"""The primary class: most traded, with a 10% margin before switching (research R-213)."""

from decimal import Decimal

from service.universe.primary_rule import (
    ClassCandidate,
    PrimaryChoice,
    PrimaryReason,
    choose_primary,
)
from tests.unit.service.universe.support import RULES

GOOGL = "GOOGL"
GOOG = "GOOG"


def classes(googl: str | None, goog: str | None) -> list[ClassCandidate]:
    return [
        ClassCandidate(GOOGL, 10, Decimal(googl) if googl else None),
        ClassCandidate(GOOG, 11, Decimal(goog) if goog else None),
    ]


def test_eight_percent_more_is_not_enough_to_switch() -> None:
    assert choose_primary(RULES, classes("100", "108"), current=GOOGL) == PrimaryChoice(
        GOOGL, PrimaryReason.MOST_TRADED
    )


def test_twelve_percent_more_switches_and_carries_both_traded_values() -> None:
    assert choose_primary(RULES, classes("100", "112"), current=GOOGL) == PrimaryChoice(
        GOOG,
        PrimaryReason.MOST_TRADED,
        switched_from=GOOGL,
        previous_adtv=Decimal(100),
        new_adtv=Decimal(112),
    )


def test_exactly_the_margin_does_not_switch() -> None:
    choice = choose_primary(RULES, classes("100", "110"), current=GOOGL)

    assert choice == PrimaryChoice(GOOGL, PrimaryReason.MOST_TRADED)


def test_without_a_current_primary_the_most_traded_wins() -> None:
    assert choose_primary(RULES, classes("100", "101"), current=None) == PrimaryChoice(
        GOOG, PrimaryReason.MOST_TRADED
    )


def test_a_current_primary_without_a_traded_value_hands_over() -> None:
    choice = choose_primary(RULES, classes(None, "50"), current=GOOGL)

    assert choice == PrimaryChoice(
        GOOG,
        PrimaryReason.MOST_TRADED,
        switched_from=GOOGL,
        previous_adtv=None,
        new_adtv=Decimal(50),
    )


def test_no_traded_value_falls_back_to_the_first_sec_listed() -> None:
    assert choose_primary(RULES, classes(None, None), current=None) == PrimaryChoice(
        GOOGL, PrimaryReason.SEC_FIRST_LISTED
    )


def test_one_listing_is_the_only_listing_and_none_is_none() -> None:
    assert choose_primary(RULES, [ClassCandidate("AAPL", 3, None)], current="AAPL") == (
        PrimaryChoice("AAPL", PrimaryReason.ONLY_LISTING)
    )
    assert choose_primary(RULES, [], current=None) is None
