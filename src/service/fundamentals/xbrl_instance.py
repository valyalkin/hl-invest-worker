"""Cover-page share-class facts from a full XBRL instance (research R-211). Pure: bytes in.

Streams the document with `iterparse` and clears each element once read, so a 30 MB instance
stays far under 100 MB. Reads, per `us-gaap:StatementClassOfStockAxis` member:
`dei:EntityCommonStockSharesOutstanding` (with its context date), `dei:TradingSymbol` and
`dei:SecurityExchangeName`. Facts without a class member are kept under member None.

A filer with one registered class often tags its ticker with no class member at all (Accenture:
`ACN` next to "Class A ordinary shares", while the share counts are per class). Then the one
undimensioned ticker is given to the class its `dei:Security12bTitle` names ("Class A" →
`...ClassAMember`), or to the only class with a share count; with no unique match it stays
unassigned.
A company-wide count (no class member) next to tickers tagged per security (American Financial:
`AFG` for "Common Stock", `AFGB` for its debentures) takes the one ticker whose title is common
or ordinary stock. A ticker tagged on another axis (listed notes) never counts as undimensioned.
"""

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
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
TITLE = "Security12bTitle"
WANTED = frozenset({SHARES, SYMBOL, EXCHANGE, TITLE})
_TITLE_CLASS = re.compile(r"\bclass\s+([A-Z])\b", re.IGNORECASE)
_EQUITY = re.compile(r"\b(common|ordinary)\b", re.IGNORECASE)
_NOT_EQUITY = re.compile(
    r"\b(notes?|debentures?|bonds?|preferred|depositary|warrants?|units?|rights?)\b", re.IGNORECASE
)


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


@dataclass
class _Cover:
    shares: dict[str | None, tuple[Decimal, date | None]] = field(default_factory=dict)
    symbols: dict[str | None, str] = field(default_factory=dict)
    exchanges: dict[str | None, str] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    plain_symbols: list[str] = field(default_factory=list)  # tagged with no dimension at all
    plain_titles: list[str] = field(default_factory=list)

    def add(self, name: str, context: _Context, text: str) -> None:
        if name == SHARES:
            self._add_shares(context, text)
        elif not text:
            return
        elif name == SYMBOL:
            self.symbols.setdefault(context.member, text)
            if context.dimensions == 0:
                self.plain_symbols.append(text)
        elif name == TITLE:
            if context.member is None:
                self.plain_titles.append(text)
            else:
                self.titles.setdefault(context.member, text)
        elif name == EXCHANGE:
            self.exchanges.setdefault(context.member, text)

    def _add_shares(self, context: _Context, text: str) -> None:
        try:
            value = Decimal(text)
        except InvalidOperation:
            return
        known = self.shares.get(context.member)
        if known is None or (context.on or date.min) > (known[1] or date.min):
            self.shares[context.member] = (value, context.on)

    def place_untagged_symbols(self) -> None:
        classes = [m for m in self.shares if m is not None]
        if len(set(self.plain_symbols)) == 1 and not any(m in self.symbols for m in classes):
            owner = _titled_class(self.plain_titles, classes)
            if owner is not None:
                self.symbols[owner] = self.plain_symbols[0]
        if not classes and None in self.shares and None not in self.symbols:
            common = {
                symbol
                for member, symbol in self.symbols.items()
                if member is not None
                and member not in self.shares
                and _is_common(self.titles.get(member))
            }
            if len(common) == 1:
                self.symbols[None] = common.pop()


def _merge(raw: list[tuple[str, str, str]], contexts: dict[str, _Context]) -> list[ClassFact]:
    cover = _Cover()
    for name, context_id, text in raw:
        context = contexts.get(context_id, _Context(member=None, on=None))
        if context.member is None and context.dimensions > 0 and name != SHARES:
            continue  # tagged on another axis (listed notes): not a class, not the company
        cover.add(name, context, text)
    cover.place_untagged_symbols()
    shares, symbols, exchanges = cover.shares, cover.symbols, cover.exchanges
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


def _titled_class(titles: list[str], classes: list[str]) -> str | None:
    """The class an undimensioned ticker belongs to: the one its title names by letter, else the
    only class there is, else, for a title like "Common Stock" with no letter, the one class
    tagged plain common stock (Regeneron's listed stock beside its unlisted class A). None when
    that is not unique."""
    letters = {m.group(1).upper() for t in titles for m in _TITLE_CLASS.finditer(t)}
    if len(letters) == 1:
        letter = letters.pop()
        named = [c for c in classes if re.search(rf"Class{letter}(?![a-z0-9])", _stem(c))]
        return named[0] if len(named) == 1 else None
    if letters:
        return None
    if len(classes) == 1:
        return classes[0]
    if titles and all(_is_common(t) for t in titles):
        plain = [c for c in classes if _stem(c) == "CommonStock"]
        return plain[0] if len(plain) == 1 else None
    return None


def _stem(member: str) -> str:
    """`us-gaap:CommonClassAMember` → `CommonClassA`."""
    local = member.rsplit(":", 1)[-1]
    return local[: -len("Member")] if local.endswith("Member") else local


def _is_common(title: str | None) -> bool:
    return title is not None and bool(_EQUITY.search(title)) and not _NOT_EQUITY.search(title)
