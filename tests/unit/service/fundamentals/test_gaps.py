"""Golden cases for gaps (research R-111, R-114)."""

from decimal import Decimal

from model.domain.gap import GapReason
from model.rules.fact_rules import CheckName
from model.rules.universe_rules import Scorecard
from service.fundamentals.fact_mapper import Mapping, map_company
from service.fundamentals.gaps import find_gaps
from tests.unit.service.fundamentals.support import RULES, facts, row, synthetic


def gap_map(
    mapping: Mapping, scorecard: Scorecard = Scorecard.GENERAL
) -> dict[tuple[str, int], GapReason]:
    return {(g.fact_key, g.fiscal_year): g.reason for g in find_gaps(mapping, RULES, scorecard)}


def two_years(extra: dict[str, dict[str, list[dict[str, object]]]] | None = None) -> Mapping:
    concepts = {
        "us-gaap:Revenues": {
            "USD": [
                row("2023-12-31", 900, start="2023-01-01", accn="a-1", filed="2024-02-01"),
                row("2024-12-31", 1000, start="2024-01-01", accn="a-2", filed="2025-02-01"),
            ]
        },
        "us-gaap:NetIncomeLoss": {
            "USD": [row("2024-12-31", 50, start="2024-01-01", accn="a-2", filed="2025-02-01")]
        },
        **(extra or {}),
    }
    return map_company(facts(concepts), RULES)


def test_a_fact_absent_in_every_year_is_not_reported() -> None:
    gaps = gap_map(two_years())
    assert gaps[("total_assets", 2023)] is GapReason.NOT_REPORTED
    assert gaps[("total_assets", 2024)] is GapReason.NOT_REPORTED


def test_a_fact_missing_in_one_year_has_no_mapped_line_there() -> None:
    gaps = gap_map(two_years())
    assert gaps[("net_income", 2023)] is GapReason.NO_MAPPED_LINE
    assert ("net_income", 2024) not in gaps
    assert ("revenue", 2023) not in gaps


def test_a_failed_check_keeps_the_raw_value_unit_and_filing() -> None:
    mapping = map_company(synthetic(9000002), RULES)
    [gap] = [g for g in find_gaps(mapping, RULES, Scorecard.GENERAL) if g.fact_key == "revenue"]
    assert gap.reason is GapReason.FAILED_CHECK
    assert gap.check_name is CheckName.NON_NEGATIVE
    assert gap.raw_value == Decimal(-5000000)
    assert gap.raw_unit == "USD"
    assert gap.accession_number is not None


def test_optional_facts_produce_no_absence_gaps() -> None:
    gaps = gap_map(two_years())
    assert not any(key in RULES.optional_facts for key, _ in gaps)


def test_only_applicable_facts_produce_gaps() -> None:
    bank = gap_map(two_years(), Scorecard.BANK)
    assert not any(key == "cost_of_revenue" for key, _ in bank)
    assert ("net_interest_income", 2024) in bank
    general = gap_map(two_years())
    assert not any(key == "net_interest_income" for key, _ in general)


def test_a_company_without_annual_periods_has_no_gaps() -> None:
    assert find_gaps(map_company(facts({}), RULES), RULES, Scorecard.GENERAL) == []
