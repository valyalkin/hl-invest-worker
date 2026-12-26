"""Cover-page class facts streamed from a full XBRL instance (research R-211)."""

import tracemalloc
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from service.fundamentals.xbrl_instance import ClassFact, InstanceUnreadable, class_facts

HEAD = (
    b'<?xml version="1.0" encoding="utf-8"?>\n'
    b'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"'
    b' xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:dei="http://xbrl.sec.gov/dei/2024"'
    b' xmlns:us-gaap="http://fasb.org/us-gaap/2024" xmlns:goog="http://www.abc.xyz/20241231">\n'
)
TAIL = b"</xbrli:xbrl>\n"


def context(context_id: str, *, member: str | None, instant: str | None = None) -> bytes:
    segment = (
        '<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">'
        f"{member}</xbrldi:explicitMember></xbrli:segment>"
        if member
        else ""
    )
    period = (
        f"<xbrli:instant>{instant}</xbrli:instant>"
        if instant
        else "<xbrli:startDate>2024-01-01</xbrli:startDate>"
        "<xbrli:endDate>2024-12-31</xbrli:endDate>"
    )
    return (
        f'<xbrli:context id="{context_id}"><xbrli:entity>'
        f'<xbrli:identifier scheme="http://www.sec.gov/CIK">0001652044</xbrli:identifier>'
        f"{segment}</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>\n"
    ).encode()


def fact(name: str, context_id: str, value: str) -> bytes:
    unit = ' unitRef="shares" decimals="INF"' if name.endswith("Outstanding") else ""
    return f'<dei:{name} contextRef="{context_id}"{unit}>{value}</dei:{name}>\n'.encode()


ALPHABET_LIKE = (
    HEAD
    + context("cA", member="us-gaap:CommonClassAMember")
    + context("cC", member="us-gaap:CapitalClassCMember")
    + context("iA", member="us-gaap:CommonClassAMember", instant="2025-01-28")
    + context("iB", member="us-gaap:CommonClassBMember", instant="2025-01-28")
    + context("iC", member="us-gaap:CapitalClassCMember", instant="2025-01-28")
    + context("iAold", member="us-gaap:CommonClassAMember", instant="2024-01-25")
    + context("d", member=None)
    + fact("TradingSymbol", "cA", "GOOGL")
    + fact("SecurityExchangeName", "cA", "NASDAQ")
    + fact("TradingSymbol", "cC", "GOOG")
    + fact("SecurityExchangeName", "cC", "NASDAQ")
    + fact("EntityCommonStockSharesOutstanding", "iAold", "5900000000")
    + fact("EntityCommonStockSharesOutstanding", "iA", "5833000000")
    + fact("EntityCommonStockSharesOutstanding", "iB", "860000000")
    + fact("EntityCommonStockSharesOutstanding", "iC", "5469000000")
    + b'<us-gaap:Revenues contextRef="d" unitRef="usd">350018000000</us-gaap:Revenues>\n'
    + TAIL
)


def test_each_class_gets_its_shares_date_symbol_and_exchange() -> None:
    assert class_facts(ALPHABET_LIKE) == [
        ClassFact(
            "us-gaap:CapitalClassCMember",
            Decimal(5_469_000_000),
            date(2025, 1, 28),
            "GOOG",
            "NASDAQ",
        ),
        ClassFact(
            "us-gaap:CommonClassAMember",
            Decimal(5_833_000_000),
            date(2025, 1, 28),
            "GOOGL",
            "NASDAQ",
        ),
        # Unlisted: shares but no trading symbol.
        ClassFact(
            "us-gaap:CommonClassBMember", Decimal(860_000_000), date(2025, 1, 28), None, None
        ),
    ]


def test_a_single_class_filer_has_one_fact_without_a_member() -> None:
    document = (
        HEAD
        + context("i", member=None, instant="2025-01-17")
        + context("d", member=None)
        + fact("TradingSymbol", "d", "AAPL")
        + fact("EntityCommonStockSharesOutstanding", "i", "15037874000")
        + TAIL
    )

    assert class_facts(document) == [
        ClassFact(None, Decimal(15_037_874_000), date(2025, 1, 17), "AAPL", None)
    ]


def test_a_malformed_or_hostile_document_is_unreadable() -> None:
    with pytest.raises(InstanceUnreadable):
        class_facts(HEAD + b"<dei:TradingSymbol contextRef='x'>GOOGL")
    entity_bomb = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>'
    )
    with pytest.raises(InstanceUnreadable):
        class_facts(entity_bomb)


def test_a_thirty_megabyte_instance_stays_under_one_hundred_megabytes() -> None:
    filler = b"".join(
        context(f"f{i}", member=None, instant="2024-12-31")
        + f'<us-gaap:Revenues contextRef="f{i}" unitRef="usd">{i}</us-gaap:Revenues>\n'.encode()
        for i in range(60_000)
    )
    document = ALPHABET_LIKE.replace(TAIL, filler + TAIL)
    while len(document) < 30_000_000:
        document = document.replace(TAIL, filler + TAIL)

    tracemalloc.start()
    try:
        facts = class_facts(document)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert len(facts) == 3
    assert peak < 100_000_000


# Recorded cover pages (T068): the latest 10-K of Alphabet and Berkshire, and Visa's.
INSTANCES = Path(__file__).resolve().parents[3] / "fixtures" / "edgar" / "instances"


def recorded(cik: int) -> list[ClassFact]:
    # The latest recorded 10-K (the folders are accession numbers, sorted by filer and year).
    latest = max((INSTANCES / str(cik)).iterdir(), key=lambda p: (p.name[10:12], p.name))
    [document] = latest.glob("*.xml")
    return [f for f in class_facts(document.read_bytes()) if f.shares is not None]


def test_alphabet_recorded_10k_has_two_listed_classes_and_unlisted_class_b() -> None:
    assert recorded(1652044) == [
        ClassFact(
            "goog:CapitalClassCMember", Decimal(5_438_000_000), date(2026, 1, 28), "GOOG", "NASDAQ"
        ),
        ClassFact(
            "us-gaap:CommonClassAMember",
            Decimal(5_822_000_000),
            date(2026, 1, 28),
            "GOOGL",
            "NASDAQ",
        ),
        ClassFact(
            "us-gaap:CommonClassBMember", Decimal(837_000_000), date(2026, 1, 28), None, None
        ),
    ]


def test_berkshire_recorded_10k_names_its_classes_with_a_dot() -> None:
    assert recorded(1067983) == [
        ClassFact(
            "us-gaap:CommonClassAMember", Decimal(511_820), date(2026, 1, 31), "BRK.A", "NYSE"
        ),
        ClassFact(
            "us-gaap:CommonClassBMember", Decimal(1_389_605_139), date(2026, 1, 31), "BRK.B", "NYSE"
        ),
    ]


def test_listed_notes_carry_a_symbol_but_no_shares_and_are_not_classes() -> None:
    latest = max((INSTANCES / "1067983").iterdir(), key=lambda p: (p.name[10:12], p.name))
    every = class_facts(next(latest.glob("*.xml")).read_bytes())
    notes = [f for f in every if "Notes" in (f.member or "")]
    assert len(notes) == 8
    assert all(f.shares is None and f.trading_symbol for f in notes)


def test_visa_recorded_filing_has_class_a_listed_and_four_unlisted_classes() -> None:
    facts = recorded(1403161)
    assert [(f.member, f.trading_symbol) for f in facts] == [
        ("us-gaap:CommonClassAMember", "V"),
        ("us-gaap:CommonClassCMember", None),
        ("v:CommonClassB1Member", None),
        ("v:CommonClassB2Member", None),
        ("v:CommonClassB3Member", None),
    ]
    assert {f.as_of for f in facts} == {date(2026, 10, 29)}


def _debt_context(context_id: str, member: str) -> bytes:
    return (
        f'<xbrli:context id="{context_id}"><xbrli:entity>'
        '<xbrli:identifier scheme="http://www.sec.gov/CIK">0000014693</xbrli:identifier>'
        '<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:LongtermDebtTypeAxis">'
        f"{member}</xbrldi:explicitMember></xbrli:segment></xbrli:entity><xbrli:period>"
        "<xbrli:startDate>2025-09-01</xbrli:startDate><xbrli:endDate>2026-08-31</xbrli:endDate>"
        "</xbrli:period></xbrli:context>\n"
    ).encode()


def _one_listed_class(title: str, *, extra: bytes = b"") -> bytes:
    """Accenture's FY2026 cover page: the ticker and title carry no class member."""
    return (
        HEAD
        + context("d", member=None)
        + context("iA", member="us-gaap:CommonClassAMember", instant="2026-10-10")
        + context("iX", member="acn:CommonClassXMember", instant="2026-10-10")
        + extra
        + fact("Security12bTitle", "d", title)
        + fact("TradingSymbol", "d", "ACN")
        + fact("EntityCommonStockSharesOutstanding", "iA", "668722814")
        + fact("EntityCommonStockSharesOutstanding", "iX", "300673")
        + TAIL
    )


def _symbols(document: bytes) -> dict[str | None, str | None]:
    return {f.member: f.trading_symbol for f in class_facts(document) if f.shares is not None}


def test_an_unlabelled_ticker_goes_to_the_class_its_title_names() -> None:
    document = _one_listed_class("Class A ordinary shares, par value $0.0000225 per share")

    assert _symbols(document) == {
        "acn:CommonClassXMember": None,
        "us-gaap:CommonClassAMember": "ACN",
    }


def test_an_unlabelled_ticker_whose_title_names_no_class_present_stays_unassigned() -> None:
    document = _one_listed_class("Class B common stock")

    assert set(_symbols(document).values()) == {None}


def test_an_unlabelled_ticker_without_a_class_letter_goes_to_an_only_class() -> None:
    document = (
        HEAD
        + context("d", member=None)
        + context("i", member="us-gaap:CommonStockMember", instant="2026-02-01")
        + fact("Security12bTitle", "d", "Common Stock")
        + fact("TradingSymbol", "d", "XYZ")
        + fact("EntityCommonStockSharesOutstanding", "i", "1000")
        + TAIL
    )

    assert _symbols(document) == {"us-gaap:CommonStockMember": "XYZ"}


OTHER_A = "us-gaap:CommonClassAMember"


def _common_beside_class(title: str, other: str) -> bytes:
    """Regeneron's FY2025 cover page: one untagged ticker, a plain common class and another."""
    return (
        HEAD
        + context("d", member=None)
        + context("iS", member="us-gaap:CommonStockMember", instant="2026-02-01")
        + context("iO", member=other, instant="2026-02-01")
        + fact("Security12bTitle", "d", title)
        + fact("TradingSymbol", "d", "REGN")
        + fact("EntityCommonStockSharesOutstanding", "iS", "100000000")
        + fact("EntityCommonStockSharesOutstanding", "iO", "1800000")
        + TAIL
    )


def test_an_unlabelled_common_ticker_goes_to_the_plain_common_class() -> None:
    document = _common_beside_class("Common Stock, par value $.001 per share", OTHER_A)

    assert _symbols(document) == {"us-gaap:CommonStockMember": "REGN", OTHER_A: None}


def test_an_unlabelled_ticker_titled_otherwise_is_not_given_to_plain_common() -> None:
    document = _common_beside_class("Depositary shares", OTHER_A)

    assert set(_symbols(document).values()) == {None}


def test_an_unlabelled_common_ticker_beside_two_lettered_classes_stays_unassigned() -> None:
    document = (
        HEAD
        + context("d", member=None)
        + context("iA", member="us-gaap:CommonClassAMember", instant="2026-02-01")
        + context("iB", member="us-gaap:CommonClassBMember", instant="2026-02-01")
        + fact("Security12bTitle", "d", "Common Stock")
        + fact("TradingSymbol", "d", "DKS")
        + fact("EntityCommonStockSharesOutstanding", "iA", "60000000")
        + fact("EntityCommonStockSharesOutstanding", "iB", "20000000")
        + TAIL
    )

    assert set(_symbols(document).values()) == {None}


def test_a_listed_note_on_another_axis_is_not_taken_for_the_class_ticker() -> None:
    note = _debt_context("n", "bfb:NotesDue2028Member")
    document = (
        HEAD
        + context("iA", member="us-gaap:CommonClassAMember", instant="2026-06-01")
        + context("iB", member="us-gaap:CommonClassBMember", instant="2026-06-01")
        + note
        + fact("Security12bTitle", "n", "2.600% Notes due 2028 Class A")
        + fact("TradingSymbol", "n", "BF28")
        + fact("EntityCommonStockSharesOutstanding", "iA", "168480849")
        + fact("EntityCommonStockSharesOutstanding", "iB", "290383416")
        + TAIL
    )

    assert set(_symbols(document).values()) == {None}


def test_a_labelled_class_ticker_is_never_overridden() -> None:
    document = (
        HEAD
        + context("d", member=None)
        + context("cA", member="us-gaap:CommonClassAMember")
        + context("iA", member="us-gaap:CommonClassAMember", instant="2026-02-01")
        + context("iB", member="us-gaap:CommonClassBMember", instant="2026-02-01")
        + fact("TradingSymbol", "cA", "AAA")
        + fact("Security12bTitle", "d", "Class B common stock")
        + fact("TradingSymbol", "d", "BBB")
        + fact("EntityCommonStockSharesOutstanding", "iA", "10")
        + fact("EntityCommonStockSharesOutstanding", "iB", "20")
        + TAIL
    )

    assert _symbols(document) == {
        "us-gaap:CommonClassAMember": "AAA",
        "us-gaap:CommonClassBMember": None,
    }


def test_a_company_wide_count_takes_the_ticker_titled_common_stock() -> None:
    """American Financial's FY2025 cover page: one count, tickers for its stock and debentures."""
    document = (
        HEAD
        + context("i", member=None, instant="2026-02-13")
        + context("cS", member="us-gaap:CommonStockMember")
        + context("cB", member="afg:SubordinatedDebenturesDueInMarch2059Member")
        + fact("Security12bTitle", "cS", "Common Stock")
        + fact("TradingSymbol", "cS", "AFG")
        + fact("Security12bTitle", "cB", "5.875% Subordinated Debentures due March 30, 2059")
        + fact("TradingSymbol", "cB", "AFGB")
        + fact("EntityCommonStockSharesOutstanding", "i", "83298833")
        + TAIL
    )

    assert _symbols(document) == {None: "AFG"}


def test_a_company_wide_count_with_two_common_tickers_stays_unassigned() -> None:
    document = (
        HEAD
        + context("i", member=None, instant="2016-02-13")
        + context("cA", member="us-gaap:CommonClassAMember")
        + context("cB", member="us-gaap:CommonClassBMember")
        + fact("Security12bTitle", "cA", "Class A Common Stock")
        + fact("TradingSymbol", "cA", "BRK.A")
        + fact("Security12bTitle", "cB", "Class B Common Stock")
        + fact("TradingSymbol", "cB", "BRK.B")
        + fact("EntityCommonStockSharesOutstanding", "i", "1643000")
        + TAIL
    )

    assert _symbols(document) == {None: None}
