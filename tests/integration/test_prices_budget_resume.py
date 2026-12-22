"""A run that reaches its call budget stops cleanly and the next one continues (T032, FR-027,
SC-012)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import (
    CountingTransport,
    prices_job,
    provider_calls,
    run_prices,
    seed_listing,
)

TICKERS = ("AAPL", "KO", "JPM", "WMT")


async def loaded(engine: AsyncEngine) -> dict[str, tuple[bool, int]]:
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT l.ticker, l.history_loaded_at IS NOT NULL, count(b.trade_date)"
                    " FROM listings l LEFT JOIN price_bars b ON b.listing_id = l.id"
                    " GROUP BY l.ticker, l.history_loaded_at"
                )
            )
        ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


async def test_the_budget_stops_the_run_cleanly_and_the_next_run_completes_without_duplicates(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    for number, ticker in enumerate(TICKERS):
        company = await seed_company(engine, 8_000_000 + number)
        await seed_listing(engine, company, ticker)

    # 10,000 - 9,693 used = 307 left, less the 300 reserve: 7 calls, i.e. the calendar and 2 of
    # the 4 listings (3 calls each), in ticker order as no company has a size yet. The 3rd
    # listing's first call would cross the budget.
    tight = CountingTransport(used=9_693)
    first = await run_prices(dependencies, prices_job(dependencies, tight))

    assert first is RunOutcome.SUCCEEDED
    after_first = await loaded(engine)
    assert sorted(t for t, (done, _) in after_first.items() if done) == ["AAPL", "JPM"]
    assert all(bars > 5_000 for done, bars in after_first.values() if done)
    assert all(bars == 0 for done, bars in after_first.values() if not done)
    assert await provider_calls(engine) == [(7, "BUDGET_REACHED")]

    second = await run_prices(dependencies, prices_job(dependencies))

    assert second is RunOutcome.SUCCEEDED
    after_second = await loaded(engine)
    assert all(done for done, _ in after_second.values())
    assert after_second["AAPL"] == after_first["AAPL"]  # no duplicate or rewritten bar
    # The trailing bulk window for the 2 loaded listings (5 x 100), then 2 listings x 3 calls.
    assert (await provider_calls(engine))[1] == (506, None)
