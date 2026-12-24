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
