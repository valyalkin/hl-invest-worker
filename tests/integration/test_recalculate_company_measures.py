"""`python -m main recalculate-company-measures` (worker-cli.md "Recalculating company
measures"): a company's market measures are written again from its first day, listing measures
are kept, a dry run changes nothing, and it never runs beside `prices-daily`."""

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from model.domain.job_run import RunOutcome
from runner import cli
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import prices_job, run_prices, seed_facts, seed_listing

APPLE = 320193
SUMMARY = (
    "SELECT (SELECT count(*) FROM company_market_measures),"
    " (SELECT count(*) FROM listing_market_measures),"
    " (SELECT sum(market_cap) FROM company_market_measures),"
    " (SELECT market_cap FROM company_market_latest)"
)


async def load_apple(dependencies: Dependencies, engine: AsyncEngine) -> None:
    apple = await seed_company(engine, APPLE)
    await seed_listing(engine, apple, "AAPL")
    await seed_facts(
        engine,
        apple,
        [("shares_outstanding", "15000000000", date(2025, 10, 17), 2025)],
        filed=date(2025, 10, 31),
    )
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED


async def summary(engine: AsyncEngine) -> tuple[object, ...]:
    async with engine.connect() as connection:
        return tuple((await connection.execute(text(SUMMARY))).one())


async def tamper(engine: AsyncEngine) -> None:
    """What an old rule left behind: every stored market cap wrong."""
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE company_market_measures SET market_cap = 1"))
        await connection.execute(text("UPDATE company_market_latest SET market_cap = 1"))


async def recalculate(settings: Settings, *args: str) -> int:
    return await cli.main(
        ["recalculate-company-measures", "--cik", str(APPLE), *args],
        load_settings=lambda: settings,
    )


async def test_a_company_is_written_again_from_its_first_day(
    settings: Settings, dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load_apple(dependencies, engine)
    expected = await summary(engine)
    await tamper(engine)

    assert await recalculate(settings) == 0

    assert await summary(engine) == expected
    async with engine.connect() as connection:
        # Not a job run: nothing is recorded in job_runs beyond the prices run.
        runs = await connection.scalar(text("SELECT count(*) FROM job_runs"))
    assert runs == 1


async def test_a_dry_run_changes_nothing(
    settings: Settings, dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load_apple(dependencies, engine)
    await tamper(engine)
    tampered = await summary(engine)

    assert await recalculate(settings, "--dry-run") == 0

    assert await summary(engine) == tampered


async def test_an_unknown_cik_exits_2_and_changes_nothing(
    settings: Settings, dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load_apple(dependencies, engine)
    await tamper(engine)
    tampered = await summary(engine)

    code = await cli.main(
        ["recalculate-company-measures", "--cik", str(APPLE), "--cik", "1"],
        load_settings=lambda: settings,
    )

    assert code == 2
    assert await summary(engine) == tampered


async def test_it_does_not_run_while_prices_daily_holds_the_lock(
    settings: Settings, dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load_apple(dependencies, engine)
    await tamper(engine)
    tampered = await summary(engine)

    async with dependencies.lock.hold("prices-daily") as acquired:
        assert acquired
        assert await recalculate(settings) == 1

    assert await summary(engine) == tampered
