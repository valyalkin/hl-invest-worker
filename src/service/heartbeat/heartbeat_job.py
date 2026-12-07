"""The heartbeat: proves the schedule, the database connection and run recording work.

It makes no external call and writes nothing but its own run row (which the runner writes).
"""

import asyncio

from model.domain.job_run import RunCounts


class HeartbeatJob:
    def __init__(self, delay_seconds: int = 0) -> None:
        # Dev/test only (HEARTBEAT_DELAY_SECONDS): lets overlap and stop handling be exercised.
        self._delay_seconds = delay_seconds

    async def __call__(self) -> RunCounts:
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        return RunCounts(fetched=0, rejected=0, written=0)
