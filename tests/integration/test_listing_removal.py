"""A listing that is not a share class goes with everything stored for it; a primary never does;
each company's latest cover page gives its class tickers (003 T117)."""

from datetime import UTC, date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.class_share import ClassCount
from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import prices_job, run_prices, seed_listing

ALPHABET = 1652044
PER_LISTING = (
    "price_bars",
    "price_bar_revisions",
    "corporate_actions",
    "listing_market_measures",
    "price_coverage",
)


async def rows_for(engine: AsyncEngine, ticker: str) -> dict[str, int]:
    async with engine.connect() as connection:
        listing = await connection.scalar(
            text("SELECT id FROM listings WHERE ticker = :t"), {"t": ticker}
        )
        counts = {
            table: await connection.scalar(
                text(f"SELECT count(*) FROM {table} WHERE listing_id = :id"),
                {"id": listing},
            )
            for table in PER_LISTING
        }
    return {"listings": 0 if listing is None else 1} | counts


async def test_a_non_class_listing_is_removed_with_its_data_and_a_primary_never(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    company = await seed_company(engine, ALPHABET)
    googl = await seed_listing(engine, company, "GOOGL")
    goog = await seed_listing(engine, company, "GOOG", primary=False)
    assert await run_prices(dependencies, prices_job(dependencies)) is RunOutcome.SUCCEEDED
    before = await rows_for(engine, "GOOG")
    assert before["price_bars"] > 0
    assert before["listing_market_measures"] > 0

    async with dependencies.database.unit_of_work() as uow:
        await uow.listings.remove(goog)
        await uow.listings.remove(googl)  # the primary: refused
        await uow.commit()

    assert set((await rows_for(engine, "GOOG")).values()) == {0}
    kept = await rows_for(engine, "GOOGL")
    assert kept["listings"] == 1
    assert kept["price_bars"] > 0


async def test_the_latest_cover_page_gives_the_class_tickers(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    company = await seed_company(engine, ALPHABET)
    async with engine.begin() as connection:
        for accession, filed in (("old", date(2025, 2, 4)), ("new", date(2026, 2, 5))):
            await connection.execute(
                text(
                    "INSERT INTO filings (accession_number, company_id, form, filed_on,"
                    " period_end, source) VALUES (:a, :c, '10-K', :f, NULL, 'EDGAR')"
                ),
                {"a": accession, "c": company, "f": filed},
            )

    def count(accession: str, filed: date, member: str, symbol: str | None) -> ClassCount:
        return ClassCount(
            accession=accession,
            filed_on=filed,
            member=member,
            trading_symbol=symbol,
            shares=1000,
            as_of=filed,
        )

    async with dependencies.database.unit_of_work() as uow:
        await uow.class_shares.insert(
            company,
            [
                count("old", date(2025, 2, 4), "us-gaap:CommonClassAMember", "GOOGL"),
                count("old", date(2025, 2, 4), "us-gaap:CommonClassCMember", "OLD"),
                count("new", date(2026, 2, 5), "us-gaap:CommonClassAMember", "GOOGL"),
                count("new", date(2026, 2, 5), "us-gaap:CommonClassBMember", None),
                count("new", date(2026, 2, 5), "us-gaap:CommonClassCMember", "GOOG"),
            ],
            datetime.now(UTC),
        )
        await uow.commit()
        symbols = await uow.class_shares.latest_cover_symbols()

    assert symbols == {company: frozenset({"GOOGL", "GOOG"})}
