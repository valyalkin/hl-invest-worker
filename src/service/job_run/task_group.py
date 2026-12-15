"""Concurrent per-company work for the EDGAR jobs."""

import asyncio
from collections.abc import Coroutine, Iterable
from typing import Any

from error.exceptions import WorkerException


async def run_all(work: Iterable[Coroutine[Any, Any, None]]) -> None:
    """Runs every coroutine; the first worker exception cancels the rest and is re-raised as is
    (not wrapped in an ExceptionGroup), so the run records its safe message."""
    try:
        async with asyncio.TaskGroup() as group:
            for coroutine in work:
                group.create_task(coroutine)
    except ExceptionGroup as failures:
        first = next((e for e in failures.exceptions if isinstance(e, WorkerException)), None)
        if first is None:
            raise
        raise first from None
