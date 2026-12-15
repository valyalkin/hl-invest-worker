"""Each job touches only its own tables (001 research R-016; 002 worker-cli.md "Database access
rules")."""

import re

from sqlalchemy import event
from sqlalchemy.engine import Connection, ExecutionContext

from config.settings import Settings
from runner import cli
from runner.dependencies import Dependencies, build
from tests.support.fundamentals import fundamentals_job, run_fundamentals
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

    universe = {"companies", "listings", "listing_ticker_history"}
    tables = {match.lower() for statement in statements for match in TABLE.findall(statement)}
    written = {
        table.lower()
        for statement in statements
        if WRITE.match(statement)
        for table in TABLE.findall(statement)
    }
    assert tables <= {"jobs", "job_runs"} | universe, tables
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

    owned = {"filings", "financial_facts", "fact_gaps", "company_coverage", "companies"}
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
    assert tables <= {"jobs", "job_runs", "fact_definitions"} | owned, tables
    assert written <= {"job_runs"} | owned, written
    assert {"filings", "financial_facts", "job_runs"} <= written
    append_only = re.compile(r"^\s*(UPDATE|DELETE)\b.*\b(filings|financial_facts)\b", re.I | re.S)
    assert not [s for s in statements if append_only.match(s)]
    company_updates = [s for s in statements if re.match(r"^\s*UPDATE\s+companies\b", s, re.I)]
    assert all("facts_loaded" in s for s in company_updates), company_updates
    assert not any(re.match(r"^\s*(CREATE|ALTER|DROP|TRUNCATE)\b", s, re.I) for s in statements)
