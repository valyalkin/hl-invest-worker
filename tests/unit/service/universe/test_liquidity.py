"""Liquidity under universe-rules 2.0.0 (research R-214), worked by hand."""

from datetime import date
from decimal import Decimal

from model.domain.company import CompanyStatus
from service.universe.liquidity import LiquidityPrior, liquidity, most_traded
from tests.unit.service.universe.support import RULES

TODAY = date(2026, 12, 22)
MILLION = Decimal(1_000_000)
ACTIVE = LiquidityPrior(status=CompanyStatus.ACTIVE, liquidity_below_since=None)


def test_ten_million_admits_a_newcomer_and_less_does_not() -> None:
    admitted = liquidity(RULES, 10 * MILLION, None, TODAY)
    refused = liquidity(RULES, Decimal("8.4") * MILLION, None, TODAY)

    assert admitted.passes
    assert admitted.applied
    assert not refused.passes
    assert refused.measured == Decimal("8.4") * MILLION
    assert refused.threshold == 10 * MILLION


def test_an_active_company_below_is_kept_for_three_months() -> None:
    first = liquidity(RULES, 5 * MILLION, ACTIVE, TODAY)
    two_months = liquidity(
        RULES, 5 * MILLION, LiquidityPrior(CompanyStatus.ACTIVE, date(2026, 10, 22)), TODAY
    )
    three_months = liquidity(
        RULES, 5 * MILLION, LiquidityPrior(CompanyStatus.ACTIVE, date(2026, 9, 22)), TODAY
    )

    assert first.passes
    assert first.kept_below
    assert first.below_since == TODAY
    assert two_months.passes
    assert two_months.below_since == date(2026, 10, 22)
    assert not three_months.passes
    assert not three_months.kept_below


def test_back_above_resets_the_clock() -> None:
    verdict = liquidity(
        RULES, 12 * MILLION, LiquidityPrior(CompanyStatus.ACTIVE, date(2026, 11, 1)), TODAY
    )

    assert verdict.passes
    assert verdict.below_since is None


def test_not_applied_without_a_traded_value_and_the_clock_is_carried() -> None:
    prior = LiquidityPrior(CompanyStatus.ACTIVE, date(2026, 11, 1))

    verdict = liquidity(RULES, None, prior, TODAY)

    assert not verdict.applied
    assert verdict.passes
    assert verdict.below_since == date(2026, 11, 1)
    assert liquidity(RULES, None, None, TODAY).passes


def test_the_most_traded_listing_counts() -> None:
    assert most_traded([Decimal(3), None, Decimal(9)]) == Decimal(9)
    assert most_traded([None, None]) is None
    assert most_traded([]) is None
