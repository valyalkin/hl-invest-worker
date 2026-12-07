"""The worker as a real process: SIGTERM is recorded and exits 143; kill -9 leaves an orphan that
the next run sweeps (contracts/worker-cli.md, quickstart §4)."""

import asyncio
import json
import signal
import sys
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.settings import Settings
from tests.integration.conftest import SRC, worker_env

STOP_BUDGET_SECONDS = 30


async def start_worker(settings: Settings) -> asyncio.subprocess.Process:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "main",
        "run",
        "heartbeat",
        cwd=SRC,
        env=worker_env(settings, HEARTBEAT_DELAY_SECONDS="30"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None
    while True:
        line = await asyncio.wait_for(process.stdout.readline(), 30)
        assert line, "the worker exited before starting the run"
        if json.loads(line)["event"] == "job_run_started":
            return process


async def test_sigterm_records_the_stop_and_exits_143(
    settings: Settings, engine: AsyncEngine
) -> None:
    process = await start_worker(settings)
    sent = time.monotonic()

    process.send_signal(signal.SIGTERM)
    code = await asyncio.wait_for(process.wait(), STOP_BUDGET_SECONDS)

    assert code == 143
    assert time.monotonic() - sent < STOP_BUDGET_SECONDS
    async with engine.connect() as connection:
        row = (await connection.execute(text("SELECT status, failure_reason FROM job_runs"))).one()
    assert tuple(row) == ("FAILED", "Stopped by the platform")


async def test_kill_9_leaves_running_and_the_next_run_sweeps_it(
    settings: Settings, engine: AsyncEngine
) -> None:
    process = await start_worker(settings)

    process.kill()
    await process.wait()
    async with engine.connect() as connection:
        assert await connection.scalar(text("SELECT status FROM job_runs")) == "RUNNING"

    rerun = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "main", "run", "heartbeat", cwd=SRC, env=worker_env(settings)
    )
    assert await asyncio.wait_for(rerun.wait(), 60) == 0

    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text("SELECT status, failure_reason FROM job_runs ORDER BY started_at")
            )
        ).all()
    assert [tuple(r) for r in rows] == [
        ("FAILED", "Interrupted before finishing"),
        ("SUCCEEDED", None),
    ]
