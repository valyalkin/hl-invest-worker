"""`fundamentals-refresh` (contracts/worker-cli.md fundamentals steps 1-5, research R-109..R-111).

Active companies whose latest 10-K, or the rules, changed since their last load -> `companyfacts`
per company, a few at a time through the rate-limited client -> map, check and find gaps in
memory -> one transaction per company: filings, new fact rows, the gap set, coverage,
`facts_loaded_*`.
003 (R-211): a company that needs per-class share counts also gets the cover-page classes of its
unread 10-K instances, written in the same transaction, and `class_facts_loaded_at`.
A company whose fetch fails is skipped and counted; the run fails when more than
`fetch_failure_share` of the candidates fail, or on the SEC's second rate-limit block.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import CompanyFacts, FilingIndex
from error.exceptions import SystemException
from model.domain.class_share import CLASS_TAGGING_YEAR
from model.domain.company import FactsTarget
from model.domain.fact import ChangeKind, FactRow, Filing, Observation
from model.domain.gap import Gap, GapReason
from model.domain.job_run import RunCounts
from model.rules.fact_rules import FactRules
from repository.database.unit_of_work import UnitOfWork
from service.fundamentals.class_facts import (
    ClassFactsRead,
    filings_to_read,
    merge_per_class,
    needs_class_facts,
    read_class_facts,
    read_per_class_diluted,
)
from service.fundamentals.coverage import compute_coverage
from service.fundamentals.fact_mapper import map_company
from service.fundamentals.gaps import find_gaps
from service.fundamentals.history import new_rows
from service.fundamentals.periods import Calendar
from service.fundamentals.scale_check import scale_exclusions
from service.job_run.task_group import run_all

log = logging.getLogger(__name__)

JOB = "fundamentals-refresh"
SHARES_OUTSTANDING = "shares_outstanding"


def utc_now() -> datetime:
    return datetime.now(UTC)


class Edgar(Protocol):
    async def companyfacts(self, cik: int) -> CompanyFacts | None: ...
    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None: ...
    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None: ...
    async def aclose(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...


@dataclass
class _Tally:
    loaded: int = 0
    skipped: int = 0
    rejected: int = 0
    inserted: int = 0
    class_counts: int = 0
    instances_missing: int = 0
    per_class_rejected: int = 0
    excluded: int = 0
    changes: Counter[ChangeKind] = field(default_factory=Counter)
    gaps: Counter[GapReason] = field(default_factory=Counter)


class FundamentalsJob:
    def __init__(
        self,
        rules: FactRules,
        edgar: Edgar,
        unit_of_work: UnitOfWorkFactory,
        concurrency: int = 4,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._rules = rules
        self._edgar = edgar
        self._unit_of_work = unit_of_work
        self._now = now
        # Bounds how many companies' payloads are held in memory at once.
        self._slots = asyncio.Semaphore(concurrency)

    @property
    def rule_set_version(self) -> str:
        return self._rules.rule_set_version

    async def __call__(self) -> RunCounts:
        try:
            return await self._run()
        finally:
            await self._edgar.aclose()

    async def _run(self) -> RunCounts:
        async with self._unit_of_work() as uow:
            targets = await uow.companies.needing_facts(self.rule_set_version)
        tally = _Tally()

        async def one(target: FactsTarget) -> None:
            async with self._slots:
                try:
                    facts = await self._edgar.companyfacts(target.cik)
                except EdgarUnavailable as exc:
                    tally.rejected += 1
                    log.warning(
                        "company_fetch_failed",
                        extra={
                            "fields": {"job": JOB, "cik": target.cik, "reason": exc.safe_message}
                        },
                    )
                    return
                if facts is None:
                    # No XBRL data at the SEC: nothing to load, the company is retried next run.
                    tally.skipped += 1
                    return
                await self._load(target, facts, tally)

        await run_all(one(target) for target in targets)

        share = self._rules.fetch_failure_share
        if targets and Decimal(tally.rejected) / len(targets) > share:
            reason = f"{tally.rejected} of {len(targets)} companies could not be fetched"
            raise SystemException(reason, {"rejected": tally.rejected, "candidates": len(targets)})
        log.info(
            "fundamentals_summary",
            extra={
                "fields": {
                    "companiesLoaded": tally.loaded,
                    "companiesSkipped": tally.skipped,
                    "factsInserted": tally.inserted,
                    "restatements": tally.changes[ChangeKind.RESTATEMENT],
                    "splits": tally.changes[ChangeKind.SPLIT],
                    "gapsNotReported": tally.gaps[GapReason.NOT_REPORTED],
                    "gapsNoMappedLine": tally.gaps[GapReason.NO_MAPPED_LINE],
                    "gapsFailedCheck": tally.gaps[GapReason.FAILED_CHECK],
                    "classCountsInserted": tally.class_counts,
                    "instancesMissing": tally.instances_missing,
                    "perClassRejected": tally.per_class_rejected,
                    "versionsExcluded": tally.excluded,
                    "rulesVersion": self.rule_set_version,
                }
            },
        )
        return RunCounts(fetched=tally.loaded, rejected=tally.rejected, written=tally.inserted)

    async def _load(self, target: FactsTarget, facts: CompanyFacts, tally: _Tally) -> None:
        """Maps in memory, then writes the company in one transaction."""
        mapping = map_company(facts, self._rules)
        per_class = self._rules.per_class_rule(target.cik)
        if per_class is not None:
            calendar = Calendar.of(facts, self._rules)
            read = await read_per_class_diluted(
                self._edgar, target.cik, mapping.filings.values(), per_class, calendar.duration
            )
            tally.per_class_rejected += read.rejected
            merged = merge_per_class(
                mapping.series.get(per_class.fact, []), read.observations, per_class.fact
            )
            mapping.series[per_class.fact] = sorted(
                merged, key=lambda o: (o.period.end, o.filed_on, o.accession_number)
            )
        gaps = find_gaps(mapping, self._rules, target.scorecard)
        coverage = compute_coverage(mapping, gaps, self._rules, target.scorecard)
        observations = [o for series in mapping.series.values() for o in series]
        classes = await self._class_facts(target, mapping.filings.values(), observations)
        async with self._unit_of_work() as uow:
            stored = await uow.facts.stored_values(target.company_id)
            if per_class is not None:
                # In the years per-class values cover, they are compared only with per-class rows:
                # a stored estimate from the same 10-K would otherwise hide them (R-211).
                covered = {
                    o.period
                    for o in mapping.series.get(per_class.fact, [])
                    if o.share_class_basis is not None
                }
                stored = [
                    v
                    for v in stored
                    if v.fact_key != per_class.fact
                    or v.share_class_basis is not None
                    or v.period not in covered
                ]
            rows = new_rows(observations, stored, self._rules)
            await uow.facts.insert_filings(target.company_id, mapping.filings.values())
            inserted = await uow.facts.insert_facts(target.company_id, rows, self.rule_set_version)
            await uow.facts.replace_gaps(target.company_id, gaps, self.rule_set_version)
            tally.excluded += await self._exclude(uow, target)
            await uow.coverage.upsert(target.company_id, coverage, self.rule_set_version)
            await uow.companies.set_share_class_basis(
                target.company_id, self._rules.basis_member(target.cik)
            )
            await uow.companies.mark_facts_loaded(
                target.company_id, target.latest_annual_accession, self.rule_set_version
            )
            if classes is not None:
                tally.class_counts += await uow.class_shares.insert(
                    target.company_id, classes.counts, self._now()
                )
                tally.instances_missing += classes.filings_without_instance
                await uow.companies.mark_class_facts_loaded(target.company_id)
            await uow.commit()
        _count(tally, rows, gaps, inserted)

    async def _exclude(self, uow: UnitOfWork, target: FactsTarget) -> int:
        """Records the company's stored versions that are wrong in scale (003 T117)."""
        check = self._rules.scale_check
        if check is None:
            return 0
        stored = await uow.facts.stored_values(target.company_id)
        found = scale_exclusions(stored, ratio=check.ratio, neighbour_years=check.neighbour_years)
        if found:
            log.info(
                "fact_versions_excluded",
                extra={"fields": {"job": JOB, "cik": target.cik, "versions": len(found)}},
            )
        return await uow.facts.insert_exclusions(found, self.rule_set_version)

    async def _class_facts(
        self,
        target: FactsTarget,
        filings: Iterable[Filing],
        observations: Sequence[Observation],
    ) -> ClassFactsRead | None:
        """None when the company needs no per-class counts or the step is off."""
        rules = self._rules.class_facts
        if rules is None:
            return None
        # A total count only from before class tagging began (Visa's 2009 cover) does not count.
        has_total = any(
            o.fact_key == SHARES_OUTSTANDING and o.filed_on.year >= CLASS_TAGGING_YEAR
            for o in observations
        )
        if not needs_class_facts(live_listings=target.live_listings, has_total_shares=has_total):
            return None
        async with self._unit_of_work() as uow:
            already = await uow.class_shares.read_accessions(target.company_id)
        return await read_class_facts(
            self._edgar, target.cik, filings_to_read(rules, filings, already)
        )


def _count(tally: _Tally, rows: Sequence[FactRow], gaps: Sequence[Gap], inserted: int) -> None:
    tally.loaded += 1
    tally.inserted += inserted
    tally.changes.update(row.change_kind for row in rows)
    tally.gaps.update(gap.reason for gap in gaps)
