"""Size on market cap under universe-rules 2.0.0 (research R-214), worked by hand."""

from datetime import date
from decimal import Decimal

import pytest

from model.domain.company import CompanyStatus
from model.rules.universe_rules import SizeMeasure
from service.universe.market_size import (
    LatestMarketCap,
    SizePrior,
    by_market_cap,
    size_measure,
)
from tests.unit.service.universe.support import BILLION, RULES

TODAY = date(2026, 12, 22)
ACTIVE = SizePrior(status=CompanyStatus.ACTIVE, size_below_since=None)


def cap(billions: str) -> Decimal:
    return Decimal(billions) * BILLION


@pytest.mark.parametrize(
    ("latest", "expected"),
    [
        (LatestMarketCap(cap("5"), date(2026, 12, 21), trading_days_old=0), SizeMeasure.MARKET_CAP),
        (LatestMarketCap(cap("5"), date(2026, 12, 14), trading_days_old=5), SizeMeasure.MARKET_CAP),
        (
            LatestMarketCap(cap("5"), date(2026, 12, 11), trading_days_old=6),
            SizeMeasure.PUBLIC_FLOAT,
        ),
        (None, SizeMeasure.PUBLIC_FLOAT),
    ],
)
def test_market_cap_is_used_only_while_recent(
    latest: LatestMarketCap | None, expected: SizeMeasure
) -> None:
    assert size_measure(RULES, latest) is expected


@pytest.mark.parametrize(("billions", "admitted"), [("2", True), ("1.99", False), ("250", True)])
def test_a_newcomer_needs_two_billion(billions: str, *, admitted: bool) -> None:
    verdict = by_market_cap(RULES, cap(billions), None, TODAY)

    assert verdict.passes is admitted
    assert verdict.threshold == cap("2")
    assert verdict.below_since is None


def test_an_inactive_company_is_readmitted_only_at_two_billion() -> None:
    inactive = SizePrior(status=CompanyStatus.INACTIVE, size_below_since=None)

    assert not by_market_cap(RULES, cap("1.5"), inactive, TODAY).passes
    assert by_market_cap(RULES, cap("2.1"), inactive, TODAY).passes


def test_an_active_company_at_or_above_one_billion_stays_with_no_clock() -> None:
    verdict = by_market_cap(
        RULES, cap("1"), SizePrior(CompanyStatus.ACTIVE, date(2026, 5, 1)), TODAY
    )

    assert verdict.passes
    assert verdict.below_since is None  # one run at or above resets the clock
    assert not verdict.kept_below
    assert verdict.threshold == cap("1")


def test_the_first_run_below_starts_the_clock_and_keeps_the_company() -> None:
    verdict = by_market_cap(RULES, cap("0.8"), ACTIVE, TODAY)

    assert verdict.passes
    assert verdict.kept_below
    assert verdict.below_since == TODAY


def test_eleven_months_below_is_kept_and_twelve_is_dropped() -> None:
    eleven = by_market_cap(
        RULES, cap("0.8"), SizePrior(CompanyStatus.ACTIVE, date(2026, 1, 23)), TODAY
    )
    twelve = by_market_cap(
        RULES, cap("0.8"), SizePrior(CompanyStatus.ACTIVE, date(2025, 12, 22)), TODAY
    )

    assert eleven.passes
    assert eleven.below_since == date(2026, 1, 23)
    assert not twelve.passes
    assert not twelve.kept_below
    assert twelve.below_since == date(2025, 12, 22)
