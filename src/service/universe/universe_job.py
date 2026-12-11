"""`universe-refresh` (contracts/worker-cli.md steps 1-6, research R-101..R-107).

tickers file + 8 public-float frames -> size candidates (plus every active company) ->
`submissions` per candidate, concurrently through the rate-limited client -> membership,
classification and listing -> one transaction per company. A company whose fetch fails is skipped
and counted; the run fails when more than `fetch_failure_share` of the candidates fail, or on the
SEC's second rate-limit block.
"""

import asyncio
import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Coroutine, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from client.edgar.edgar_client import recent_frame_quarters
from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import CompanyFacts, Frame, Submissions, TickerRow, TickersFile
from error.exceptions import SystemException, WorkerException
from model.domain.company import Company, CompanyStatus, PublicFloat
from model.domain.job_run import RunCounts
from model.domain.listing import Listing
from model.rules.universe_rules import UniverseRules
from repository.database.unit_of_work import UnitOfWork
from service.universe.classification import classify
from service.universe.listings_reconciler import (
    Create,
    Delist,
    Unchanged,
    Update,
    primary_ticker,
    reconcile,
)
from service.universe.membership import PriorState, Verdict, evaluate, latest_floats

log = logging.getLogger(__name__)

type CompanyRows = list[tuple[int, TickerRow]]


class Edgar(Protocol):
    async def tickers(self) -> TickersFile: ...
    async def public_float_frame(self, year: int, quarter: int) -> Frame | None: ...
    async def submissions(self, cik: int) -> Submissions | None: ...
    async def companyfacts(self, cik: int) -> CompanyFacts | None: ...
    async def aclose(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...


class Outcome(StrEnum):
    ADDED = "added"
    CHANGED = "changed"
    INACTIVATED = "inactivated"
    REACTIVATED = "reactivated"
    UNCHANGED = "unchanged"
    NOT_ADMITTED = "notAdmitted"


WRITTEN = {Outcome.ADDED, Outcome.CHANGED, Outcome.INACTIVATED, Outcome.REACTIVATED}


@dataclass(frozen=True)
class _Snapshot:
    """What the run starts from: the SEC lists and the table."""

    rows_by_cik: dict[int, CompanyRows]
    listed: set[int]
    floats: dict[int, PublicFloat]
    companies: dict[int, Company]
    listings: dict[Any, Listing]


def utc_today() -> date:
    return datetime.now(UTC).date()


class UniverseJob:
    def __init__(
        self,
        rules: UniverseRules,
        edgar: Edgar,
        unit_of_work: UnitOfWorkFactory,
        fetch_failure_share: Decimal,
        today: Callable[[], date] = utc_today,
    ) -> None:
        self._rules = rules
        self._edgar = edgar
        self._unit_of_work = unit_of_work
        self._fetch_failure_share = fetch_failure_share
        self._today = today
        self._write_lock = asyncio.Lock()

    @property
    def rule_set_version(self) -> str:
        return self._rules.rule_set_version

    async def __call__(self) -> RunCounts:
        try:
            return await self._run(self._today())
        finally:
            await self._edgar.aclose()

    async def _run(self, today: date) -> RunCounts:
        snapshot = await self._snapshot(today)
        candidates = self._candidates(snapshot)
        outcomes: Counter[Outcome] = Counter()
        size_unknown = 0
        rejected = 0

        async def one(cik: int) -> None:
            nonlocal size_unknown, rejected
            try:
                outcome, unknown = await self._evaluate(cik, snapshot, today)
            except EdgarUnavailable as exc:
                rejected += 1
                log.warning(
                    "company_fetch_failed",
                    extra={
                        "fields": {
                            "job": "universe-refresh",
                            "cik": cik,
                            "reason": exc.safe_message,
                        }
                    },
                )
                return
            outcomes[outcome] += 1
            size_unknown += unknown

        await _all(one(cik) for cik in candidates)

        if candidates and Decimal(rejected) / len(candidates) > self._fetch_failure_share:
            reason = f"{rejected} of {len(candidates)} companies could not be fetched"
            raise SystemException(reason, {"rejected": rejected, "candidates": len(candidates)})
        log.info(
            "universe_summary",
            extra={
                "fields": {
                    "evaluated": outcomes.total(),
                    **{outcome.value: outcomes[outcome] for outcome in Outcome},
                    "sizeUnknown": size_unknown,
                    "rulesVersion": self.rule_set_version,
                }
            },
        )
        return RunCounts(
            fetched=outcomes.total(),
            rejected=rejected,
            written=sum(outcomes[o] for o in WRITTEN),
        )

    async def _snapshot(self, today: date) -> _Snapshot:
        rows_by_cik: dict[int, CompanyRows] = defaultdict(list)
        for position, row in enumerate((await self._edgar.tickers()).rows()):
            rows_by_cik[row.cik].append((position, row))
        listed = {
            cik
            for cik, rows in rows_by_cik.items()
            if primary_ticker(self._rules, rows) is not None
        }
        quarters = recent_frame_quarters(today, self._rules.public_float_lookback_quarters)
        frames = [await self._edgar.public_float_frame(year, quarter) for year, quarter in quarters]
        floats = latest_floats([f for f in frames if f is not None], listed)
        async with self._unit_of_work() as uow:
            companies = await uow.companies.all_by_cik()
            listings = await uow.listings.primary_by_company()
        return _Snapshot(dict(rows_by_cik), listed, floats, companies, listings)

    def _candidates(self, snapshot: _Snapshot) -> list[int]:
        large = {
            cik
            for cik, public_float in snapshot.floats.items()
            if public_float.amount >= self._rules.size_threshold_usd
        }
        active = {c.cik for c in snapshot.companies.values() if c.status is CompanyStatus.ACTIVE}
        return sorted(large | active)

    async def _evaluate(self, cik: int, snapshot: _Snapshot, today: date) -> tuple[Outcome, bool]:
        listed = cik in snapshot.listed
        filed = await self._edgar.submissions(cik) if listed else None
        current = snapshot.companies.get(cik)
        public_float = snapshot.floats.get(cik)
        verdict = evaluate(
            self._rules,
            listed=listed,
            public_float=public_float,
            submissions=filed,
            prior=_prior(current),
            today=today,
        )
        if current is None and not verdict.admitted:
            return Outcome.NOT_ADMITTED, False
        company = self._company(
            cik,
            current=current,
            filed=filed,
            public_float=public_float,
            verdict=verdict,
            today=today,
        )
        rows = snapshot.rows_by_cik.get(cik, [])
        async with self._write_lock:
            outcome = await self._write(current, company, rows, snapshot, today)
        return outcome, verdict.size_unknown

    def _company(
        self,
        cik: int,
        *,
        current: Company | None,
        filed: Submissions | None,
        public_float: PublicFloat | None,
        verdict: Verdict,
        today: date,
    ) -> Company:
        sic = filed.sic if filed else current.sic_code if current else None
        classification = classify(self._rules, cik=cik, sic=sic)
        since = (
            current.inactive_since
            if current is not None and current.status is CompanyStatus.INACTIVE
            else today
        )
        return Company(
            id=current.id if current else None,
            cik=cik,
            name=filed.name if filed else current.name if current else str(cik),
            former_names=tuple(n.name for n in filed.former_names)
            if filed
            else current.former_names
            if current
            else (),
            sic_code=sic,
            sic_description=filed.sic_description
            if filed
            else current.sic_description
            if current
            else None,
            scorecard_model=classification.scorecard,
            cyclical=classification.cyclical,
            fiscal_year_end=filed.fiscal_year_end
            if filed
            else current.fiscal_year_end
            if current
            else None,
            public_float=public_float or (current.public_float if current else None),
            status=CompanyStatus.ACTIVE if verdict.admitted else CompanyStatus.INACTIVE,
            inactive_reason=verdict.reason,
            inactive_since=None if verdict.admitted else since,
            size_unknown=verdict.size_unknown,
            below_retain_count=verdict.below_retain_count,
            universe_rules_version=classification.rules_version,
            latest_annual_accession=verdict.latest_annual_accession
            or (current.latest_annual_accession if current else None),
        )

    async def _write(
        self,
        current: Company | None,
        company: Company,
        rows: CompanyRows,
        snapshot: _Snapshot,
        today: date,
    ) -> Outcome:
        """One transaction: the company row and its listing."""
        async with self._unit_of_work() as uow:
            if current is None or current.id is None:
                company_id = await uow.companies.insert(company)
                listing = None
            else:
                company_id = current.id
                await uow.companies.update(company_id, company)
                listing = snapshot.listings.get(company_id)
            action = reconcile(listing, primary_ticker(self._rules, rows))
            match action:
                case Create(primary):
                    await uow.listings.create(company_id, primary, today)
                case Update(listing_id, primary, former_ticker, former_since):
                    former = (
                        (former_ticker, former_since)
                        if former_ticker is not None and former_since is not None
                        else None
                    )
                    await uow.listings.change(listing_id, primary, former, today)
                case Delist(listing_id):
                    await uow.listings.delist(listing_id, today)
            await uow.commit()
        return _outcome(current, company, listing_changed=not isinstance(action, Unchanged))


def _prior(company: Company | None) -> PriorState | None:
    if company is None:
        return None
    return PriorState(
        status=company.status,
        public_float_as_of=company.public_float.as_of if company.public_float else None,
        below_retain_count=company.below_retain_count,
    )


def _outcome(current: Company | None, company: Company, *, listing_changed: bool) -> Outcome:
    if current is None:
        return Outcome.ADDED
    if current.status is CompanyStatus.ACTIVE and company.status is CompanyStatus.INACTIVE:
        return Outcome.INACTIVATED
    if current.status is CompanyStatus.INACTIVE and company.status is CompanyStatus.ACTIVE:
        return Outcome.REACTIVATED
    if listing_changed or company != current:
        return Outcome.CHANGED
    return Outcome.UNCHANGED


async def _all(work: Iterable[Coroutine[Any, Any, None]]) -> None:
    """Runs every coroutine; the first worker exception cancels the rest and is re-raised as is
    (not wrapped in an ExceptionGroup), so the run records its safe message."""
    try:
        async with asyncio.TaskGroup() as group:
            for coroutine in work:
                group.create_task(coroutine)
    except ExceptionGroup as failures:
        first = next((e for e in failures.exceptions if isinstance(e, WorkerException)), None)
        if first is None:
            raise
        raise first from None
