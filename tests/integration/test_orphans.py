"""A RUNNING row left by a killed run is failed by the next run, which then succeeds."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from runner import cli


async def test_an_orphan_is_failed_before_the_new_run(
    settings: Settings, engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    orphan = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO job_runs (id, job_name, status, started_at, worker_version) "
                "VALUES (:id, 'heartbeat', 'RUNNING', now() - interval '1 day', 'old')"
            ),
            {"id": orphan},
        )

    assert await cli.main(["run", "heartbeat"], load_settings=lambda: settings) == 0

    async with engine.connect() as connection:
        rows = (
            (
                await connection.execute(
                    text("SELECT id, status, failure_reason FROM job_runs ORDER BY started_at")
                )
            )
            .mappings()
            .all()
        )
    assert (rows[0]["id"], rows[0]["status"], rows[0]["failure_reason"]) == (
        orphan,
        "FAILED",
        "Interrupted before finishing",
    )
    assert rows[1]["status"] == "SUCCEEDED"
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(line["event"] == "orphan_runs_failed" and line["count"] == 1 for line in lines)
