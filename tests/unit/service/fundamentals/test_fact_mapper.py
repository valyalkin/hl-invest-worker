"""Golden cases for mapping reported lines to facts (research R-109)."""

from datetime import date
from decimal import Decimal

from model.domain.fact import Observation
from model.domain.period import Period, PeriodKind
from service.fundamentals.fact_mapper import map_company, primary_concept
from tests.unit.service.fundamentals.support import (
    RULES,
    annual,
    current,
    dec,
    facts,
    map_recorded,
    recorded,
    row,
    synthetic,
    year_2024,
)

APPLE, KO, JNJ, JPM = 320193, 21344, 200406, 19617


def periods(*years: int) -> set[Period]:
    return {
        Period(kind=PeriodKind.ANNUAL, start=None, end=date(2000 + y, 12, 31), fiscal_year=2000 + y)
        for y in years
    }


def concepts_by_year(cik: int, key: str) -> dict[int, set[str]]:
    return {
        year: {o.concept for o in found} for year, found in annual(map_recorded(cik), key).items()
    }


def test_primary_concept_is_the_first_covering_half_the_years() -> None:
    a, b, c = "us-gaap:A", "us-gaap:B", "us-gaap:C"
    years = {a: periods(1, 2), b: periods(1, 2, 3, 4, 5, 6), c: periods(7, 8)}
    assert primary_concept([a, b, c], years) == b
    assert primary_concept([a, b], {}) is None


def test_without_a_concept_covering_half_the_most_covering_one_wins() -> None:
    a, b, c = "us-gaap:A", "us-gaap:B", "us-gaap:C"
    years = {a: periods(1), b: periods(2, 3), c: periods(4, 5)}
    assert primary_concept([a, b, c], years) == b


def test_apple_da_stays_on_its_primary_concept_and_fills_only_missing_years() -> None:
    by_year = concepts_by_year(APPLE, "depreciation_amortization")
    primary = "us-gaap:DepreciationDepletionAndAmortization"
    primary_years = {y for y, found in by_year.items() if primary in found}
    assert len(primary_years) >= len(by_year) / 2
    assert all(found == {primary} for y, found in by_year.items() if y in primary_years)
    assert all(len(found) == 1 for found in by_year.values())  # one line per year


def test_equity_uses_the_including_nci_line_only_in_years_without_stockholders_equity() -> None:
    primary = "us-gaap:StockholdersEquity"
    for cik in (APPLE, KO):
        reported = {o.period.fiscal_year for o in recorded_rows(cik, primary)}
        by_year = concepts_by_year(cik, "equity")
        assert all(by_year[year] == {primary} for year in reported if year in by_year)
        assert len(reported) >= len(by_year) / 2


def recorded_rows(cik: int, concept: str) -> list[Observation]:
    """The concept's own annual values, read without the mapper's choice of line."""
    only = RULES.model_copy(
        update={
            "facts": {"equity": RULES.facts["equity"].model_copy(update={"concepts": [concept]})}
        }
    )
    return [
        o
        for o in map_company(recorded(cik), only).series.get("equity", [])
        if o.period.kind is PeriodKind.ANNUAL
    ]


def test_apple_revenue_is_one_continuous_series_across_the_2018_relabel() -> None:
    years = sorted(annual(map_recorded(APPLE), "revenue"))
    assert years == list(range(years[0], years[-1] + 1))
    assert len(years) >= 20
    assert current(map_recorded(APPLE), "revenue", 2024).value == dec(391035000000)


def test_jnj_operating_income_falls_back_to_pretax_income_with_its_real_concept() -> None:
    mapping = map_recorded(JNJ)
    fallback = current(mapping, "operating_income", 2023)
    assert fallback.is_fallback
    assert fallback.concept == (
        "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
    )
    assert fallback.value == dec(15062000000)
    reported = current(mapping, "operating_income", 2012)
    assert not reported.is_fallback
    assert reported.concept == "us-gaap:OperatingIncomeLoss"


def test_outflows_stay_positive() -> None:
    mapping = map_recorded(APPLE)
    assert current(mapping, "capex", 2024).value == dec(9447000000)
    assert all(
        o.value >= 0
        for key in ("capex", "dividends_paid", "share_repurchases")
        for o in mapping.series[key]
    )


def test_preferreds() -> None:
    jpm = map_recorded(JPM)
    assert sorted(annual(jpm, "preferred_dividends"))[-2:] == [2024, 2025]
    assert all(
        o.concept == "us-gaap:DividendsPreferredStock" for o in jpm.series["preferred_dividends"]
    )
    apple = map_recorded(APPLE)
    assert "preferred_dividends" not in apple.series
    assert "preferred_equity" not in apple.series


def test_ko_operating_leases_start_in_2019_and_leave_total_debt_alone() -> None:
    mapping = map_recorded(KO)
    leases = annual(mapping, "operating_lease_liabilities")
    assert min(leases) == 2019
    assert current(mapping, "operating_lease_liabilities", 2023).value == dec(1362000000)
    assert current(mapping, "total_debt", 2023).value == dec(35547000000 + 1960000000 + 4209000000)


def test_goodwill_and_impairments() -> None:
    ko, jpm = map_recorded(KO), map_recorded(JPM)
    assert current(ko, "goodwill", 2023).value == dec(18358000000)
    assert current(jpm, "goodwill", 2023).value == dec(52634000000)
    impaired = sorted(annual(ko, "goodwill_impairment"))
    assert 2024 in impaired
    assert 2019 not in impaired


def test_ko_total_debt_is_derived_from_its_three_parts_of_one_filing() -> None:
    total = current(map_recorded(KO), "total_debt", 2023)
    assert total.concept == "derived:total_debt"
    assert total.derived_from == (
        "us-gaap:LongTermDebtNoncurrent",
        "us-gaap:LongTermDebtCurrent",
        "us-gaap:CommercialPaper",
    )
    assert total.accession_number == "0000021344-24-000009"


def test_apple_commercial_paper_is_a_short_term_borrowing() -> None:
    borrowing = current(map_recorded(APPLE), "short_term_borrowings", 2024)
    assert borrowing.concept == "us-gaap:CommercialPaper"


def test_non_current_debt_is_derived_when_only_long_term_debt_is_reported() -> None:
    mapping = map_company(synthetic(9000009), RULES)
    debt = current(mapping, "long_term_debt", 2024)
    assert debt.value == dec(4200)
    assert debt.concept == "derived:long_term_debt"
    assert debt.derived_from == ("us-gaap:LongTermDebt", "us-gaap:LongTermDebtCurrent")
    total = current(mapping, "total_debt", 2024)
    assert total.value == dec(5000)  # 4,200 non-current + 800 current portion, counted once


def _debt(
    extra: dict[str, list[dict[str, object]]],
) -> dict[str, dict[str, list[dict[str, object]]]]:
    concepts = {"us-gaap:Revenues": {"USD": [year_2024()]}}
    concepts |= {name: {"USD": rows} for name, rows in extra.items()}
    return concepts


def test_debt_current_is_preferred_when_reported() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebtNoncurrent": [row("2024-12-31", 100)],
            "us-gaap:LongTermDebtCurrent": [row("2024-12-31", 10)],
            "us-gaap:CommercialPaper": [row("2024-12-31", 5)],
            "us-gaap:DebtCurrent": [row("2024-12-31", 20)],
        }
    )
    total = current(map_company(facts(concepts), RULES), "total_debt", 2024)
    assert total.value == dec(120)
    assert total.derived_from == ("us-gaap:DebtCurrent", "us-gaap:LongTermDebtNoncurrent")


def test_without_long_term_debt_total_debt_is_not_derived() -> None:
    concepts = _debt({"us-gaap:LongTermDebtCurrent": [row("2024-12-31", 10)]})
    mapping = map_company(facts(concepts), RULES)
    assert "total_debt" not in mapping.series


def test_derivation_takes_inputs_from_one_filing_only() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebt": [row("2024-12-31", 100, accn="x-1")],
            "us-gaap:LongTermDebtCurrent": [row("2024-12-31", 10, accn="x-2")],
        }
    )
    debt = current(map_company(facts(concepts), RULES), "long_term_debt", 2024)
    assert (debt.concept, debt.is_fallback) == ("us-gaap:LongTermDebt", True)  # not derived


def test_derivation_needs_one_unit() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebt": [row("2024-12-31", 100)],
        }
    )
    concepts["us-gaap:LongTermDebtCurrent"] = {"EUR": [row("2024-12-31", 10)]}
    debt = current(map_company(facts(concepts), RULES), "long_term_debt", 2024)
    assert (debt.concept, debt.is_fallback) == ("us-gaap:LongTermDebt", True)  # not derived


def test_every_filing_of_the_chosen_line_is_its_history() -> None:
    mapping = map_company(synthetic(9000007), RULES)
    fy2023 = annual(mapping, "revenue")[2023]
    assert sorted((o.filed_on.isoformat(), o.value) for o in fy2023) == [
        ("2024-02-15", Decimal(1000)),
        ("2025-02-14", Decimal(950)),
    ]


def test_filings_are_collected_with_the_period_they_report() -> None:
    mapping = map_company(synthetic(9000007), RULES)
    filing = mapping.filings["0009000007-25-000001"]
    assert (filing.form, filing.filed_on.isoformat(), str(filing.period_end)) == (
        "10-K",
        "2025-02-14",
        "2024-12-31",
    )
    assert all(o.period.kind is PeriodKind.ANNUAL for o in mapping.series["revenue"])


# ---------------------------------------------------------------- fact-rules 1.1.0 additions


def test_total_long_term_debt_is_the_fallback_when_no_current_portion_is_reported() -> None:
    concepts = _debt({"us-gaap:LongTermDebt": [row("2024-12-31", 300)]})
    mapping = map_company(facts(concepts), RULES)
    debt = current(mapping, "long_term_debt", 2024)
    assert (debt.value, debt.concept, debt.is_fallback) == (dec(300), "us-gaap:LongTermDebt", True)
    assert current(mapping, "total_debt", 2024).value == dec(300)


def test_with_a_current_portion_long_term_debt_is_still_derived_not_a_fallback() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebt": [row("2024-12-31", 300)],
            "us-gaap:LongTermDebtCurrent": [row("2024-12-31", 50)],
        }
    )
    debt = current(map_company(facts(concepts), RULES), "long_term_debt", 2024)
    assert (debt.value, debt.concept, debt.is_fallback) == (
        dec(250),
        "derived:long_term_debt",
        False,
    )


def test_a_failed_fallback_value_leaves_a_failed_check_not_a_value() -> None:
    concepts = _debt({"us-gaap:LongTermDebt": [row("2024-12-31", -5)]})
    mapping = map_company(facts(concepts), RULES)
    assert "long_term_debt" not in mapping.series
    assert [f.check.value for f in mapping.failures] == ["NON_NEGATIVE"]


def test_basic_shares_stand_in_for_diluted_only_where_no_diluted_line_exists() -> None:
    duration = {"start": "2024-01-01"}
    earlier = {"start": "2023-01-01"}
    concepts = {
        "us-gaap:Revenues": {"USD": [year_2024()]},
        "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding": {
            "shares": [row("2024-12-31", 110, **duration)]
        },
        "us-gaap:WeightedAverageNumberOfSharesOutstandingBasic": {
            "shares": [row("2024-12-31", 100, **duration), row("2023-12-31", 90, **earlier)]
        },
    }
    mapping = map_company(facts(concepts), RULES)
    assert current(mapping, "diluted_shares", 2024).is_fallback is False
    fy2023 = current(mapping, "diluted_shares", 2023)
    assert (fy2023.value, fy2023.is_fallback) == (dec(90), True)


def test_partnership_units_and_capital_map_to_shares_and_equity() -> None:
    concepts = {
        "us-gaap:Revenues": {"USD": [year_2024()]},
        "us-gaap:WeightedAverageLimitedPartnershipUnitsOutstandingDiluted": {
            "shares": [row("2024-12-31", 70, start="2024-01-01")]
        },
        "us-gaap:PartnersCapital": {"USD": [row("2024-12-31", 900)]},
    }
    mapping = map_company(facts(concepts), RULES)
    assert current(mapping, "diluted_shares", 2024).value == dec(70)
    assert current(mapping, "equity", 2024).concept == "us-gaap:PartnersCapital"


def test_bank_revenue_is_interest_and_dividend_income_plus_noninterest_income() -> None:
    year = {"start": "2024-01-01"}
    concepts = {
        "us-gaap:InterestAndDividendIncomeOperating": {"USD": [row("2024-12-31", 800, **year)]},
        "us-gaap:NoninterestIncome": {"USD": [row("2024-12-31", 200, **year)]},
    }
    revenue = current(map_company(facts(concepts), RULES), "revenue", 2024)
    assert (revenue.value, revenue.concept, revenue.is_fallback) == (
        dec(1000),
        "derived:revenue",
        False,
    )
    assert revenue.derived_from == (
        "us-gaap:InterestAndDividendIncomeOperating",
        "us-gaap:NoninterestIncome",
    )


def test_bank_revenue_needs_both_parts() -> None:
    concepts = {
        "us-gaap:InterestAndDividendIncomeOperating": {
            "USD": [row("2024-12-31", 800, start="2024-01-01")]
        },
    }
    assert "revenue" not in map_company(facts(concepts), RULES).series


def test_reit_depreciation_falls_back_to_plain_depreciation_and_amortization() -> None:
    concepts = {
        "us-gaap:Revenues": {"USD": [year_2024()]},
        "us-gaap:DepreciationAndAmortization": {"USD": [row("2024-12-31", 40, start="2024-01-01")]},
    }
    found = current(map_company(facts(concepts), RULES), "real_estate_depreciation", 2024)
    assert (found.value, found.is_fallback) == (dec(40), True)


# ---------------------------------------------------------------- fact-rules 1.2.0 additions


def _eps(
    eps: str, income: int, **extra: dict[str, list[dict[str, object]]]
) -> dict[str, dict[str, list[dict[str, object]]]]:
    year = {"start": "2024-01-01"}
    return {
        "us-gaap:Revenues": {"USD": [year_2024()]},
        "us-gaap:NetIncomeLoss": {"USD": [row("2024-12-31", income, **year)]},
        "us-gaap:EarningsPerShareDiluted": {"USD/shares": [row("2024-12-31", eps, **year)]},
        **extra,
    }


def test_without_a_diluted_line_shares_are_net_income_over_diluted_eps() -> None:
    mapping = map_company(facts(_eps("10.81", 132_170_000_000)), RULES)
    shares = current(mapping, "diluted_shares", 2024)
    assert (shares.value, shares.unit, shares.is_fallback) == (dec(12_226_641_998), "shares", True)
    assert shares.derived_from == ("us-gaap:NetIncomeLoss", "us-gaap:EarningsPerShareDiluted")


def test_income_available_to_common_holders_is_preferred_over_net_income() -> None:
    available = {
        "us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted": {
            "USD": [row("2024-12-31", 900, start="2024-01-01")]
        }
    }
    concepts = _eps("2.00", 1000, **available)
    shares = current(map_company(facts(concepts), RULES), "diluted_shares", 2024)
    assert shares.value == dec(450)


def test_a_reported_diluted_line_wins_over_the_eps_estimate() -> None:
    reported = {
        "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding": {
            "shares": [row("2024-12-31", 123, start="2024-01-01")]
        }
    }
    concepts = _eps("10.00", 1000, **reported)
    shares = current(map_company(facts(concepts), RULES), "diluted_shares", 2024)
    assert (shares.value, shares.is_fallback) == (dec(123), False)


def test_a_small_eps_gives_no_estimate() -> None:
    mapping = map_company(facts(_eps("0.10", 1000)), RULES)
    assert "diluted_shares" not in mapping.series


def test_a_loss_gives_a_positive_share_count() -> None:
    shares = current(map_company(facts(_eps("-2.00", -1000)), RULES), "diluted_shares", 2024)
    assert shares.value == dec(500)


def test_total_debt_including_current_maturities_is_a_long_term_debt_fallback() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities": [
                row("2024-12-31", 435)
            ]
        }
    )
    debt = current(map_company(facts(concepts), RULES), "long_term_debt", 2024)
    assert (debt.value, debt.is_fallback) == (dec(435), True)


def test_total_debt_does_not_add_the_current_portion_to_a_fallback_total() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities": [
                row("2024-12-31", 435)
            ],
            "us-gaap:LongTermDebtAndCapitalLeaseObligationsCurrent": [row("2024-12-31", 35)],
            "us-gaap:ShortTermBorrowings": [row("2024-12-31", 20)],
        }
    )
    mapping = map_company(facts(concepts), RULES)
    assert current(mapping, "current_debt", 2024).value == dec(35)
    assert current(mapping, "total_debt", 2024).value == dec(455)  # 435 + 20, not + 35


def test_senior_notes_are_a_long_term_debt_fallback_when_no_debt_line_is_reported() -> None:
    """Digital Realty and VeriSign report SeniorNotes after LongTermDebt stops (1.4.0, T117)."""
    concepts = _debt({"us-gaap:SeniorNotes": [row("2024-12-31", 1790)]})

    mapping = map_company(facts(concepts), RULES)

    debt = current(mapping, "long_term_debt", 2024)
    assert (debt.value, debt.is_fallback) == (dec(1790), True)
    assert current(mapping, "total_debt", 2024).value == dec(1790)


def test_long_term_debt_wins_over_senior_notes() -> None:
    concepts = _debt(
        {
            "us-gaap:LongTermDebt": [row("2024-12-31", 2000)],
            "us-gaap:SeniorNotes": [row("2024-12-31", 1790)],
        }
    )

    debt = current(map_company(facts(concepts), RULES), "long_term_debt", 2024)

    assert debt.value == dec(2000)


def test_non_current_notes_and_loans_add_the_current_portion() -> None:
    """Teva: LongTermNotesAndLoans is the non-current part (1.4.0)."""
    concepts = _debt(
        {
            "us-gaap:LongTermNotesAndLoans": [row("2024-12-31", 16000)],
            "us-gaap:LongTermDebtCurrent": [row("2024-12-31", 1760)],
        }
    )

    mapping = map_company(facts(concepts), RULES)

    assert current(mapping, "long_term_debt", 2024).is_fallback is False
    assert current(mapping, "total_debt", 2024).value == dec(17760)


def test_senior_long_term_notes_are_a_long_term_debt_fallback() -> None:
    """Equinix, Guidewire, Ligand tag only SeniorLongTermNotes (fact-rules 1.5.0)."""
    concepts = _debt({"us-gaap:SeniorLongTermNotes": [row("2024-12-31", 678)]})

    mapping = map_company(facts(concepts), RULES)

    debt = current(mapping, "long_term_debt", 2024)
    assert (debt.value, debt.is_fallback) == (dec(678), True)
    assert current(mapping, "total_debt", 2024).value == dec(678)


def test_non_current_convertible_debt_adds_its_current_portion() -> None:
    """WisdomTree: ConvertibleDebtNoncurrent plus ConvertibleNotesPayableCurrent (1.5.0)."""
    concepts = _debt(
        {
            "us-gaap:ConvertibleDebtNoncurrent": [row("2024-12-31", 804)],
            "us-gaap:ConvertibleNotesPayableCurrent": [row("2024-12-31", 150)],
        }
    )

    mapping = map_company(facts(concepts), RULES)

    assert current(mapping, "long_term_debt", 2024).is_fallback is False
    assert current(mapping, "total_debt", 2024).value == dec(954)
