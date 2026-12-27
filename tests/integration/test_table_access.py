"""Each job touches only its own tables (001 research R-016; 002 worker-cli.md "Database access
rules")."""

import re
from datetime import date

from sqlalchemy import event
from sqlalchemy.engine import Connection, ExecutionContext

from config.settings import Settings
from runner import cli
from runner.dependencies import Dependencies, build
from tests.integration.test_fx_run import fx_job
from tests.support.fundamentals import fundamentals_job, run_fundamentals, seed_company
from tests.support.prices import forget_trading_day, prices_job, run_prices, seed_listing
from tests.support.universe import run_job, universe_job

# `ON CONFLICT ... DO UPDATE SET` names no table.
TABLE = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+(?!SET\b)([a-z_][a-z0-9_.]*)", re.IGNORECASE)
WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP)\b", re.IGNORECASE)


async def test_only_jobs_is_read_and_only_job_runs_is_written(settings: Settings) -> None:
    statements: list[str] = []
    captured: list[Dependencies] = []

    def capture(
        _conn: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,  # noqa: FBT001 - SQLAlchemy's event signature
    ) -> None:
        statements.append(statement)

    def build_capturing(s: Settings) -> Dependencies:
        dependencies = build(s)
        event.listen(dependencies.database.engine.sync_engine, "before_cursor_execute", capture)
        captured.append(dependencies)
        return dependencies

    assert (
        await cli.main(
            ["run", "heartbeat"], load_settings=lambda: settings, build_dependencies=build_capturing
        )
        == 0
    )

    tables = {match.lower() for statement in statements for match in TABLE.findall(statement)}
    written = {
        table.lower()
        for statement in statements
        if WRITE.match(statement)
        for table in TABLE.findall(statement)
    }
    assert tables <= {"jobs", "job_runs"}, tables
    assert written == {"job_runs"}
    assert not any(
        re.match(r"^\s*(CREATE|ALTER|DROP|TRUNCATE|DELETE)\b", s, re.IGNORECASE) for s in statements
    )


async def test_universe_refresh_touches_only_the_universe_tables(settings: Settings) -> None:
    statements: list[str] = []

    def capture(
        _conn: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,  # noqa: FBT001 - SQLAlchemy's event signature
    ) -> None:
        statements.append(statement)

    dependencies = build(settings)
    event.listen(dependencies.database.engine.sync_engine, "before_cursor_execute", capture)
    try:
        await run_job(dependencies, universe_job(dependencies))
    finally:
        await dependencies.close()

    universe = {
        "companies",
        "listings",
        "listing_ticker_history",
        "listing_primary_changes",
        "universe_run_changes",
    }
    # 003: read for market cap, traded value and last bar dates; never written by this job.
    # The one write to them: removing a listing that is not a share class (T117), with its prices
    # and measures; the fixtures have none, so this run never deletes.
    market = {"price_bars", "listing_market_measures", "company_market_latest", "trading_days"}
    # T117: the latest cover page's class tickers tell a note from a share class.
    market |= {"class_share_counts"}
    tables = {match.lower() for statement in statements for match in TABLE.findall(statement)}
    written = {
        table.lower()
        for statement in statements
        if WRITE.match(statement)
        for table in TABLE.findall(statement)
    }
    assert tables <= {"jobs", "job_runs"} | universe | market, tables
    assert written <= {"job_runs"} | universe, written
    assert {"companies", "listings", "job_runs"} <= written
    assert not any(
        re.match(r"^\s*(CREATE|ALTER|DROP|TRUNCATE|DELETE)\b", s, re.I) for s in statements
    )


async def test_fundamentals_refresh_writes_only_its_tables_and_never_rewrites_facts(
    settings: Settings,
) -> None:
    statements: list[str] = []

    def capture(
        _conn: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,  # noqa: FBT001 - SQLAlchemy's event signature
    ) -> None:
        statements.append(statement)

    dependencies = build(settings)
    try:
        await run_job(dependencies, universe_job(dependencies))
        event.listen(dependencies.database.engine.sync_engine, "before_cursor_execute", capture)
        await run_fundamentals(dependencies, fundamentals_job(dependencies))
    finally:
        await dependencies.close()

    owned = {
        "filings",
        "financial_facts",
        "fact_gaps",
        "company_coverage",
        "companies",
        "class_share_counts",
        "fact_exclusions",  # 003 T117: versions wrong in scale, insert only
    }
    # 003: listings are read to count a company's share classes, never written.
    read_only = {"listings"}
    # `IS DISTINCT FROM companies.<column>` matches the pattern too; keep the table part.
    tables = {
        match.lower().split(".")[0]
        for statement in statements
        for match in TABLE.findall(statement)
    }
    written = {
        table.lower()
        for statement in statements
        if WRITE.match(statement)
        for table in TABLE.findall(statement)
    }
    assert tables <= {"jobs", "job_runs", "fact_definitions"} | owned | read_only, tables
    assert written <= {"job_runs"} | owned, written
    assert {"filings", "financial_facts", "job_runs"} <= written
    append_only = re.compile(
        r"^\s*(UPDATE|DELETE)\b.*\b(filings|financial_facts|fact_exclusions)\b", re.I | re.S
    )
    assert not [s for s in statements if append_only.match(s)]
    company_updates = [s for s in statements if re.match(r"^\s*UPDATE\s+companies\b", s, re.I)]
    # The load stamps, and (003 R-212) the class whose splits apply to the share facts.
    assert all("facts_loaded" in s or "share_class_basis" in s for s in company_updates), (
        company_updates
    )
    assert not any(re.match(r"^\s*(CREATE|ALTER|DROP|TRUNCATE)\b", s, re.I) for s in statements)


async def test_prices_daily_writes_only_its_tables_and_updates_bars_only_with_a_revision(
    settings: Settings,
) -> None:
    statements: list[str] = []

    def capture(
        _conn: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,  # noqa: FBT001 - SQLAlchemy's event signature
    ) -> None:
        statements.append(statement)

    dependencies = build(settings)
    try:
        engine = dependencies.database.engine
        company = await seed_company(engine, 21344)
        await seed_listing(engine, company, "KO")
        event.listen(engine.sync_engine, "before_cursor_execute", capture)
        await run_prices(dependencies, prices_job(dependencies))
        await forget_trading_day(engine, date(2026, 12, 21))
        await run_prices(dependencies, prices_job(dependencies))
    finally:
        await dependencies.close()

    owned = {
        "trading_days",
        "price_bars",
        "price_bar_revisions",
        "corporate_actions",
        "listing_market_measures",
        "company_market_measures",
        "company_market_latest",
        "price_coverage",
        "listings",
    }
    # class_share_counts: whether a company has loaded class counts (they price each class).
    read_only = {"companies", "financial_facts", "fact_definitions", "jobs", "class_share_counts"}
    capture_tables = {
        match.lower().split(".")[0]
        for statement in statements
        if not statement.lstrip().upper().startswith("DELETE FROM TRADING_DAYS")
        for match in TABLE.findall(statement)
    }
    written = {
        table.lower()
        for statement in statements
        if WRITE.match(statement) and "DELETE FROM trading_days" not in statement
        for table in TABLE.findall(statement)
    }
    assert capture_tables <= {"job_runs"} | owned | read_only, capture_tables
    assert written <= {"job_runs"} | owned, written
    listing_updates = [s for s in statements if re.match(r"^\s*UPDATE\s+listings\b", s, re.I)]
    assert listing_updates
    assert all("history_loaded_at" in s for s in listing_updates), listing_updates
    bar_updates = [s for s in statements if re.match(r"^\s*UPDATE\s+price_bars\b", s, re.I)]
    revision_inserts = [
        s for s in statements if re.match(r"^\s*INSERT\s+INTO\s+price_bar_revisions\b", s, re.I)
    ]
    assert len(bar_updates) == len(revision_inserts)
    append_only = re.compile(
        r"^\s*(UPDATE|DELETE)\b.*\b(listing_market_measures|company_market_measures|"
        r"corporate_actions|price_bar_revisions|trading_days)\b",
        re.I | re.S,
    )
    assert not [
        s for s in statements if append_only.match(s) and "DELETE FROM trading_days" not in s
    ]


async def test_fx_daily_writes_only_fx_rates_and_never_rewrites_one(settings: Settings) -> None:
    statements: list[str] = []

    def capture(
        _conn: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext | None,
        _executemany: bool,  # noqa: FBT001 - SQLAlchemy's event signature
    ) -> None:
        statements.append(statement)

    dependencies = build(settings)
    try:
        event.listen(dependencies.database.engine.sync_engine, "before_cursor_execute", capture)
        await run_job(dependencies, fx_job(dependencies), "fx-daily")
    finally:
        await dependencies.close()

    tables = {m.lower() for s in statements for m in TABLE.findall(s)}
    written = {m.lower() for s in statements if WRITE.match(s) for m in TABLE.findall(s)}
    assert tables <= {"fx_rates", "job_runs", "jobs"}, tables
    assert written <= {"fx_rates", "job_runs"}, written
    rewrites = re.compile(r"^\s*(UPDATE|DELETE)\s+(FROM\s+)?fx_rates", re.I)
    assert not [s for s in statements if rewrites.match(s)]
