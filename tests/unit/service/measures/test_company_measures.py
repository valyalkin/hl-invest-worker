"""Golden tests for company market cap and enterprise value: single share class (T029) and several
classes (T069), research R-210, FR-008, FR-008a."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from config.edgar import PROJECT_ROOT
from model.domain.class_share import ClassCount
from model.domain.corporate_action import Split
from model.domain.fact import StoredValue
from model.domain.market_measure import EvReason, EvStatus
from model.domain.period import Period, PeriodKind
from model.rules.market_rules import ClassConversion, load_market_rules
from model.rules.universe_rules import Scorecard
from service.measures.company_measures import CompanyInputs, compute_company_measure
from service.measures.share_counts import (
    latest_class_counts,
    latest_filed,
    single_class_shares,
)

RULES = load_market_rules(PROJECT_ROOT / "rules")
NO_DEFAULT = RULES.model_copy(update={"unlisted_common_default": False})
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
    assert row.rules_version == "market-rules@1.6.0"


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


# ---------------------------------------------------------------- several classes (T069, US2)

ALPHABET_10K = "0001652044-25-000014"
GOOGL_CLOSE = Decimal("190.00")
GOOG_CLOSE = Decimal("191.50")


def class_count(
    member: str | None,
    symbol: str | None,
    shares: int,
    *,
    accession: str = ALPHABET_10K,
    filed: date = date(2025, 2, 4),
    as_of: date = date(2025, 1, 28),
) -> ClassCount:
    return ClassCount(
        accession=accession,
        filed_on=filed,
        member=member,
        trading_symbol=symbol,
        shares=shares,
        as_of=as_of,
    )


ALPHABET_CLASSES = (
    class_count("us-gaap:CommonClassAMember", "GOOGL", 5_833_000_000),
    class_count("us-gaap:CommonClassBMember", None, 860_000_000),
    class_count("us-gaap:CapitalClassCMember", "GOOG", 5_469_000_000),
)
GOOGLE_B_TO_A = ClassConversion(
    cik=1652044,
    member="us-gaap:CommonClassBMember",
    converts_to="GOOGL",
    ratio=Decimal(1),
    source="Alphabet 10-K",
)


def multi(
    counts: tuple[ClassCount, ...],
    conversions: tuple[ClassConversion, ...] = (),
    class_splits: dict[str, list[Split]] | None = None,
) -> CompanyInputs:
    return CompanyInputs(
        company_id=COMPANY,
        primary_listing_id=LISTING,
        scorecard=Scorecard.GENERAL,
        shares=[],
        total_debt=[],
        cash=[],
        splits=[],
        class_counts=counts,
        class_splits=class_splits or {},
        conversions=conversions,
    )


def test_alphabet_sums_its_listed_classes_and_class_b_through_its_conversion() -> None:
    measure = compute_company_measure(
        multi(ALPHABET_CLASSES, (GOOGLE_B_TO_A,)),
        T,
        GOOGL_CLOSE,
        RULES,
        {"GOOGL": GOOGL_CLOSE, "GOOG": GOOG_CLOSE},
    )

    # 5,833,000,000 x 190.00 + 860,000,000 x 1 x 190.00 + 5,469,000,000 x 191.50
    assert measure.market_cap == Decimal("2318983500000.00")
    assert not measure.market_cap_partial
    assert measure.missing_classes == ()
    assert measure.shares_as_of == date(2025, 1, 28)
    assert measure.shares_accessions == (ALPHABET_10K,)


def test_berkshire_values_each_class_at_its_own_close() -> None:
    counts = (
        class_count("us-gaap:CommonClassAMember", "BRK-A", 552_000, accession="B"),
        class_count("us-gaap:CommonClassBMember", "BRK-B", 1_313_000_000, accession="B"),
    )

    measure = compute_company_measure(
        multi(counts),
        T,
        Decimal("480.10"),
        RULES,
        {"BRK-A": Decimal("720000.00"), "BRK-B": Decimal("480.10")},
    )

    # 552,000 x 720,000.00 + 1,313,000,000 x 480.10
    assert measure.market_cap == Decimal("1027811300000.00")
    assert not measure.market_cap_partial


def test_without_the_default_an_unlisted_class_without_a_rule_is_left_out_and_named() -> None:
    measure = compute_company_measure(
        multi(ALPHABET_CLASSES),
        T,
        GOOGL_CLOSE,
        NO_DEFAULT,
        {"GOOGL": GOOGL_CLOSE, "GOOG": GOOG_CLOSE},
    )

    # Class B has no rule: 5,833,000,000 x 190.00 + 5,469,000,000 x 191.50
    assert measure.market_cap == Decimal("2155583500000.00")
    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CommonClassBMember",)


def test_each_class_count_is_put_on_the_day_basis_by_its_own_splits() -> None:
    split = Split(listing_id=LISTING, effective_date=date(2025, 6, 2), numerator=2, denominator=1)
    counts = (class_count("us-gaap:CommonClassAMember", "GOOGL", 1_000),)

    measure = compute_company_measure(
        multi(counts, class_splits={"GOOGL": [split]}),
        T,
        Decimal(10),
        RULES,
        {"GOOGL": Decimal(10)},
    )

    assert measure.market_cap == Decimal("20000.00")  # 1,000 x 2 x 10.00


def test_before_any_class_counts_a_multi_class_company_has_no_market_cap() -> None:
    # A company-wide total priced as one class would be wrong (Berkshire's total is in class A
    # equivalents), so the day has no market cap, total or not (T111 finding).
    counts = (class_count("us-gaap:CommonClassAMember", "GOOGL", 1_000, filed=date(2027, 2, 1)),)
    with_total = multi(counts).model_copy(update={"shares": [SHARES_2025]})

    for inputs in (with_total, multi(counts)):
        measure = compute_company_measure(inputs, T, Decimal(10), RULES, {"GOOGL": Decimal(10)})
        assert measure.market_cap is None
        assert not measure.market_cap_partial
        assert measure.ev_reason is EvReason.NO_MARKET_CAP


def test_a_class_row_without_a_symbol_takes_its_ticker_from_a_later_filing() -> None:
    # Pre-2019 cover pages: shares per class member, no trading symbol.
    old = (
        class_count(
            "us-gaap:CommonClassAMember", None, 1_600, accession="old", filed=date(2015, 3, 1)
        ),
        class_count(
            "us-gaap:CommonClassBMember", None, 1_200_000, accession="old", filed=date(2015, 3, 1)
        ),
    )
    later = (
        class_count(
            "us-gaap:CommonClassAMember", "BRK-A", 500, accession="new", filed=date(2027, 3, 1)
        ),
        class_count(
            "us-gaap:CommonClassBMember",
            "BRK-B",
            1_000_000,
            accession="new",
            filed=date(2027, 3, 1),
        ),
    )

    measure = compute_company_measure(
        multi(old + later),
        T,
        Decimal("100.00"),
        RULES,
        {"BRK-A": Decimal("150000.00"), "BRK-B": Decimal("100.00")},
    )

    # The 2015 counts at today's closes: 1,600 x 150,000 + 1,200,000 x 100 (no 2027 value used)
    assert measure.market_cap == Decimal("360000000.00")
    assert not measure.market_cap_partial
    assert measure.shares_accessions == ("old",)


def test_a_member_less_count_is_not_priced_as_one_class_when_several_are_listed() -> None:
    counts = (class_count(None, None, 1_600, accession="old", filed=date(2015, 3, 1)),)

    measure = compute_company_measure(
        multi(counts),
        T,
        Decimal("100.00"),
        RULES,
        {"BRK-A": Decimal("150000.00"), "BRK-B": Decimal("100.00")},
    )
    single = compute_company_measure(
        multi(counts), T, Decimal("100.00"), RULES, {"V": Decimal("100.00")}
    )

    assert measure.market_cap is None
    assert measure.market_cap_partial
    assert measure.missing_classes == ("unknown",)
    assert single.market_cap == Decimal("160000.00")  # one listed class: the primary close


def test_the_latest_filing_on_or_before_the_day_is_used() -> None:
    old = class_count("m", "GOOGL", 100, accession="old", filed=date(2024, 2, 1))
    new = class_count("m", "GOOGL", 200, accession="new", filed=date(2026, 2, 1))
    future = class_count("m", "GOOGL", 300, accession="future", filed=date(2027, 2, 1))

    assert latest_class_counts([old, new, future], T) == [new]
    assert latest_class_counts([future], T) == []


def test_a_listed_class_without_a_close_that_day_makes_it_partial() -> None:
    measure = compute_company_measure(
        multi(ALPHABET_CLASSES, (GOOGLE_B_TO_A,)), T, GOOGL_CLOSE, RULES, {"GOOGL": GOOGL_CLOSE}
    )

    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CapitalClassCMember",)


def test_a_cover_page_symbol_matches_its_listing_ignoring_punctuation() -> None:
    """Brown-Forman files `BFA`/`BFB`; the listings are `BF-A`/`BF-B`."""
    counts = (
        class_count("us-gaap:CommonClassAMember", "BFA", 168_480_849),
        class_count("us-gaap:NonvotingCommonStockMember", "BFB", 290_383_416),
    )

    measure = compute_company_measure(
        multi(counts),
        T,
        Decimal("30.00"),
        RULES,
        {"BF-A": Decimal("31.00"), "BF-B": Decimal("30.00")},
    )

    assert not measure.market_cap_partial
    assert measure.market_cap == Decimal("13934408799.00")  # 168,480,849 x 31 + 290,383,416 x 30


HSY_CLOSE = Decimal("174.74")
HERSHEY = (
    class_count("us-gaap:CommonStockMember", "HSY", 148_000_000),
    class_count("us-gaap:CommonClassBMember", None, 60_600_000),
)


def test_the_rules_count_an_unlisted_common_class_at_the_listed_price() -> None:
    assert RULES.unlisted_common_default


def test_an_unlisted_common_class_counts_one_for_one_at_the_primary_close() -> None:
    measure = compute_company_measure(multi(HERSHEY), T, HSY_CLOSE, RULES, {"HSY": HSY_CLOSE})

    # (148,000,000 + 60,600,000) x 174.74
    assert measure.market_cap == Decimal("36450764000.00")
    assert not measure.market_cap_partial
    assert measure.assumed_classes == ("us-gaap:CommonClassBMember",)


def test_a_conversion_rule_wins_over_the_default() -> None:
    measure = compute_company_measure(
        multi(ALPHABET_CLASSES, (GOOGLE_B_TO_A,)),
        T,
        GOOGL_CLOSE,
        RULES,
        {"GOOGL": GOOGL_CLOSE, "GOOG": GOOG_CLOSE},
    )

    assert measure.assumed_classes == ()


def test_with_one_listing_and_no_class_matched_every_common_class_is_assumed() -> None:
    """Dick's: an unlettered "Common Stock" ticker beside class A and class B."""
    counts = (
        class_count("us-gaap:CommonClassAMember", None, 60_000_000),
        class_count("us-gaap:CommonClassBMember", None, 20_000_000),
    )

    measure = compute_company_measure(
        multi(counts), T, Decimal("200.00"), RULES, {"DKS": Decimal("200.00")}
    )

    assert measure.market_cap == Decimal("16000000000.00")
    assert measure.assumed_classes == ("us-gaap:CommonClassAMember", "us-gaap:CommonClassBMember")


def test_an_unmatched_class_is_not_assumed_while_a_live_listing_is_unmatched() -> None:
    """With BRK-A unmatched, its count could be BRK-A's: pricing it at BRK-B would be wrong."""
    counts = (
        class_count("us-gaap:CommonClassAMember", None, 552_000),
        class_count("us-gaap:CommonClassBMember", "BRK-B", 1_313_000_000),
    )

    measure = compute_company_measure(
        multi(counts),
        T,
        Decimal("480.10"),
        RULES,
        {"BRK-A": Decimal("720000.00"), "BRK-B": Decimal("480.10")},
    )

    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CommonClassAMember",)
    assert measure.assumed_classes == ()


def test_an_excluded_class_is_left_out() -> None:
    inputs = multi(HERSHEY).model_copy(update={"exclusions": ("us-gaap:CommonClassBMember",)})

    measure = compute_company_measure(inputs, T, HSY_CLOSE, RULES, {"HSY": HSY_CLOSE})

    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CommonClassBMember",)
    assert measure.assumed_classes == ()


def test_a_preferred_class_is_never_assumed() -> None:
    counts = (
        class_count("bsm:CommonUnitsMember", "BSM", 200_000_000),
        class_count("bsm:CumulativeConvertiblePreferredUnitsMember", None, 5_000_000),
    )

    measure = compute_company_measure(
        multi(counts), T, Decimal("15.00"), RULES, {"BSM": Decimal("15.00")}
    )

    assert measure.market_cap_partial
    assert measure.missing_classes == ("bsm:CumulativeConvertiblePreferredUnitsMember",)


def test_visas_classes_are_excluded_from_the_default() -> None:
    visa = {e.member for e in RULES.unlisted_class_exclusions if e.cik == 1403161}

    assert {"us-gaap:CommonClassBMember", "us-gaap:CommonClassCMember"} <= visa


def test_an_old_cover_ticker_is_paired_with_the_one_unmatched_listing() -> None:
    """EchoStar's cover page still files `SATS` for class A; the listing is `ECHO`."""
    counts = (
        class_count("us-gaap:CommonClassAMember", "SATS", 157_527_391),
        class_count("us-gaap:CommonClassBMember", None, 131_348_468),
    )

    measure = compute_company_measure(
        multi(counts), T, Decimal("50.00"), RULES, {"ECHO": Decimal("50.00")}
    )

    assert not measure.market_cap_partial
    assert measure.market_cap == Decimal("14443792950.00")  # (157,527,391 + 131,348,468) x 50
    assert measure.assumed_classes == ("us-gaap:CommonClassBMember",)


def test_an_old_cover_ticker_pairs_with_a_listing_beside_matched_classes() -> None:
    counts = (
        class_count("us-gaap:CommonClassAMember", "OLDA", 1_000),
        class_count("us-gaap:CommonClassBMember", "XB", 2_000),
    )

    measure = compute_company_measure(
        multi(counts), T, Decimal("10.00"), RULES, {"XA": Decimal("10.00"), "XB": Decimal("4.00")}
    )

    assert not measure.market_cap_partial
    assert measure.market_cap == Decimal("18000.00")  # 1,000 x 10 + 2,000 x 4


def test_two_unmatched_cover_tickers_are_not_guessed() -> None:
    """Liberty's old tracking classes: several cover tickers name no live listing."""
    counts = (
        class_count("us-gaap:CommonClassAMember", "FWONA", 1_000),
        class_count("lmca:BravesCommonClassMember", "BATRA", 500),
        class_count("lmca:SiriusCommonClassMember", "LSXMA", 700),
    )

    measure = compute_company_measure(
        multi(counts),
        T,
        Decimal("10.00"),
        RULES,
        {"FWONA": Decimal("10.00"), "FWONK": Decimal("9.00")},
    )

    assert measure.market_cap_partial
    assert set(measure.missing_classes) == {
        "lmca:BravesCommonClassMember",
        "lmca:SiriusCommonClassMember",
    }


def test_a_cover_ticker_without_a_close_is_not_paired_with_a_matched_listing() -> None:
    """Moog: `MOG-B` has no close that day; `MOG-A` is already class A's."""
    counts = (
        class_count("us-gaap:CommonClassAMember", "MOG-A", 28_000_000),
        class_count("us-gaap:CommonClassBMember", "MOG-B", 3_000_000),
    )

    measure = compute_company_measure(
        multi(counts), T, Decimal("200.00"), RULES, {"MOG-A": Decimal("200.00")}
    )

    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CommonClassBMember",)


META_COUNTS = (
    class_count("us-gaap:CommonClassAMember", "META", 2_187_177_748),
    class_count("us-gaap:CommonClassBMember", None, 342_377_716),
)
META_CLOSES = {"META": Decimal("660.00"), "METAM": Decimal("57.72")}


def test_a_listing_that_is_not_a_class_is_left_out_of_the_matching() -> None:
    inputs = multi(META_COUNTS).model_copy(update={"non_class_tickers": ("METAM",)})

    measure = compute_company_measure(inputs, T, Decimal("660.00"), RULES, META_CLOSES)

    assert not measure.market_cap_partial
    # (2,187,177,748 + 342,377,716) x 660
    assert measure.market_cap == Decimal("1669506606240.00")
    assert measure.assumed_classes == ("us-gaap:CommonClassBMember",)


def test_without_the_rule_metas_second_listing_keeps_class_b_out() -> None:
    measure = compute_company_measure(multi(META_COUNTS), T, Decimal("660.00"), RULES, META_CLOSES)

    assert measure.market_cap_partial
    assert measure.missing_classes == ("us-gaap:CommonClassBMember",)


def test_the_rules_name_metam_as_not_a_meta_share_class() -> None:
    assert {(n.cik, n.ticker) for n in RULES.non_class_listings} >= {(1326801, "METAM")}


DEBT_2011 = fact(
    "total_debt",
    "2940210000",
    end=date(2011, 12, 31),
    filed=date(2012, 2, 29),
    fiscal_year=2011,
    accession="0001-12-000001",
)
CASH_2011 = fact(
    "cash",
    "40631000",
    end=date(2011, 12, 31),
    filed=date(2012, 2, 29),
    fiscal_year=2011,
    accession="0001-12-000001",
)
MIXED_YEARS = RULES.model_copy(update={"ev_same_fiscal_year": False})


def test_debt_older_than_the_cash_is_not_reported_never_mixed() -> None:
    """Digital Realty: its debt line ends in fiscal 2011, its cash goes on to 2025 (T117)."""
    row = compute_company_measure(inputs(debt=[DEBT_2011]), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_TOTAL_DEBT)
    assert row.enterprise_value is None
    assert (row.debt_fiscal_year, row.cash_fiscal_year) == (2011, 2025)


def test_cash_older_than_the_debt_is_not_reported() -> None:
    row = compute_company_measure(inputs(cash=[CASH_2011]), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_CASH)


def test_before_1_5_0_debt_and_cash_of_different_years_were_mixed() -> None:
    row = compute_company_measure(inputs(debt=[DEBT_2011]), T, Decimal("100"), MIXED_YEARS)

    assert row.ev_status is EvStatus.VALUE
    assert row.enterprise_value == Decimal("100000000.00") + Decimal("2940210000") - Decimal(
        "5000000"
    )


def debt_free(
    since: int,
    *,
    debt: list[StoredValue] | None = None,
    cash: list[StoredValue] | None = None,
    shares: list[StoredValue] | None = None,
) -> CompanyInputs:
    return inputs(debt=debt, cash=cash, shares=shares).model_copy(update={"debt_free_since": since})


def test_a_reviewed_debt_free_company_counts_a_missing_debt_as_zero() -> None:
    """Copart: no debt fact from fiscal 2024 on (market-rules 1.6.0)."""
    row = compute_company_measure(debt_free(2024, debt=[]), T, Decimal("100"), RULES)

    assert row.ev_status is EvStatus.VALUE
    assert row.enterprise_value == Decimal("100000000.00") - Decimal("5000000")
    assert (row.total_debt, row.debt_fiscal_year, row.debt_reviewed_none) == (
        Decimal(0),
        2025,
        True,
    )


def test_a_reviewed_debt_free_company_replaces_an_older_debt_year() -> None:
    row = compute_company_measure(debt_free(2024, debt=[DEBT_2011]), T, Decimal("100"), RULES)

    assert row.ev_status is EvStatus.VALUE
    assert row.debt_reviewed_none
    assert row.total_debt == 0


def test_a_debt_fact_for_the_cash_year_always_wins() -> None:
    row = compute_company_measure(debt_free(2024), T, Decimal("100"), RULES)

    assert not row.debt_reviewed_none
    assert row.total_debt == DEBT_2025.value


def test_before_the_reviewed_year_a_missing_debt_stays_unavailable() -> None:
    row = compute_company_measure(debt_free(2026, debt=[]), T, Decimal("100"), RULES)

    assert (row.ev_status, row.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_TOTAL_DEBT)
    assert not row.debt_reviewed_none


def test_reviewed_debt_free_still_needs_cash_and_a_market_cap() -> None:
    no_cash = compute_company_measure(debt_free(2024, debt=[], cash=[]), T, Decimal("100"), RULES)
    no_cap = compute_company_measure(debt_free(2024, debt=[], shares=[]), T, Decimal("100"), RULES)

    assert (no_cash.ev_status, no_cash.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_TOTAL_DEBT)
    assert (no_cap.ev_status, no_cap.ev_reason) == (EvStatus.UNAVAILABLE, EvReason.NO_MARKET_CAP)
    assert no_cap.debt_reviewed_none
    assert no_cap.total_debt == 0


def test_a_reviewed_debt_free_bank_is_still_not_meaningful() -> None:
    row = compute_company_measure(
        debt_free(2024, debt=[]).model_copy(update={"scorecard": Scorecard.BANK}),
        T,
        Decimal("100"),
        RULES,
    )

    assert (row.ev_status, row.ev_reason) == (EvStatus.NOT_MEANINGFUL, EvReason.BANK)
