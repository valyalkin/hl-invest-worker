"""Cover-page class facts streamed from a full XBRL instance (research R-211)."""

import tracemalloc
from datetime import date
from decimal import Decimal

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
