"""Versions wrong in scale are excluded; growth, crashes and lone values never are (003 T117)."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from model.domain.fact import ExclusionReason, StoredValue
from model.domain.period import Period, PeriodKind
from service.fundamentals.scale_check import scale_exclusions

RATIO = Decimal("100")


def value(
    year: int, amount: str, *, filed: date | None = None, key: str = "diluted_shares"
) -> StoredValue:
    return StoredValue(
        fact_key=key,
        period=Period(
            kind=PeriodKind.ANNUAL,
            start=date(year, 1, 1),
            end=date(year, 12, 31),
            fiscal_year=year,
        ),
        value=Decimal(amount),
        accession_number=f"acc-{year}-{(filed or date(year + 1, 2, 1)).isoformat()}",
        filed_on=filed or date(year + 1, 2, 1),
        fact_id=uuid4(),
    )


def excluded(stored: list[StoredValue]) -> set[UUID]:
    return {e.fact_id for e in scale_exclusions(stored, ratio=RATIO, neighbour_years=3)}


def test_berkshire_s_restated_share_count_a_million_times_too_big_is_excluded() -> None:
    original = value(2009, "1551174", filed=date(2010, 3, 1))
    wrong = value(2009, "1551174000000", filed=date(2012, 2, 24))
    stored = [
        value(2008, "1548960"),
        original,
        wrong,
        value(2010, "1647000"),
        value(2011, "1651000"),
    ]

    found = scale_exclusions(stored, ratio=RATIO, neighbour_years=3)

    assert [e.fact_id for e in found] == [wrong.fact_id]
    assert found[0].reason is ExclusionReason.SCALE
    assert "1000000x" in found[0].detail


def test_an_original_in_thousands_is_excluded_when_the_restatement_is_right() -> None:
    """Oneok 2008: the later version 105,760 is wrong, the original 105,760,000 stands."""
    right = value(2008, "105760000", filed=date(2009, 2, 25))
    wrong = value(2008, "105760", filed=date(2011, 2, 23))
    stored = [value(2007, "110000000"), right, wrong, value(2009, "106000000")]

    assert excluded(stored) == {wrong.fact_id}


def test_a_period_with_one_version_is_never_excluded_however_far_off() -> None:
    stored = [value(2019, "1000"), value(2020, "1000000"), value(2021, "1000")]

    assert excluded(stored) == set()


def test_versions_a_split_apart_are_not_a_scale_error() -> None:
    stored = [
        value(2019, "100000000"),
        value(2020, "100000000", filed=date(2021, 2, 1)),
        value(2020, "2000000000", filed=date(2023, 2, 1)),  # a 20-for-1 split restated
        value(2021, "2000000000"),
    ]

    assert excluded(stored) == set()


def test_without_neighbouring_years_nothing_is_decided() -> None:
    stored = [
        value(2020, "5000", filed=date(2021, 2, 1)),
        value(2020, "5000000", filed=date(2022, 2, 1)),
    ]

    assert excluded(stored) == set()


def test_an_already_excluded_version_is_not_reported_again() -> None:
    wrong = value(2009, "1551174000000", filed=date(2012, 2, 24)).model_copy(
        update={"excluded": True}
    )
    stored = [value(2008, "1548960"), value(2009, "1551174"), wrong, value(2010, "1647000")]

    assert excluded(stored) == set()
