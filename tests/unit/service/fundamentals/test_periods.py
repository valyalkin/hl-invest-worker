"""Golden cases for fiscal years and periods (research R-110)."""

from datetime import date
from decimal import Decimal

import pytest

from model.domain.period import PeriodKind
from service.fundamentals.fact_mapper import map_company
from service.fundamentals.periods import Calendar, fiscal_year
from tests.unit.service.fundamentals.support import RULES, annual, facts, row, synthetic, year_2024


@pytest.mark.parametrize(
    ("end", "expected"),
    [
        (date(2024, 9, 28), 2024),  # Apple
        (date(2024, 12, 31), 2024),  # Coca-Cola
        (date(2025, 1, 2), 2024),  # a 53-week year ending in early January
        (date(2025, 1, 31), 2024),  # Walmart
        (date(2025, 5, 31), 2024),
        (date(2025, 6, 30), 2025),  # Microsoft
    ],
)
def test_fiscal_year_is_the_calendar_year_holding_most_months(end: date, expected: int) -> None:
    assert fiscal_year(end) == expected


def test_edgar_fy_on_comparatives_is_ignored() -> None:
    # A FY2024 10-K labels its FY2022 comparative fy=2024; the period end decides.
    comparative = row("2022-12-31", 900, start="2022-01-01") | {"fy": 2024, "fp": "FY"}
    mapping = map_company(facts({"us-gaap:Revenues": {"USD": [comparative, year_2024()]}}), RULES)
    assert sorted(annual(mapping, "revenue")) == [2022, 2024]


def test_52_53_week_years() -> None:
    mapping = map_company(synthetic(9000006), RULES)
    assert sorted(annual(mapping, "revenue")) == [2024, 2025]


def test_a_10kt_is_a_transition_period_never_merged_into_a_year() -> None:
    mapping = map_company(synthetic(9000001), RULES)
    kinds = {(o.period.kind, o.period.fiscal_year, o.value) for o in mapping.series["revenue"]}
    assert (PeriodKind.TRANSITION, 2024, Decimal(520)) in kinds
    assert sorted(annual(mapping, "revenue")) == [2023, 2025]
    assert mapping.annual_years == [2023, 2025]


def test_a_short_period_between_two_years_in_a_10k_is_a_transition() -> None:
    rows = [
        row("2023-12-31", 1000, start="2023-01-01", accn="a-1", filed="2024-02-01"),
        row("2024-06-30", 500, start="2024-01-01", accn="a-2", filed="2025-08-01"),
        row("2025-06-30", 1100, start="2024-07-01", accn="a-2", filed="2025-08-01"),
    ]
    mapping = map_company(facts({"us-gaap:Revenues": {"USD": rows}}), RULES)
    transition = [o for o in mapping.series["revenue"] if o.period.kind is PeriodKind.TRANSITION]
    assert [o.value for o in transition] == [500]


def test_quarters_and_10q_facts_are_dropped() -> None:
    rows = [
        year_2024(),
        row("2024-03-31", 250, start="2024-01-01"),  # a quarter inside a 10-K
        row("2024-12-31", 1000, start="2024-01-01", form="10-Q", accn="q-1"),
    ]
    mapping = map_company(facts({"us-gaap:Revenues": {"USD": rows}}), RULES)
    assert [(o.value, o.form) for o in mapping.series["revenue"]] == [(Decimal(1000), "10-K")]


def test_instants_are_kept_only_near_a_fiscal_year_end() -> None:
    assets = [
        row("2024-12-31", 50),
        row("2025-01-02", 51, accn="b"),  # within 3 days: same fiscal year end
        row("2024-06-30", 40, accn="c"),  # mid-year: dropped
        row("2023-12-31", 45, accn="d"),  # the day before the first year starts: an opening balance
    ]
    mapping = map_company(
        facts({"us-gaap:Revenues": {"USD": [year_2024()]}, "us-gaap:Assets": {"USD": assets}}),
        RULES,
    )
    kept = sorted((o.period.fiscal_year, o.value) for o in mapping.series["total_assets"])
    assert kept == [(2023, Decimal(45)), (2024, Decimal(50)), (2024, Decimal(51))]


def test_cover_facts_belong_to_the_year_of_their_own_report() -> None:
    cover = row("2024-06-28", "2628553000000", accn="0000000001-25-000001")
    mapping = map_company(
        facts(
            {"us-gaap:Revenues": {"USD": [year_2024()]}, "dei:EntityPublicFloat": {"USD": [cover]}}
        ),
        RULES,
    )
    [observation] = mapping.series["public_float"]
    assert observation.period.fiscal_year == 2024
    assert observation.period.end == date(2024, 6, 28)
    assert observation.period.start is None


def test_a_cover_fact_of_a_report_without_a_fiscal_period_is_dropped() -> None:
    cover = row("2024-06-28", "100", accn="unknown")
    mapping = map_company(
        facts(
            {"us-gaap:Revenues": {"USD": [year_2024()]}, "dei:EntityPublicFloat": {"USD": [cover]}}
        ),
        RULES,
    )
    assert "public_float" not in mapping.series


def test_report_end_of_a_filing() -> None:
    calendar = Calendar.of(synthetic(9000001), RULES)
    assert calendar.report_end("0009000001-24-000009") == date(2024, 6, 30)
    assert calendar.report_end("missing") is None
