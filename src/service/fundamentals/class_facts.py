"""Per-class share counts from full XBRL instances (research R-211, the share-counts part).

Selection: a company with more than one live listing, or with no non-dimensional shares
outstanding in its company facts (Visa). For each of its 10-K filings since
`class_facts.multi_class_since_year` not read before: the filing's `index.json`, then its XBRL
instance, streamed for the cover-page class facts. Network only: the job writes the rows in the
company's own transaction.
"""

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from client.edgar.payloads import FilingIndex
from model.domain.class_share import ClassCount
from model.domain.fact import Filing, Observation
from model.domain.period import Period
from model.rules.fact_rules import ClassFactRules, PerClassDiluted
from service.fundamentals.xbrl_instance import InstanceUnreadable, class_durations, class_facts

log = logging.getLogger(__name__)

ANNUAL_10K = frozenset({"10-K", "10-K/A"})
# A per-class count above this multiple of the filing's own cover-page share total is a scale
# error, not a share count (Berkshire's FY2011 10-K: average shares a million times too large).
COVER_MULTIPLE_LIMIT = 10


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


@dataclass(frozen=True)
class PerClassRead:
    observations: list[Observation]
    filings_read: int
    rejected: int


async def _instance(edgar: ArchiveEdgar, cik: int, accession: str) -> bytes | None:
    index = await edgar.filing_index(cik, accession)
    name = index.instance_name() if index is not None else None
    return await edgar.filing_document(cik, accession, name) if name else None


async def read_per_class_diluted(
    edgar: ArchiveEdgar,
    cik: int,
    filings: Iterable[Filing],
    rule: PerClassDiluted,
    period_of: Callable[[date, date], Period | None],
) -> PerClassRead:
    """[rule]'s per-class values from each 10-K instance, as observations of `rule.fact` in
    `rule.basis` units (research R-211). A filing reports its year and the years before; the
    history step decides what is new. Values above the cover-page check are dropped and counted."""
    observations: list[Observation] = []
    read = rejected = 0
    for filing in sorted(
        (f for f in filings if f.form in ANNUAL_10K), key=lambda f: (f.filed_on, f.accession_number)
    ):
        document = await _instance(edgar, cik, filing.accession_number)
        if document is None:
            continue
        try:
            values = class_durations(document, rule.local_concept, rule.member)
            cover = sum(
                (f.shares for f in class_facts(document) if f.shares is not None), Decimal(0)
            )
        except InstanceUnreadable:
            continue
        read += 1
        for value in values:
            period = period_of(value.start, value.end)
            if period is None or not _in_years(period, rule.years):
                continue
            if value.value <= 0 or (cover > 0 and value.value > cover * COVER_MULTIPLE_LIMIT):
                rejected += 1
                log.warning(
                    "per_class_value_rejected",
                    extra={
                        "fields": {
                            "cik": cik,
                            "accession": filing.accession_number,
                            "fiscalYear": period.fiscal_year,
                        }
                    },
                )
                continue
            observations.append(
                Observation(
                    fact_key=rule.fact,
                    period=period,
                    value=value.value,
                    unit="shares",
                    concept=rule.concept,
                    accession_number=filing.accession_number,
                    form=filing.form,
                    filed_on=filing.filed_on,
                    derived_from=(rule.derived_from,),
                    share_class_basis=rule.basis,
                )
            )
    return PerClassRead(observations=observations, filings_read=read, rejected=rejected)


def _in_years(period: Period, years: tuple[int, int] | None) -> bool:
    return years is None or years[0] <= period.fiscal_year <= years[1]


def merge_per_class(
    observations: Sequence[Observation], per_class: Sequence[Observation], fact: str
) -> list[Observation]:
    """Per-class values replace the fallback (estimated) values of [fact] for the periods they
    cover; a period with a reported, non-fallback value keeps it and gets no per-class row."""
    reported = {o.period for o in observations if o.fact_key == fact and not o.is_fallback}
    added = [o for o in per_class if o.period not in reported]
    covered = {o.period for o in added}
    kept = [
        o
        for o in observations
        if not (o.fact_key == fact and o.is_fallback and o.period in covered)
    ]
    return kept + added
