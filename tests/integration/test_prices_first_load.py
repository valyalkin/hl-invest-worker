"""First `prices-daily` run on the recorded fixtures (T030, worker-cli.md steps 1-6, R-209, R-210,
analysis I1)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import CountingTransport, prices_job, run_prices, seed_facts, seed_listing

APPLE, COCA_COLA, ALPHABET = 320193, 21344, 1652044


async def seed_universe(engine: AsyncEngine) -> dict[str, object]:
    apple = await seed_company(engine, APPLE)
    await seed_listing(engine, apple, "AAPL")
    await seed_facts(
        engine,
        apple,
        [
            ("shares_outstanding", "15000000000", date(2025, 10, 17), 2025),
            ("total_debt", "100000000000", date(2025, 9, 27), 2025),
            ("cash", "30000000000", date(2025, 9, 27), 2025),
        ],
        filed=date(2025, 10, 31),
    )
    coca_cola = await seed_company(engine, COCA_COLA)
    await seed_listing(engine, coca_cola, "KO")
    alphabet = await seed_company(engine, ALPHABET)
    await seed_listing(engine, alphabet, "GOOGL")
    await seed_listing(engine, alphabet, "GOOG", primary=False)
    return {"apple": apple, "coca_cola": coca_cola, "alphabet": alphabet}


async def scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


async def assert_coverage(engine: AsyncEngine) -> None:
    """Coverage (step 7, T107): one row per covered listing, no gaps against the calendar."""
    async with engine.connect() as connection:
        coverage = {
            row.ticker: row
            for row in await connection.execute(
                text(
                    "SELECT l.ticker, c.first_bar_date, c.last_bar_date, c.years, c.gap_days,"
                    " c.failed_bars, c.corrections_30d, c.history_status, c.split_mismatch,"
                    " c.symbol_pending FROM price_coverage c JOIN listings l ON l.id = c.listing_id"
                )
            )
        }
    assert set(coverage) == {"AAPL", "KO", "GOOGL", "GOOG"}
    apple = coverage["AAPL"]
    assert (apple.first_bar_date, apple.last_bar_date) == (date(2007, 1, 3), date(2026, 12, 21))
    assert apple.years == Decimal("20.0")
    assert (apple.gap_days, apple.corrections_30d) == (0, 0)
    assert apple.history_status == "LOADED"
    assert not apple.symbol_pending
    # Apple's 2014 and 2020 splits have no SPLIT change in the seeded facts: listed to check.
    assert apple.split_mismatch
    # Alphabet has two live classes, so its splits are not compared with share facts.
    assert not coverage["GOOGL"].split_mismatch
    assert not coverage["GOOG"].split_mismatch


async def test_the_first_load_stores_history_splits_measures_and_the_calendar(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    ids = await seed_universe(engine)
    transport = CountingTransport()

    outcome = await run_prices(dependencies, prices_job(dependencies, transport))

    assert outcome is RunOutcome.SUCCEEDED
    async with engine.connect() as connection:
        run = (
            await connection.execute(
                text(
                    "SELECT rule_set_version, provider_calls, outcome_detail FROM job_runs"
                    " WHERE job_name = 'prices-daily'"
                )
            )
        ).one()
        loaded = (
            await connection.execute(
                text(
                    "SELECT l.ticker, min(b.trade_date), max(b.trade_date), count(*),"
                    " bool_and(l.history_loaded_at IS NOT NULL)"
                    " FROM listings l JOIN price_bars b ON b.listing_id = l.id GROUP BY l.ticker"
                )
            )
        ).all()
    # 1 call for the reference calendar, then eod + splits + div for each of the 4 listings.
    assert (run.rule_set_version, run.provider_calls, run.outcome_detail) == (
        "market-rules@1.4.0",
        13,
        None,
    )
    assert "/api/eod/SPY.US" in transport.requests
    by_ticker = {row[0]: row for row in loaded}
    assert set(by_ticker) == {"AAPL", "KO", "GOOGL", "GOOG"}
    for ticker in ("AAPL", "KO", "GOOGL", "GOOG"):
        assert by_ticker[ticker][1] == date(2007, 1, 3)
        assert by_ticker[ticker][2] == date(2026, 12, 21)
        assert by_ticker[ticker][4]

    assert await scalar(engine, "SELECT count(*) FROM trading_days") == by_ticker["AAPL"][3]
    split = await scalar(
        engine,
        "SELECT ratio_numerator::text || '/' || ratio_denominator::text FROM corporate_actions a"
        " JOIN listings l ON l.id = a.listing_id WHERE l.ticker = 'AAPL' AND a.kind = 'SPLIT'"
        " AND a.effective_date = '2020-08-31'",
    )
    assert split == "4/1"

    # History starts on the calendar's first day, so no row while the window is cut by it.
    first_measure = await scalar(
        engine,
        "SELECT min(m.trade_date) FROM listing_market_measures m JOIN listings l"
        " ON l.id = m.listing_id WHERE l.ticker = 'AAPL'",
    )
    assert first_measure == date(2008, 1, 2)
    valid_days_after_window = await scalar(
        engine,
        "SELECT count(*) FROM price_bars b JOIN listings l ON l.id = b.listing_id"
        " WHERE l.ticker = 'AAPL' AND b.check_failed IS NULL AND b.trade_date >= '2008-01-02'",
    )
    measures = await scalar(
        engine,
        "SELECT count(*) FROM listing_market_measures m JOIN listings l ON l.id = m.listing_id"
        " WHERE l.ticker = 'AAPL'",
    )
    assert measures == valid_days_after_window

    # Apple: one company row per measured day; the latest row is the 2026-12-21 close.
    async with engine.connect() as connection:
        latest = (
            await connection.execute(
                text(
                    "SELECT trade_date, close, market_cap, enterprise_value, ev_status"
                    " FROM company_market_latest WHERE company_id = :id"
                ),
                {"id": ids["apple"]},
            )
        ).one()
    assert latest.trade_date == date(2026, 12, 21)
    assert latest.close == Decimal("342.010000")
    assert latest.market_cap == Decimal("5130150000000.00")  # 15e9 x 342.01
    assert latest.enterprise_value == Decimal("5200150000000.00")  # + 100e9 - 30e9
    assert latest.ev_status == "VALUE"
    company_rows = await scalar(
        engine,
        "SELECT count(*) FROM company_market_measures WHERE company_id = :id",
        id=ids["apple"],
    )
    assert company_rows == measures

    await assert_coverage(engine)

    # Coca-Cola has no share count yet: its company measures wait for fundamentals (I1), while
    # its own price measures load.
    ko_rows = await scalar(
        engine,
        "SELECT count(*) FROM company_market_latest WHERE company_id = :id",
        id=ids["coca_cola"],
    )
    assert ko_rows == 0
    assert await scalar(
        engine,
        "SELECT count(*) FROM listing_market_measures m JOIN listings l ON l.id = m.listing_id"
        " WHERE l.ticker = 'KO'",
    )

    # Once fundamentals has looked and found no share count, a market cap of nothing is stored
    # as unavailable, never zero.
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE companies SET class_facts_loaded_at = now() WHERE id = :id"),
            {"id": ids["coca_cola"]},
        )
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED
    ko_status = await scalar(
        engine,
        "SELECT ev_reason FROM company_market_latest WHERE company_id = :id",
        id=ids["coca_cola"],
    )
    assert ko_status == "NO_MARKET_CAP"


async def test_a_multi_class_company_waits_for_its_class_counts_then_gets_every_day_once(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    ids = await seed_universe(engine)
    await seed_facts(
        engine,
        ids["alphabet"],  # type: ignore[arg-type]
        [("shares_outstanding", "12000000000", date(2026, 1, 28), 2025)],
        filed=date(2026, 2, 4),
    )

    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED

    alphabet_listing_rows = await scalar(
        engine,
        "SELECT count(*) FROM listing_market_measures m JOIN listings l ON l.id = m.listing_id"
        " WHERE l.ticker = 'GOOGL'",
    )
    waiting = await scalar(
        engine,
        "SELECT count(*) FROM company_market_measures WHERE company_id = :id",
        id=ids["alphabet"],
    )
    assert isinstance(alphabet_listing_rows, int)
    assert alphabet_listing_rows > 4_000
    assert waiting == 0

    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE companies SET class_facts_loaded_at = now() WHERE id = :id"),
            {"id": ids["alphabet"]},
        )
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED

    async with engine.connect() as connection:
        counts = (
            await connection.execute(
                text(
                    "SELECT count(*), count(*) FILTER (WHERE market_cap_partial),"
                    " count(DISTINCT computed_at) FROM company_market_measures"
                    " WHERE company_id = :id"
                ),
                {"id": ids["alphabet"]},
            )
        ).one()
    assert counts[0] == alphabet_listing_rows
    assert counts[1] == 0
    assert counts[2] == 1  # every historical day written by the one run, once
