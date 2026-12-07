"""One heartbeat run against the Flyway-built schema writes exactly one SUCCEEDED row."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from runner import cli
from runner.dependencies import build
from tests.support.settings import make_settings


async def test_a_run_records_one_succeeded_row_and_logs_its_summary(
    settings: Settings, engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await cli.main(
        ["run", "heartbeat"], load_settings=lambda: settings, build_dependencies=build
    )

    assert code == 0
    async with engine.connect() as connection:
        rows = (await connection.execute(text("SELECT * FROM job_runs"))).mappings().all()
    assert len(rows) == 1
    row = rows[0]
    assert row["job_name"] == "heartbeat"
    assert row["status"] == "SUCCEEDED"
    assert (row["records_fetched"], row["records_rejected"], row["records_written"]) == (0, 0, 0)
    assert row["worker_version"] == "test-1"
    assert row["failure_reason"] is None
    assert row["finished_at"] >= row["started_at"]

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    finished = next(line for line in lines if line["event"] == "job_run_finished")
    assert finished["runId"] == str(row["id"])
    assert finished["outcome"] == "SUCCEEDED"
    assert {"fetched", "rejected", "written", "durationMs", "timestamp", "level"} <= finished.keys()
    started = next(line for line in lines if line["event"] == "job_run_started")
    assert started["workerVersion"] == "test-1"


async def test_the_worker_version_comes_from_settings(
    settings: Settings, engine: AsyncEngine
) -> None:
    versioned = make_settings(
        host=settings.database.host,
        port=settings.database.port,
        name=settings.database.name,
        username=settings.database.username.get_secret_value(),
        password=settings.database.password.get_secret_value(),
        worker_version="12-a1b2c3d",
    )

    assert await cli.main(["run", "heartbeat"], load_settings=lambda: versioned) == 0

    async with engine.connect() as connection:
        version = await connection.scalar(text("SELECT worker_version FROM job_runs"))
    assert version == "12-a1b2c3d"
