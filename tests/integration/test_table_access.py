"""Each job touches only its own tables (001 research R-016; 002 worker-cli.md "Database access
rules")."""

import re

from sqlalchemy import event
from sqlalchemy.engine import Connection, ExecutionContext

from config.settings import Settings
from runner import cli
from runner.dependencies import Dependencies, build
from tests.support.universe import run_job, universe_job

TABLE = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+([a-z_][a-z0-9_.]*)", re.IGNORECASE)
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
