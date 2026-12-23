"""Per-class share counts from full XBRL instances (research R-211, the share-counts part).

Selection: a company with more than one live listing, or with no non-dimensional shares
outstanding in its company facts (Visa). For each of its 10-K filings since
`class_facts.multi_class_since_year` not read before: the filing's `index.json`, then its XBRL
instance, streamed for the cover-page class facts. Network only: the job writes the rows in the
company's own transaction.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from client.edgar.payloads import FilingIndex
from model.domain.class_share import ClassCount
from model.domain.fact import Filing
from model.rules.fact_rules import ClassFactRules
from service.fundamentals.xbrl_instance import InstanceUnreadable, class_facts

log = logging.getLogger(__name__)

ANNUAL_10K = frozenset({"10-K", "10-K/A"})


class ArchiveEdgar(Protocol):
    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None: ...
    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None: ...


@dataclass(frozen=True)
class ClassFactsRead:
    counts: list[ClassCount]
    filings_read: int
    filings_without_instance: int


def listing_ticker(trading_symbol: str | None) -> str | None:
    """A cover-page symbol in the listings' form: Berkshire files `BRK.A`, the SEC tickers file
    and EODHD list `BRK-A`."""
    if trading_symbol is None:
        return None
    return trading_symbol.strip().upper().replace(".", "-").replace("/", "-") or None


def needs_class_facts(*, live_listings: int, has_total_shares: bool) -> bool:
    return live_listings > 1 or not has_total_shares


def filings_to_read(
    rules: ClassFactRules, filings: Iterable[Filing], already_read: set[str]
) -> list[Filing]:
    return sorted(
        (
            f
            for f in filings
            if f.form in ANNUAL_10K
            and f.filed_on.year >= rules.multi_class_since_year
            and f.accession_number not in already_read
        ),
        key=lambda f: (f.filed_on, f.accession_number),
    )


async def read_class_facts(
    edgar: ArchiveEdgar, cik: int, filings: Iterable[Filing]
) -> ClassFactsRead:
    """Every class with a share count and a count date, per filing. A filing without an
    instance (or an unreadable one) is skipped and counted; the next 10-K is read regardless."""
    counts: list[ClassCount] = []
    read = missing = 0
    for filing in filings:
        accession = filing.accession_number
        index = await edgar.filing_index(cik, accession)
        name = index.instance_name() if index is not None else None
        document = await edgar.filing_document(cik, accession, name) if name else None
        if document is None:
            missing += 1
            continue
        try:
            facts = class_facts(document)
        except InstanceUnreadable as exc:
            missing += 1
            log.warning(
                "class_facts_unreadable",
                extra={"fields": {"cik": cik, "accession": accession, "reason": exc.safe_message}},
            )
            continue
        read += 1
        counts.extend(
            ClassCount(
                accession=accession,
                filed_on=filing.filed_on,
                member=fact.member,
                trading_symbol=listing_ticker(fact.trading_symbol),
                shares=int(fact.shares),
                as_of=fact.as_of,
            )
            for fact in facts
            if fact.shares is not None and fact.shares > 0 and fact.as_of is not None
        )
    return ClassFactsRead(counts=counts, filings_read=read, filings_without_instance=missing)
