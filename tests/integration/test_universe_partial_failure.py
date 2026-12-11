"""A failed fetch skips one company; too many, or the SEC's second block, fail the run
(research R-104, R-120, FR-019)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.universe import FIXTURES, FailingFor, run_job, universe_job

KO, JNJ = 21344, 200406


async def last_run(engine: AsyncEngine) -> dict[str, object]:
    async with engine.connect() as connection:
        result = await connection.execute(text("SELECT * FROM job_runs ORDER BY started_at DESC"))
        return dict(result.mappings().first() or {})


async def test_one_failed_fetch_skips_that_company_and_leaves_its_row_alone(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await run_job(dependencies, universe_job(dependencies))
    async with engine.connect() as connection:
        before = (await connection.execute(text(f"SELECT * FROM companies WHERE cik = {KO}"))).one()
    transport = FailingFor(FIXTURES, {KO}, 500)

    outcome = await run_job(
        dependencies, universe_job(dependencies, transport=transport, share="0.1")
    )

    assert outcome is RunOutcome.SUCCEEDED
    assert transport.failed == 5  # the first try and 4 retries
    run = await last_run(engine)
    assert (run["records_fetched"], run["records_rejected"]) == (15, 1)
    async with engine.connect() as connection:
        after = (await connection.execute(text(f"SELECT * FROM companies WHERE cik = {KO}"))).one()
    assert after == before


async def test_failures_above_the_share_fail_the_run(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    transport = FailingFor(FIXTURES, {KO, JNJ}, 503)

    outcome = await run_job(dependencies, universe_job(dependencies, transport=transport))

    assert outcome is RunOutcome.FAILED
    assert (await last_run(engine))["failure_reason"] == "2 of 16 companies could not be fetched"


async def test_a_second_rate_limit_block_fails_the_run(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    transport = FailingFor(FIXTURES, {KO}, 403)

    outcome = await run_job(dependencies, universe_job(dependencies, transport=transport))

    assert outcome is RunOutcome.FAILED
    assert (await last_run(engine))["failure_reason"] == "SEC rate limit reached"
