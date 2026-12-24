"""Cover-page share-class facts from a full XBRL instance (research R-211). Pure: bytes in.

Streams the document with `iterparse` and clears each element once read, so a 30 MB instance
stays far under 100 MB. Reads, per `us-gaap:StatementClassOfStockAxis` member:
`dei:EntityCommonStockSharesOutstanding` (with its context date), `dei:TradingSymbol` and
`dei:SecurityExchangeName`. Facts without a class member are kept under member None.
"""

import io
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import iterparse

from error.exceptions import SystemException

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
DEI_PREFIX = "{http://xbrl.sec.gov/dei/"
CLASS_AXIS = "StatementClassOfStockAxis"
SHARES = "EntityCommonStockSharesOutstanding"
SYMBOL = "TradingSymbol"
EXCHANGE = "SecurityExchangeName"
WANTED = frozenset({SHARES, SYMBOL, EXCHANGE})


@dataclass(frozen=True)
class _Context:
    member: str | None  # e.g. us-gaap:CommonClassAMember, as written in the document
    on: date | None  # instant, or the end of a duration
    start: date | None = None  # durations only
    dimensions: int = 0  # explicit members of any axis


@dataclass(frozen=True)
class DurationValue:
    """One value of a duration concept for one class (003 R-211, per-class diluted shares)."""

    start: date
    end: date
    value: Decimal


@dataclass(frozen=True)
class ClassFact:
    member: str | None
    shares: Decimal | None
    as_of: date | None
    trading_symbol: str | None
    exchange: str | None


class InstanceUnreadable(SystemException):
    """The document is not a well-formed XBRL instance."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _context(element: Element) -> _Context:
    member = None
    dimensions = 0
    for explicit in element.iter(f"{XBRLDI}explicitMember"):
        dimensions += 1
        if _local(explicit.get("dimension", "")) == CLASS_AXIS or explicit.get(
            "dimension", ""
        ).endswith(f":{CLASS_AXIS}"):
            member = (explicit.text or "").strip() or None
    period = element.find(f"{XBRLI}period")
    on = start = None
    if period is not None:
        begin = period.find(f"{XBRLI}startDate")
        if begin is not None and begin.text:
            start = date.fromisoformat(begin.text.strip()[:10])
        node = period.find(f"{XBRLI}instant")
        if node is None:
            node = period.find(f"{XBRLI}endDate")
        if node is not None and node.text:
            on = date.fromisoformat(node.text.strip()[:10])
    return _Context(member=member, on=on, start=start, dimensions=dimensions)


def _events(document: bytes) -> Iterator[tuple[str, Element]]:
    try:
        yield from iterparse(io.BytesIO(document), events=("start", "end"))
    except (ParseError, DefusedXmlException) as exc:
        raise InstanceUnreadable("the XBRL instance is not well-formed or safe XML") from exc


def class_facts(document: bytes) -> list[ClassFact]:
    """One entry per class member that has any of the three facts, in member order."""
    contexts: dict[str, _Context] = {}
    raw: list[tuple[str, str, str]] = []  # (local name, context id, text)
    depth = 0
    root: Element | None = None
    for event, element in _events(document):
        if event == "start":
            if root is None:
                root = element
            depth += 1
            continue
        depth -= 1
        if element.tag == f"{XBRLI}context":
            contexts[element.get("id", "")] = _context(element)
        elif element.tag.startswith(DEI_PREFIX) and _local(element.tag) in WANTED:
            raw.append(
                (_local(element.tag), element.get("contextRef", ""), (element.text or "").strip())
            )
        if depth == 1 and root is not None:
            root.clear()  # a top-level element is done: drop it and everything read so far
    return _merge(raw, contexts)


def _merge(raw: list[tuple[str, str, str]], contexts: dict[str, _Context]) -> list[ClassFact]:
    shares: dict[str | None, tuple[Decimal, date | None]] = {}
    symbols: dict[str | None, str] = {}
    exchanges: dict[str | None, str] = {}
    for name, context_id, text in raw:
        context = contexts.get(context_id, _Context(member=None, on=None))
        if name == SHARES:
            try:
                value = Decimal(text)
            except InvalidOperation:
                continue
            known = shares.get(context.member)
            if known is None or (context.on or date.min) > (known[1] or date.min):
                shares[context.member] = (value, context.on)
        elif name == SYMBOL and text:
            symbols.setdefault(context.member, text)
        elif name == EXCHANGE and text:
            exchanges.setdefault(context.member, text)
    members = sorted(
        set(shares) | set(symbols) | set(exchanges), key=lambda m: (m is not None, m or "")
    )
    return [
        ClassFact(
            member=member,
            shares=shares[member][0] if member in shares else None,
            as_of=shares[member][1] if member in shares else None,
            trading_symbol=symbols.get(member),
            exchange=exchanges.get(member),
        )
        for member in members
    ]


def class_durations(document: bytes, concept: str, member: str | None) -> list[DurationValue]:
    """Every value of [concept] (by local name, any namespace) over a duration whose only
    dimension is the class [member]; with [member] None, the values with no dimension at all.
    One per (start, end): the first in document order."""
    contexts: dict[str, _Context] = {}
    raw: list[tuple[str, str]] = []  # (context id, text)
    depth = 0
    root: Element | None = None
    for event, element in _events(document):
        if event == "start":
            if root is None:
                root = element
            depth += 1
            continue
        depth -= 1
        if element.tag == f"{XBRLI}context":
            contexts[element.get("id", "")] = _context(element)
        elif _local(element.tag) == concept and element.get("contextRef"):
            raw.append((element.get("contextRef", ""), (element.text or "").strip()))
        if depth == 1 and root is not None:
            root.clear()
    found: dict[tuple[date, date], DurationValue] = {}
    for context_id, text in raw:
        context = contexts.get(context_id)
        if context is None or context.start is None or context.on is None:
            continue
        wanted = (
            context.dimensions == 0
            if member is None
            else (context.dimensions == 1 and context.member == member)
        )
        if not wanted:
            continue
        try:
            value = Decimal(text)
        except InvalidOperation:
            continue
        found.setdefault(
            (context.start, context.on), DurationValue(context.start, context.on, value)
        )
    return sorted(found.values(), key=lambda v: (v.end, v.start))
