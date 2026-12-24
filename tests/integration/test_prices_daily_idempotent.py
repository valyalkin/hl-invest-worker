"""Daily runs (T031, SC-008, SC-012, analysis G5): idempotent, and a normal day costs 700 calls
whatever the universe size."""

import json
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import (
    EODHD_FIXTURES,
    forget_trading_day,
    prices_job,
    provider_calls,
    run_prices,
    seed_calendar,
    seed_listing,
)

LATEST = date(2026, 12, 21)
TRAILING = [date(2026, 12, d) for d in (14, 15, 16, 17, 18)]


async def snapshot(engine: AsyncEngine) -> tuple[int, int, int, object]:
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT (SELECT count(*) FROM price_bars), (SELECT count(*) FROM"
                    " price_bar_revisions), (SELECT count(*) FROM listing_market_measures),"
                    " (SELECT max(computed_at) FROM listing_market_measures)"
                )
            )
        ).one()
    return row[0], row[1], row[2], row[3]


async def test_daily_runs_after_the_first_load_write_nothing_new(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    company = await seed_company(engine, 21344)
    await seed_listing(engine, company, "KO")
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED
    after_load = await snapshot(engine)

    for _ in range(2):
        await forget_trading_day(engine, LATEST)
        assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED
        assert await snapshot(engine) == after_load

    calls = await provider_calls(engine)
    assert calls[1:] == [(700, None), (700, None)]


@pytest.mark.parametrize("listings", [5, 50])
async def test_a_normal_day_costs_700_calls_with_5_or_50_listings(
    dependencies: Dependencies, engine: AsyncEngine, listings: int
) -> None:
    rows = json.loads(
        (EODHD_FIXTURES / "eod-bulk-last-day" / "US__date=2026-12-21.json").read_text()
    )
    codes = sorted({row["code"] for row in rows if row["code"].isalpha()})[:listings]
    for number, code in enumerate(codes):
        company = await seed_company(engine, 9_000_000 + number)
        await seed_listing(engine, company, code, history_loaded=True)
    await seed_calendar(engine, TRAILING)

    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED

    # 4 trailing days + the new day by bulk (5 x 100), the new day's splits and dividends (2 x 100).
    assert await provider_calls(engine) == [(700, None)]


async def test_a_daily_run_over_half_the_budget_is_flagged(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    company = await seed_company(engine, 21344)
    await seed_listing(engine, company, "KO", history_loaded=True)
    await seed_calendar(engine, TRAILING)

    outcome = await run_prices(dependencies, prices_job(dependencies, budget=1_000))

    assert outcome is RunOutcome.SUCCEEDED
    assert await provider_calls(engine) == [(700, "OVER_HALF_BUDGET")]
