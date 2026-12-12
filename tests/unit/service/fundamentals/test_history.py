"""Which values are stored, and how each differs from the one before (research R-110)."""

from datetime import date
from decimal import Decimal

from model.domain.fact import ChangeKind, Observation, StoredValue
from model.domain.period import Period, PeriodKind
from model.rules.fact_rules import UnitKind
from service.fundamentals.fact_mapper import map_company
from service.fundamentals.history import change_kind, new_rows, split_ratio
from tests.unit.service.fundamentals.support import RULES, map_recorded, synthetic

PERIOD = Period(
    kind=PeriodKind.ANNUAL, start=date(2023, 1, 1), end=date(2023, 12, 31), fiscal_year=2023
)


def obs(value: int | str, accn: str, filed: str, key: str = "revenue") -> Observation:
    return Observation(
        fact_key=key,
        period=PERIOD,
        value=Decimal(value),
        unit="shares" if key == "diluted_shares" else "USD",
        concept="us-gaap:X",
        accession_number=accn,
        form="10-K",
        filed_on=date.fromisoformat(filed),
    )


def stored(o: Observation) -> StoredValue:
    return StoredValue(
        fact_key=o.fact_key,
        period=o.period,
        value=o.value,
        accession_number=o.accession_number,
        filed_on=o.filed_on,
    )


def kinds(key: str, cik: int, end: str) -> list[tuple[int, ChangeKind]]:
    rows = new_rows(map_recorded(cik).series[key], [], RULES)
    return [
        (int(r.observation.value), r.change_kind)
        for r in sorted(rows, key=lambda r: r.observation.filed_on)
        if r.observation.period.end == date.fromisoformat(end)
    ]


def test_a_new_period_is_original_and_repeated_comparatives_are_stored_once() -> None:
    rows = new_rows([obs(1000, "a", "2024-02-15"), obs(1000, "b", "2025-02-14")], [], RULES)
    assert [(r.observation.accession_number, r.change_kind) for r in rows] == [
        ("a", ChangeKind.ORIGINAL)
    ]


def test_restatement_fixture_has_two_rows() -> None:
    rows = new_rows(map_company(synthetic(9000007), RULES).series["revenue"], [], RULES)
    fy2023 = [
        (int(r.observation.value), r.change_kind)
        for r in rows
        if r.observation.period.fiscal_year == 2023
    ]
    assert fy2023 == [(1000, ChangeKind.ORIGINAL), (950, ChangeKind.RESTATEMENT)]


def test_apple_diluted_shares_restated_for_the_7_and_4_for_1_splits_are_splits() -> None:
    assert kinds("diluted_shares", 320193, "2013-09-28") == [
        (931662000, ChangeKind.ORIGINAL),
        (6521634000, ChangeKind.SPLIT),
    ]
    assert kinds("diluted_shares", 320193, "2019-09-28") == [
        (4648913000, ChangeKind.ORIGINAL),
        (18595651000, ChangeKind.SPLIT),
    ]


def test_the_synthetic_reverse_split_is_a_split() -> None:
    rows = new_rows(map_company(synthetic(9000008), RULES).series["diluted_shares"], [], RULES)
    fy2023 = [r.change_kind for r in rows if r.observation.period.fiscal_year == 2023]
    assert fy2023 == [ChangeKind.ORIGINAL, ChangeKind.SPLIT]


def test_an_ordinary_revision_is_a_restatement() -> None:
    assert (
        change_kind(Decimal(1000), Decimal(1013), UnitKind.SHARES, RULES) is ChangeKind.RESTATEMENT
    )


def test_money_is_never_split_classified() -> None:
    assert (
        change_kind(Decimal(1000), Decimal(2000), UnitKind.MONEY, RULES) is ChangeKind.RESTATEMENT
    )
    assert change_kind(Decimal(1000), Decimal(2000), UnitKind.SHARES, RULES) is ChangeKind.SPLIT


def test_split_ratio_tolerance_and_non_positive_values() -> None:
    assert split_ratio(Decimal(100), Decimal("400.4"), RULES) is not None  # 0.1% off 4
    assert split_ratio(Decimal(100), Decimal(410), RULES) is None  # 2.5% off 4
    assert split_ratio(Decimal(0), Decimal(400), RULES) is None


def test_what_is_stored_is_not_stored_again() -> None:
    first, restated = obs(1000, "a", "2024-02-15"), obs(950, "b", "2025-02-14")
    assert new_rows([first, restated], [stored(first), stored(restated)], RULES) == []
    [row] = new_rows([first, restated], [stored(first)], RULES)
    assert (row.observation.accession_number, row.change_kind) == ("b", ChangeKind.RESTATEMENT)


def test_a_value_back_to_an_earlier_one_is_a_new_row() -> None:
    values = [
        obs(1000, "a", "2024-02-15"),
        obs(950, "b", "2025-02-14"),
        obs(1000, "c", "2026-02-14"),
    ]
    assert [r.observation.accession_number for r in new_rows(values, [], RULES)] == ["a", "b", "c"]
