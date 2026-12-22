"""The synced schema copy includes 003's migrations (V6-V8 and the MARKET guide entries), so every
worker integration test runs against the backend's real 003 schema (task T013)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MARKET_TABLES = {
    "trading_days",
    "price_bars",
    "price_bar_revisions",
    "corporate_actions",
    "listing_market_measures",
    "company_market_measures",
    "company_market_latest",
    "price_coverage",
    "fx_rates",
    "listing_primary_changes",
    "class_share_counts",
    "universe_run_changes",
}


async def test_the_003_migrations_are_applied(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        versions = (
            await connection.execute(
                text("SELECT version FROM flyway_schema_history WHERE version IS NOT NULL")
            )
        ).scalars()
        tables = (
            await connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            )
        ).scalars()

        assert {"6", "7", "8"} <= set(versions)
        assert set(tables) >= MARKET_TABLES


async def test_the_market_jobs_and_guide_entries_exist(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        jobs = (
            await connection.execute(
                text("SELECT name FROM jobs WHERE name IN ('prices-daily', 'fx-daily')")
            )
        ).scalars()
        market_keys = (
            await connection.execute(
                text("SELECT key FROM fact_definitions WHERE statement_group = 'MARKET'")
            )
        ).scalars()

        assert sorted(jobs) == ["fx-daily", "prices-daily"]
        assert len(list(market_keys)) == 7
