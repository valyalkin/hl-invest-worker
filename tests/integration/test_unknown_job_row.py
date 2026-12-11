"""A job in the CLI registry without a `jobs` row exits 2 and writes nothing."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from runner import cli, registry
from service.heartbeat.heartbeat_job import HeartbeatJob


async def test_a_registered_job_without_a_row_exits_2(
    settings: Settings, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        registry.JOBS, "not-migrated", lambda _settings, _dependencies: HeartbeatJob()
    )

    assert await cli.main(["run", "not-migrated"], load_settings=lambda: settings) == 2

    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM job_runs")) == 0
