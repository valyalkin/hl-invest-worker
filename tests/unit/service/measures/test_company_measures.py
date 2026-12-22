"""Golden tests for company market cap and enterprise value, single share class (T029, research
R-210, FR-008, FR-008a)."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from config.edgar import PROJECT_ROOT
from model.domain.corporate_action import Split
from model.domain.fact import StoredValue
from model.domain.market_measure import EvReason, EvStatus
from model.domain.period import Period, PeriodKind
from model.rules.market_rules import load_market_rules
from model.rules.universe_rules import Scorecard
from service.measures.company_measures import CompanyInputs, compute_company_measure
from service.measures.share_counts import latest_filed, single_class_shares

RULES = load_market_rules(PROJECT_ROOT / "rules")
COMPANY = UUID("00000000-0000-0000-0000-00000000c001")
LISTING = UUID("00000000-0000-0000-0000-0000000000a1")
T = date(2026, 12, 18)


def fact(
    key: str, value: str, *, end: date, filed: date, fiscal_year: int, accession: str
) -> StoredValue:
    return StoredValue(
        fact_key=key,
        period=Period(kind=PeriodKind.ANNUAL, start=None, end=end, fiscal_year=fiscal_year),
        value=Decimal(value),
        accession_number=accession,
        filed_on=filed,
    )


SHARES_2025 = fact(
    "shares_outstanding",
    "1000000",
    end=date(2026, 1, 20),
    filed=date(2026, 2, 1),
    fiscal_year=2025,
    accession="0001-26-000001",
)
DEBT_2025 = fact(
    "total_debt",
    "30000000",
    end=date(2025, 12, 31),
    filed=date(2026, 2, 1),
    fiscal_year=2025,
    accession="0001-26-000001",
)
CASH_2025 = fact(
    "cash",
    "5000000",
    end=date(2025, 12, 31),
    filed=date(2026, 2, 1),
    fiscal_year=2025,
    accession="0001-26-000001",
)


def inputs(
    *,
    shares: list[StoredValue] | None = None,
    debt: list[StoredValue] | None = None,
    cash: list[StoredValue] | None = None,
    splits: list[Split] | None = None,
    scorecard: Scorecard = Scorecard.GENERAL,
) -> CompanyInputs:
    return CompanyInputs(
        company_id=COMPANY,
        primary_listing_id=LISTING,
        scorecard=scorecard,
        shares=[SHARES_2025] if shares is None else shares,
        total_debt=[DEBT_2025] if debt is None else debt,
        cash=[CASH_2025] if cash is None else cash,
        splits=splits or [],
    )


def test_market_cap_is_shares_times_close() -> None:
    row = compute_company_measure(inputs(), T, Decimal("100.50"), RULES)

    assert row.market_cap == Decimal("100500000.00")
    assert row.shares_as_of == date(2026, 1, 20)
    assert row.shares_accessions == ("0001-26-000001",)
    assert not row.market_cap_partial
    assert row.rules_version == "market-rules@1.0.0"


def test_a_4_for_1_split_after_the_count_date_multiplies_the_shares_by_4() -> None:
    split = Split(listing_id=LISTING, effective_date=date(2026, 6, 10), numerator=4, denominator=1)

    row = compute_company_measure(inputs(splits=[split]), T, Decimal("25"), RULES)

    assert row.market_cap == Decimal("100000000.00")  # 4,000,000 x 25


def test_a_split_before_the_count_date_is_already_in_the_count() -> None:
    split = Split(listing_id=LISTING, effective_date=date(2025, 6, 10), numerator=4, denominator=1)

    row = compute_company_measure(inputs(splits=[split]), T, Decimal("25"), RULES)

    assert row.market_cap == Decimal("25000000.00")


def test_the_share_count_used_is_the_latest_filed_on_or_before_the_day() -> None:
    later = fact(
        "shares_outstanding",
        "900000",
        end=date(2027, 1, 20),
        filed=date(2027, 2, 1),
        fiscal_year=2026,
        accession="0001-27-000001",
    )

    on_t = compute_company_measure(inputs(shares=[SHARES_2025, later]), T, Decimal("10"), RULES)
    after = compute_company_measure(
        inputs(shares=[SHARES_2025, later]), date(2027, 2, 1), Decimal("10"), RULES
    )

    assert on_t.market_cap == Decimal("10000000.00")
    assert after.market_cap == Decimal("9000000.00")


def test_a_restated_count_for_the_same_date_uses_the_later_filing() -> None:
    restated = SHARES_2025.model_copy(
        update={
            "value": Decimal("1100000"),
            "filed_on": date(2026, 3, 1),
            "accession_number": "0001-26-000099",
        }
    )

    assert latest_filed([SHARES_2025, restated], T) == restated
    assert latest_filed([SHARES_2025, restated], date(2026, 2, 15)) == SHARES_2025


def test_no_share_count_means_no_market_cap_and_no_enterprise_value() -> None:
    row = compute_company_measure(inputs(shares=[]), T, Decimal("10"), RULES)

    assert row.market_cap is None
    assert row.shares_as_of is None
    assert (row.ev_status, row.ev_reason, row.enterprise_value) == (
        EvStatus.UNAVAILABLE,
        EvReason.NO_MARKET_CAP,
        None,
    )


def test_enterprise_value_is_market_cap_plus_debt_minus_cash() -> None:
    row = compute_company_measure(inputs(), T, Decimal("100"), RULES)

    assert row.enterprise_value == Decimal("125000000.00")  # 100M + 30M - 5M
    assert (row.ev_status, row.ev_reason) == (EvStatus.VALUE, None)
    assert (row.total_debt, row.cash) == (Decimal("30000000"), Decimal("5000000"))
    assert (row.debt_fiscal_year, row.cash_fiscal_year) == (2025, 2025)


def test_debt_and_cash_are_the_latest_fiscal_year_filed_on_or_before_the_day() -> None:
    debt_2026 = fact(
        "total_debt",
        "1",
        end=date(2026, 12, 31),
        filed=date(2027, 2, 1),
        fiscal_year=2026,
        accession="0001-27-000001",
    )

    row = compute_company_measure(inputs(debt=[DEBT_2025, debt_2026]), T, Decimal("100"), RULES)

    assert row.total_debt == Decimal("30000000")
    assert row.debt_fiscal_year == 2025


def test_missing_debt_is_unavailable_never_zero() -> None:
    row = compute_company_measure(inputs(debt=[]), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason, row.enterprise_value) == (
        EvStatus.UNAVAILABLE,
        EvReason.NO_TOTAL_DEBT,
        None,
    )
    assert row.market_cap == Decimal("100000000.00")
    assert row.cash == Decimal("5000000")


def test_missing_cash_is_unavailable() -> None:
    row = compute_company_measure(inputs(cash=[]), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_CASH)


def test_debt_filed_after_the_day_is_not_known_yet() -> None:
    row = compute_company_measure(inputs(), date(2026, 1, 30), Decimal("100"), RULES)

    assert row.ev_reason is EvReason.NO_MARKET_CAP  # the share count was filed 2026-02-01 too


@pytest.mark.parametrize(
    ("scorecard", "reason"),
    [(Scorecard.BANK, EvReason.BANK), (Scorecard.INSURANCE, EvReason.INSURANCE)],
)
def test_banks_and_insurers_have_no_meaningful_enterprise_value(
    scorecard: Scorecard, reason: EvReason
) -> None:
    row = compute_company_measure(inputs(scorecard=scorecard), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason, row.enterprise_value) == (
        EvStatus.NOT_MEANINGFUL,
        reason,
        None,
    )
    assert row.market_cap == Decimal("100000000.00")


def test_a_reit_has_an_enterprise_value() -> None:
    row = compute_company_measure(inputs(scorecard=Scorecard.REIT), T, Decimal("100"), RULES)

    assert row.ev_status is EvStatus.VALUE


def test_market_cap_rounds_half_even_to_cents() -> None:
    shares = SHARES_2025.model_copy(update={"value": Decimal("3")})

    row = compute_company_measure(inputs(shares=[shares]), T, Decimal("0.001675"), RULES)

    assert row.market_cap == Decimal("0.01")  # 0.005025 -> 0.01


def test_single_class_shares_adjusts_by_the_splits_since_the_count() -> None:
    split = Split(listing_id=LISTING, effective_date=date(2026, 6, 10), numerator=3, denominator=2)

    count = single_class_shares([SHARES_2025], [split], T)

    assert count is not None
    assert count.shares == 1_500_000
    assert count.as_of == date(2026, 1, 20)
