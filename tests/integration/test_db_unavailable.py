"""An unreachable database: exit 1 quickly, a log line naming the failure, never the password."""

import asyncio
import json
import socket
import sys
import time

from config.settings import Settings
from tests.integration.conftest import SRC, worker_env


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def test_an_unreachable_database_exits_1_without_leaking_the_password(
    settings: Settings,
) -> None:
    env = worker_env(settings) | {
        "DATABASE_HOST": "127.0.0.1",
        "DATABASE_PORT": str(closed_port()),
        "DATABASE_PASSWORD": "do-not-print-me",
    }
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "main",
        "run",
        "heartbeat",
        cwd=SRC,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(process.communicate(), 30)

    assert process.returncode == 1
    assert time.monotonic() - started < 10
    output = out.decode() + err.decode()
    assert "do-not-print-me" not in output
    events = [json.loads(line) for line in out.decode().splitlines()]
    failure = next(e for e in events if e["event"] == "job_run_not_started")
    assert failure["reason"] == "database unavailable"
