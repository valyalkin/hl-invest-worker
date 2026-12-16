"""Golden cases for per-company coverage (research R-114, R-115, FR-021a)."""

from datetime import date

import pytest

from model.domain.gap import Gap, GapReason
from model.rules.universe_rules import Scorecard
from service.fundamentals.coverage import add_months, compute_coverage
from service.fundamentals.fact_mapper import Mapping, map_company
from service.fundamentals.gaps import find_gaps
from tests.unit.service.fundamentals.support import RULES, d, facts, map_recorded, row

JPM, BRK, REALTY_INCOME, JNJ, APPLE = 19617, 1067983, 726728, 200406, 320193


def small() -> tuple[Mapping, list[Gap]]:
    mapping = map_company(
        facts(
            {
                "us-gaap:Revenues": {
                    "USD": [
                        row("2022-12-31", 800, start="2022-01-01", accn="a-1", filed="2023-02-01"),
                        row("2023-12-31", 900, start="2023-01-01", accn="a-2", filed="2024-02-01"),
                        row("2024-12-31", 1000, start="2024-01-01", accn="a-3", filed="2025-02-03"),
                    ]
                },
                # Cover page: dated after the year end, must not move the fiscal year end.
                "dei:EntityCommonStockSharesOutstanding": {
                    "shares": [row("2025-01-20", 500, accn="a-3", filed="2025-02-03")]
                },
                "us-gaap:NetIncomeLoss": {
                    "USD": [
                        row("2024-12-31", 50, start="2024-01-01", accn="a-3", filed="2025-02-03")
                    ]
                },
            }
        ),
        RULES,
    )
    return mapping, find_gaps(mapping, RULES, Scorecard.GENERAL)


def test_years_per_core_fact_and_the_minimum() -> None:
    mapping, gaps = small()
    coverage = compute_coverage(mapping, gaps, RULES, Scorecard.GENERAL)
    assert set(coverage.core_years) == set(RULES.core_facts[Scorecard.GENERAL])
    assert coverage.core_years["revenue"] == 3
    assert coverage.core_years["net_income"] == 1
    assert coverage.core_years["total_assets"] == 0
    assert coverage.min_core_years == 0


def test_gap_counts_years_and_dates() -> None:
    mapping, gaps = small()
    coverage = compute_coverage(mapping, gaps, RULES, Scorecard.GENERAL)
    assert coverage.gaps_no_mapped_line == sum(g.reason is GapReason.NO_MAPPED_LINE for g in gaps)
    assert coverage.gaps_not_reported == sum(g.reason is GapReason.NOT_REPORTED for g in gaps)
    assert coverage.gaps_no_mapped_line == 4  # net income and shares outstanding, 2022-2023
    assert coverage.gaps_failed_check == 0
    assert (coverage.first_fiscal_year, coverage.last_fiscal_year) == (2022, 2024)
    assert coverage.last_fiscal_year_end == date(2024, 12, 31)
    assert coverage.last_annual_filed_on == date(2025, 2, 3)
    assert coverage.fundamentals_stale_after == date(2026, 3, 31)


def test_no_data_gives_empty_coverage() -> None:
    mapping = map_company(facts({}), RULES)
    coverage = compute_coverage(mapping, [], RULES, Scorecard.GENERAL)
    assert coverage.min_core_years == 0
    assert set(coverage.core_years.values()) == {0}
    assert coverage.first_fiscal_year is None
    assert coverage.last_fiscal_year_end is None
    assert coverage.last_annual_filed_on is None
    assert coverage.fundamentals_stale_after is None


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        ("2024-09-28", 15, "2025-12-28"),
        ("2024-12-31", 15, "2026-03-31"),
        ("2023-11-30", 15, "2025-02-28"),  # clamped to the month's last day
        ("2022-11-30", 15, "2024-02-29"),  # leap year
    ],
)
def test_add_months(day: str, months: int, expected: str) -> None:
    assert add_months(d(day), months) == d(expected)


@pytest.mark.parametrize(
    ("cik", "scorecard"),
    [
        (JPM, Scorecard.BANK),
        (BRK, Scorecard.INSURANCE),
        (REALTY_INCOME, Scorecard.REIT),
        (APPLE, Scorecard.GENERAL),
    ],
)
def test_each_scorecard_is_measured_on_its_own_core_facts(cik: int, scorecard: Scorecard) -> None:
    mapping = map_recorded(cik)
    gaps = find_gaps(mapping, RULES, scorecard)
    coverage = compute_coverage(mapping, gaps, RULES, scorecard)
    assert list(coverage.core_years) == RULES.core_facts[scorecard]
    assert coverage.min_core_years == min(coverage.core_years.values())
    assert coverage.last_annual_filed_on is not None
    assert coverage.last_fiscal_year_end is not None
    assert coverage.fundamentals_stale_after == add_months(
        coverage.last_fiscal_year_end, RULES.stale_after_months
    )


def test_banks_and_general_companies_have_ten_years_on_their_core_facts() -> None:
    for cik, scorecard in [(JPM, Scorecard.BANK), (APPLE, Scorecard.GENERAL)]:
        mapping = map_recorded(cik)
        coverage = compute_coverage(mapping, find_gaps(mapping, RULES, scorecard), RULES, scorecard)
        assert coverage.min_core_years >= 10


def test_known_mapping_limits_show_as_short_history() -> None:
    # Live data: Berkshire tags no diluted share count with a mapped concept (still true at
    # fact-rules@1.1.0). Coverage must surface it, not hide it.
    brk = map_recorded(BRK)
    brk_cov = compute_coverage(
        brk, find_gaps(brk, RULES, Scorecard.INSURANCE), RULES, Scorecard.INSURANCE
    )
    assert brk_cov.core_years["diluted_shares"] == 0


def test_long_term_debt_is_not_a_core_fact_so_debt_free_companies_are_not_short() -> None:
    realty = map_recorded(REALTY_INCOME)
    realty_cov = compute_coverage(
        realty, find_gaps(realty, RULES, Scorecard.REIT), RULES, Scorecard.REIT
    )
    assert "long_term_debt" not in realty_cov.core_years
    assert {"operating_income", "pretax_income"}.isdisjoint(realty_cov.core_years)


def test_an_insurer_is_never_measured_on_bank_lines() -> None:
    mapping = map_recorded(BRK)
    coverage = compute_coverage(
        mapping, find_gaps(mapping, RULES, Scorecard.INSURANCE), RULES, Scorecard.INSURANCE
    )
    assert "net_interest_income" not in coverage.core_years
    assert "credit_loss_provision" not in coverage.core_years


def test_fallback_values_count_towards_core_years() -> None:
    # J&J reports no operating income; pre-tax income fills it (R-109).
    mapping = map_recorded(JNJ)
    coverage = compute_coverage(
        mapping, find_gaps(mapping, RULES, Scorecard.GENERAL), RULES, Scorecard.GENERAL
    )
    assert coverage.core_years["operating_income"] >= 10
