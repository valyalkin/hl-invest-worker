"""Golden cases for the value checks (research R-111)."""

from datetime import date
from decimal import Decimal

import pytest

from model.domain.fact import Observation
from model.domain.period import Period, PeriodKind
from model.rules.fact_rules import CheckName, UnitKind
from service.fundamentals.checks import failed_check, mixed_currencies, unit_matches
from service.fundamentals.fact_mapper import map_company
from tests.unit.service.fundamentals.support import (
    RULES,
    annual,
    current,
    facts,
    row,
    synthetic,
    year_2024,
)

PERIOD = Period(kind=PeriodKind.ANNUAL, start=None, end=date(2024, 12, 31), fiscal_year=2024)


def obs(value: str, unit: str = "USD") -> Observation:
    return Observation(
        fact_key="x",
        period=PERIOD,
        value=Decimal(value),
        unit=unit,
        concept="us-gaap:X",
        accession_number="a",
        form="10-K",
        filed_on=date(2025, 2, 1),
    )


@pytest.mark.parametrize(
    ("unit", "kind", "expected"),
    [
        ("USD", UnitKind.MONEY, True),
        ("EUR", UnitKind.MONEY, True),
        ("shares", UnitKind.MONEY, False),
        ("shares", UnitKind.SHARES, True),
        ("USD", UnitKind.SHARES, False),
        ("EUR/shares", UnitKind.PER_SHARE, True),
        ("USD", UnitKind.PER_SHARE, False),
    ],
)
def test_unit_matches(unit: str, kind: UnitKind, expected: bool) -> None:  # noqa: FBT001 - a parametrized case
    assert unit_matches(unit, kind) is expected


@pytest.mark.parametrize(
    ("key", "value", "unit", "total_assets", "expected"),
    [
        ("revenue", "1000", "USD", None, None),
        ("revenue", "-1", "USD", None, CheckName.NON_NEGATIVE),
        ("revenue", "1000", "shares", None, CheckName.UNIT_MATCHES),
        ("revenue", "99999999999999", "USD", None, None),
        ("revenue", "100000000000000", "USD", None, CheckName.MAGNITUDE),
        ("total_assets", "0", "USD", None, CheckName.POSITIVE),
        ("diluted_shares", "9999999999999", "shares", None, None),
        ("diluted_shares", "10000000000000", "shares", None, CheckName.MAGNITUDE),
        ("goodwill", "101", "USD", Decimal(100), CheckName.NOT_ABOVE_TOTAL_ASSETS),
        ("goodwill", "100", "USD", Decimal(100), None),
        ("goodwill", "101", "USD", None, None),  # total assets unknown: passes
        ("net_income", "-5", "USD", None, None),
    ],
)
def test_each_check_passes_and_fails(
    key: str, value: str, unit: str, total_assets: Decimal | None, expected: CheckName | None
) -> None:
    assert failed_check(obs(value, unit), RULES.facts[key], total_assets) is expected


def test_two_currencies_in_one_period_fail_together() -> None:
    rule = RULES.facts["revenue"]
    assert mixed_currencies([obs("1"), obs("1", "EUR")], rule)
    assert not mixed_currencies([obs("1"), obs("2")], rule)
    assert not mixed_currencies(
        [obs("1", "shares"), obs("2", "shares")], RULES.facts["diluted_shares"]
    )


def test_negative_revenue_is_a_failure_never_a_value() -> None:
    mapping = map_company(synthetic(9000002), RULES)
    assert 2024 not in annual(mapping, "revenue")
    [failure] = [f for f in mapping.failures if f.observation.fact_key == "revenue"]
    assert failure.check is CheckName.NON_NEGATIVE
    assert failure.observation.value == Decimal(-5000000)


def test_revenue_in_shares_fails_unit_matches() -> None:
    mapping = map_company(synthetic(9000003), RULES)
    assert {f.check for f in mapping.failures} == {CheckName.UNIT_MATCHES}


def test_a_eur_reporter_is_stored_in_eur_never_converted() -> None:
    mapping = map_company(synthetic(9000004), RULES)
    revenue = current(mapping, "revenue", 2024)
    assert (revenue.unit, revenue.currency) == ("EUR", "EUR")
    assert not mapping.failures


def test_two_currencies_fail_single_currency() -> None:
    mapping = map_company(synthetic(9000005), RULES)
    assert 2024 not in annual(mapping, "revenue")
    assert {f.check for f in mapping.failures} == {CheckName.SINGLE_CURRENCY}
    assert len(mapping.failures) == 2


def test_goodwill_above_total_assets_fails() -> None:
    concepts = {
        "us-gaap:Revenues": {"USD": [year_2024()]},
        "us-gaap:Assets": {"USD": [row("2024-12-31", 100)]},
        "us-gaap:Goodwill": {"USD": [row("2024-12-31", 150)]},
    }
    mapping = map_company(facts(concepts), RULES)
    assert [f.check for f in mapping.failures] == [CheckName.NOT_ABOVE_TOTAL_ASSETS]
