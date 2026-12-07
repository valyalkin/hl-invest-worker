"""A second run while the job's lock is held elsewhere is skipped and writes nothing."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from repository.job_run.advisory_lock import LOCK_KEY_SQL
from runner import cli
from runner.dependencies import build


async def test_a_held_lock_skips_the_run(
    settings: Settings, engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    async with engine.connect() as holder:
        assert await holder.scalar(
            text(f"SELECT pg_try_advisory_lock({LOCK_KEY_SQL})"), {"name": "heartbeat"}
        )

        code = await cli.main(
            ["run", "heartbeat"], load_settings=lambda: settings, build_dependencies=build
        )

        await holder.scalar(
            text(f"SELECT pg_advisory_unlock({LOCK_KEY_SQL})"), {"name": "heartbeat"}
        )

    assert code == 0
    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM job_runs")) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(
        line["event"] == "job_run_skipped" and line["reason"] == "already running" for line in lines
    )


async def test_the_lock_is_released_after_a_run(settings: Settings, engine: AsyncEngine) -> None:
    assert await cli.main(["run", "heartbeat"], load_settings=lambda: settings) == 0
    assert await cli.main(["run", "heartbeat"], load_settings=lambda: settings) == 0

    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM job_runs")) == 2
