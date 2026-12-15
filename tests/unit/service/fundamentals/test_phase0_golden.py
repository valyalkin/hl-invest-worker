"""The Phase 0 companies against their filings (SC-002, SC-003).

Expected values were read from the recorded `companyfacts` rows (concept, period, filing), not from
this code's output. The accession is the filing in which the current value first appeared.
"""

from decimal import Decimal
from typing import NamedTuple

import pytest

from model.domain.period import PeriodKind
from service.fundamentals.history import new_rows
from tests.unit.service.fundamentals.support import RULES, annual, map_recorded

APPLE, KO, JNJ, V, JPM = 320193, 21344, 200406, 1403161, 19617
PRE_TAX = "us-gaap:" + (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
)

# docs/reports/edgar-coverage-2026-12-04.md: years per core fact. Visa's diluted shares were "-".
PHASE0: dict[int, dict[str, int]] = {
    APPLE: {"revenue": 20, "operating_income": 20, "pretax_income": 20, "net_income": 20,
            "operating_cash_flow": 19, "capex": 20, "total_assets": 19, "equity": 21,
            "long_term_debt": 15, "cash": 21, "diluted_shares": 20},
    KO: {"revenue": 19, "operating_income": 19, "pretax_income": 17, "net_income": 19,
         "operating_cash_flow": 19, "capex": 19, "total_assets": 18, "equity": 20,
         "long_term_debt": 18, "cash": 20, "diluted_shares": 19},
    JNJ: {"revenue": 16, "operating_income": 5, "pretax_income": 16, "net_income": 13,
          "operating_cash_flow": 16, "capex": 16, "total_assets": 15, "equity": 17,
          "long_term_debt": 15, "cash": 17, "diluted_shares": 16},
    V: {"revenue": 20, "operating_income": 20, "pretax_income": 15, "net_income": 20,
        "operating_cash_flow": 20, "capex": 20, "total_assets": 19, "equity": 21,
        "long_term_debt": 15, "cash": 21},
    JPM: {"revenue": 19, "pretax_income": 19, "net_income": 19, "operating_cash_flow": 19,
          "total_assets": 18, "equity": 19, "cash": 4, "diluted_shares": 19},
}  # fmt: skip

# Phase 0 counted us-gaap:LongTermDebt, which includes the current portion. Since the finance
# review (research R-109) long_term_debt is the non-current part only, and a year that reports
# LongTermDebt without its current portion cannot be split without guessing: Apple's 2012-2013
# and Visa's 2015 reports. Fewer years here is the stricter definition, not lost data.
# JPMorgan's 18 Phase 0 years are not compared: a bank's balance sheet has no current/non-current
# split, so long_term_debt and current_debt are not applicable to BANK (fact-rules 1.0.1).
NARROWER = {(APPLE, "long_term_debt"): 13, (V, "long_term_debt"): 14}


def years(cik: int, key: str) -> int:
    return len(annual(map_recorded(cik), key))


@pytest.mark.parametrize(
    ("cik", "key", "minimum"),
    [(cik, key, n) for cik, counts in PHASE0.items() for key, n in counts.items()],
)
def test_at_least_as_many_years_as_phase0(cik: int, key: str, minimum: int) -> None:
    assert years(cik, key) >= NARROWER.get((cik, key), minimum)


class Golden(NamedTuple):
    cik: int
    year: int
    key: str
    value: int
    concept: str
    fallback: bool
    accession: str  # the filing in which the current value first appeared


# One line per value: tables read better unwrapped.
GOLDEN: list[Golden] = [Golden(*row) for row in [
    (APPLE, 2024, "revenue", 391035000000, "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "operating_income", 123216000000, "us-gaap:OperatingIncomeLoss", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2020, "net_income", 57411000000, "us-gaap:NetIncomeLoss", False, "0000320193-20-000096"),  # noqa: E501
    (APPLE, 2024, "operating_cash_flow", 118254000000, "us-gaap:NetCashProvidedByUsedInOperatingActivities", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "capex", 9447000000, "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "total_assets", 364980000000, "us-gaap:Assets", False, "0000320193-24-000123"),
    (APPLE, 2024, "equity", 56950000000, "us-gaap:StockholdersEquity", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "long_term_debt", 85750000000, "us-gaap:LongTermDebtNoncurrent", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "cash", 29943000000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2024, "diluted_shares", 15408095000, "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", False, "0000320193-24-000123"),  # noqa: E501
    (APPLE, 2013, "diluted_shares", 6521634000, "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", False, "0001193125-14-383437"),  # noqa: E501
    (KO, 2023, "revenue", 45754000000, "us-gaap:Revenues", False, "0000021344-24-000009"),
    (KO, 2023, "operating_income", 11311000000, "us-gaap:OperatingIncomeLoss", False, "0000021344-24-000009"),  # noqa: E501
    (KO, 2023, "net_income", 10714000000, "us-gaap:NetIncomeLoss", False, "0000021344-24-000009"),
    (KO, 2023, "total_assets", 97703000000, "us-gaap:Assets", False, "0000021344-24-000009"),
    (KO, 2023, "equity", 25941000000, "us-gaap:StockholdersEquity", False, "0000021344-24-000009"),
    (KO, 2023, "long_term_debt", 35547000000, "us-gaap:LongTermDebtNoncurrent", False, "0000021344-24-000009"),  # noqa: E501
    (KO, 2023, "current_debt", 1960000000, "us-gaap:LongTermDebtCurrent", False, "0000021344-24-000009"),  # noqa: E501
    (KO, 2023, "short_term_borrowings", 4209000000, "us-gaap:CommercialPaper", False, "0000021344-24-000009"),  # noqa: E501
    (KO, 2023, "operating_lease_liabilities", 1362000000, "us-gaap:OperatingLeaseLiability", False, "0000021344-24-000009"),  # noqa: E501
    (KO, 2023, "goodwill", 18358000000, "us-gaap:Goodwill", False, "0000021344-24-000009"),
    (KO, 2023, "dividends_paid", 7952000000, "us-gaap:PaymentsOfDividends", False, "0000021344-24-000009"),  # noqa: E501
    (JNJ, 2023, "pretax_income", 15062000000, PRE_TAX, False, "0000200406-24-000013"),
    (JNJ, 2023, "operating_income", 15062000000, PRE_TAX, True, "0000200406-24-000013"),
    (JNJ, 2023, "net_income", 35153000000, "us-gaap:NetIncomeLoss", False, "0000200406-24-000013"),
    (JNJ, 2023, "total_assets", 167558000000, "us-gaap:Assets", False, "0000200406-24-000013"),
    (JNJ, 2023, "cash", 21859000000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", False, "0000200406-24-000013"),  # noqa: E501
    (JNJ, 2023, "capex", 4543000000, "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment", False, "0000200406-24-000013"),  # noqa: E501
    (JNJ, 2023, "diluted_shares", 2560400000, "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", False, "0000200406-24-000013"),  # noqa: E501
    (JNJ, 2023, "operating_cash_flow", 22791000000, "us-gaap:NetCashProvidedByUsedInOperatingActivities", False, "0000200406-24-000013"),  # noqa: E501
    # Fiscal 2022 (ended 2023-01-01) restated in the 2023 10-K after the Kenvue separation.
    (JNJ, 2022, "pretax_income", 19359000000, PRE_TAX, False, "0000200406-24-000013"),
    (JNJ, 2022, "cash", 12889000000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", False, "0000200406-24-000013"),  # noqa: E501
    (JNJ, 2022, "net_income", 17941000000, "us-gaap:NetIncomeLoss", False, "0000200406-23-000016"),
    (JNJ, 2022, "total_assets", 187378000000, "us-gaap:Assets", False, "0000200406-23-000016"),
    (V, 2024, "operating_income", 23595000000, "us-gaap:OperatingIncomeLoss", False, "0001403161-24-000058"),  # noqa: E501
    (V, 2024, "net_income", 19743000000, "us-gaap:NetIncomeLoss", False, "0001403161-24-000058"),
    (V, 2024, "total_assets", 94511000000, "us-gaap:Assets", False, "0001403161-24-000058"),
    (V, 2024, "cash", 11975000000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", False, "0001403161-24-000058"),  # noqa: E501
    (V, 2024, "long_term_debt", 20836000000, "us-gaap:LongTermDebtNoncurrent", False, "0001403161-24-000058"),  # noqa: E501
    (V, 2024, "operating_cash_flow", 19950000000, "us-gaap:NetCashProvidedByUsedInOperatingActivities", False, "0001403161-24-000058"),  # noqa: E501
    (V, 2024, "share_repurchases", 16713000000, "us-gaap:PaymentsForRepurchaseOfCommonStock", False, "0001403161-24-000058"),  # noqa: E501
    (V, 2023, "operating_income", 21000000000, "us-gaap:OperatingIncomeLoss", False, "0001403161-23-000099"),  # noqa: E501
    (V, 2023, "net_income", 17273000000, "us-gaap:NetIncomeLoss", False, "0001403161-23-000099"),
    (V, 2023, "operating_cash_flow", 20755000000, "us-gaap:NetCashProvidedByUsedInOperatingActivities", False, "0001403161-23-000099"),  # noqa: E501
    (V, 2023, "total_assets", 90499000000, "us-gaap:Assets", False, "0001403161-23-000099"),
    (V, 2023, "cash", 16286000000, "us-gaap:CashAndCashEquivalentsAtCarryingValue", False, "0001403161-23-000099"),  # noqa: E501
    (JPM, 2023, "revenue", 158104000000, "us-gaap:Revenues", False, "0000019617-24-000225"),
    (JPM, 2023, "net_income", 49552000000, "us-gaap:NetIncomeLoss", False, "0000019617-24-000225"),
    (JPM, 2023, "total_assets", 3875393000000, "us-gaap:Assets", False, "0000019617-24-000225"),
    (JPM, 2023, "equity", 327878000000, "us-gaap:StockholdersEquity", False, "0000019617-24-000225"),  # noqa: E501
    (JPM, 2023, "net_interest_income", 89267000000, "us-gaap:InterestIncomeExpenseNet", False, "0000019617-24-000225"),  # noqa: E501
    (JPM, 2023, "credit_loss_provision", 9320000000, "us-gaap:ProvisionForLoanLeaseAndOtherLosses", False, "0000019617-24-000225"),  # noqa: E501
    (JPM, 2023, "noninterest_expense", 87172000000, "us-gaap:NoninterestExpense", False, "0000019617-24-000225"),  # noqa: E501
    (JPM, 2023, "diluted_shares", 2943100000, "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", False, "0000019617-24-000225"),  # noqa: E501
    (JPM, 2023, "goodwill", 52634000000, "us-gaap:Goodwill", False, "0000019617-24-000225"),
    (JPM, 2023, "preferred_dividends", 1501000000, "us-gaap:DividendsPreferredStock", False, "0000019617-24-000225"),  # noqa: E501
]]  # fmt: skip


@pytest.mark.parametrize("case", GOLDEN, ids=lambda c: f"{c.cik}-{c.year}-{c.key}")
def test_value_matches_the_filing(case: Golden) -> None:
    rows = [
        r.observation
        for r in new_rows(map_recorded(case.cik).series[case.key], [], RULES)
        if r.observation.period.kind is PeriodKind.ANNUAL
        and r.observation.period.fiscal_year == case.year
    ]
    latest = max(rows, key=lambda o: (o.filed_on, o.accession_number))
    assert (latest.value, latest.concept, latest.is_fallback, latest.accession_number) == (
        Decimal(case.value),
        case.concept,
        case.fallback,
        case.accession,
    )


def test_at_least_ten_values_per_company() -> None:
    per_company: dict[int, int] = {}
    for cik, *_ in GOLDEN:
        per_company[cik] = per_company.get(cik, 0) + 1
    assert min(per_company.values()) >= 10
