"""`fundamentals-refresh` (contracts/worker-cli.md fundamentals steps 1-5, research R-109..R-111).

Active companies whose latest 10-K, or the rules, changed since their last load -> `companyfacts`
per company, a few at a time through the rate-limited client -> map, check and find gaps in
memory -> one transaction per company: filings, new fact rows, the gap set, coverage,
`facts_loaded_*`.
A company whose fetch fails is skipped and counted; the run fails when more than
`fetch_failure_share` of the candidates fail, or on the SEC's second rate-limit block.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import CompanyFacts
from error.exceptions import SystemException
from model.domain.company import FactsTarget
from model.domain.fact import ChangeKind, FactRow
from model.domain.gap import Gap, GapReason
from model.domain.job_run import RunCounts
from model.rules.fact_rules import FactRules
from repository.database.unit_of_work import UnitOfWork
from service.fundamentals.coverage import compute_coverage
from service.fundamentals.fact_mapper import map_company
from service.fundamentals.gaps import find_gaps
from service.fundamentals.history import new_rows
from service.job_run.task_group import run_all

log = logging.getLogger(__name__)

JOB = "fundamentals-refresh"


class Edgar(Protocol):
    async def companyfacts(self, cik: int) -> CompanyFacts | None: ...
    async def aclose(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...


@dataclass
class _Tally:
    loaded: int = 0
    skipped: int = 0
    rejected: int = 0
    inserted: int = 0
    changes: Counter[ChangeKind] = field(default_factory=Counter)
    gaps: Counter[GapReason] = field(default_factory=Counter)


class FundamentalsJob:
    def __init__(
        self,
        rules: FactRules,
        edgar: Edgar,
        unit_of_work: UnitOfWorkFactory,
        concurrency: int = 4,
    ) -> None:
        self._rules = rules
        self._edgar = edgar
        self._unit_of_work = unit_of_work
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
                    "rulesVersion": self.rule_set_version,
                }
            },
        )
        return RunCounts(fetched=tally.loaded, rejected=tally.rejected, written=tally.inserted)

    async def _load(self, target: FactsTarget, facts: CompanyFacts, tally: _Tally) -> None:
        """Maps in memory, then writes the company in one transaction."""
        mapping = map_company(facts, self._rules)
        gaps = find_gaps(mapping, self._rules, target.scorecard)
        coverage = compute_coverage(mapping, gaps, self._rules, target.scorecard)
        observations = [o for series in mapping.series.values() for o in series]
        async with self._unit_of_work() as uow:
            stored = await uow.facts.stored_values(target.company_id)
            rows = new_rows(observations, stored, self._rules)
            await uow.facts.insert_filings(target.company_id, mapping.filings.values())
            inserted = await uow.facts.insert_facts(target.company_id, rows, self.rule_set_version)
            await uow.facts.replace_gaps(target.company_id, gaps, self.rule_set_version)
            await uow.coverage.upsert(target.company_id, coverage, self.rule_set_version)
            await uow.companies.mark_facts_loaded(
                target.company_id, target.latest_annual_accession, self.rule_set_version
            )
            await uow.commit()
        _count(tally, rows, gaps, inserted)


def _count(tally: _Tally, rows: Sequence[FactRow], gaps: Sequence[Gap], inserted: int) -> None:
    tally.loaded += 1
    tally.inserted += inserted
    tally.changes.update(row.change_kind for row in rows)
    tally.gaps.update(gap.reason for gap in gaps)
