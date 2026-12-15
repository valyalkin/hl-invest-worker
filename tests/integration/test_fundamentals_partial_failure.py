"""A failed company is skipped, finished companies stay committed (T058, R-120, FR-019)."""

import asyncio
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from client.edgar.replay_transport import ReplayTransport
from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import fundamentals_job, run_fundamentals
from tests.support.universe import FIXTURES, FailingFor, run_job, universe_job

KO = 21344


async def facts_of(engine: AsyncEngine, cik: int) -> list[Any]:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT f.* FROM financial_facts f JOIN companies c ON c.id = f.company_id"
                " WHERE c.cik = :cik ORDER BY f.id"
            ),
            {"cik": cik},
        )
        return list(result.all())


async def last_run(engine: AsyncEngine) -> dict[str, Any]:
    async with engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM job_runs ORDER BY started_at DESC"))
        return dict(result.mappings().first() or {})


async def test_failures_above_the_share_fail_the_run(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await run_job(dependencies, universe_job(dependencies))
    transport = FailingFor(FIXTURES, {KO}, 500, endpoint="companyfacts")

    job = fundamentals_job(dependencies, transport=transport)  # 1 of 13 > 5%
    assert await run_fundamentals(dependencies, job) is RunOutcome.FAILED

    run = await last_run(engine)
    assert run["failure_reason"] == "1 of 13 companies could not be fetched"
    assert await facts_of(engine, KO) == []


async def test_a_companyfacts_failure_skips_only_that_company(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await run_job(dependencies, universe_job(dependencies))
    await run_fundamentals(dependencies, fundamentals_job(dependencies))
    before = await facts_of(engine, KO)
    async with engine.begin() as connection:  # every company has a new 10-K to load
        await connection.execute(text("UPDATE companies SET facts_loaded_accession = 'old'"))
    transport = FailingFor(FIXTURES, {KO}, 500, endpoint="companyfacts")

    # One of 13 is 7.7%: above the 5% default, so this case raises the limit to 10%.
    job = fundamentals_job(dependencies, transport=transport, failure_share=Decimal("0.10"))
    assert await run_fundamentals(dependencies, job) is RunOutcome.SUCCEEDED

    run = await last_run(engine)
    assert (run["records_fetched"], run["records_rejected"]) == (12, 1)
    assert await facts_of(engine, KO) == before
    async with engine.connect() as connection:
        ko = (
            await connection.execute(
                text(f"SELECT facts_loaded_accession FROM companies WHERE cik = {KO}")
            )
        ).scalar_one()
    assert ko == "old"  # retried next run


class StopAfter(httpx.AsyncBaseTransport):
    """Replays the fixtures; the n-th companyfacts request hangs until the run is cancelled."""

    def __init__(self, n: int) -> None:
        self._replay = ReplayTransport(FIXTURES)
        self._n = n
        self.served = 0
        self.blocked = asyncio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if "companyfacts" in request.url.path:
            self.served += 1
            if self.served >= self._n:
                self.blocked.set()
                await asyncio.Event().wait()
        return await self._replay.handle_async_request(request)


async def test_an_interrupted_run_keeps_what_it_finished_and_the_next_run_completes(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await run_job(dependencies, universe_job(dependencies))
    transport = StopAfter(2)
    job = fundamentals_job(dependencies, transport=transport)
    job._slots = asyncio.Semaphore(1)
    task = asyncio.create_task(job())
    await transport.blocked.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async with engine.connect() as connection:
        loaded = (
            await connection.execute(
                text("SELECT count(*) FROM companies WHERE facts_loaded_at IS NOT NULL")
            )
        ).scalar_one()
    assert loaded == 1

    assert await run_fundamentals(dependencies, fundamentals_job(dependencies)) is (
        RunOutcome.SUCCEEDED
    )
    run = await last_run(engine)
    assert run["records_fetched"] == 12
    async with engine.connect() as connection:
        duplicates = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM (SELECT 1 FROM financial_facts GROUP BY company_id,"
                    " fact_key, period_end, period_start, accession_number HAVING count(*) > 1) d"
                )
            )
        ).scalar_one()
    assert duplicates == 0
