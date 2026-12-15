"""SEC fair access: at most `max_rps` request starts in any one-second window, and at most
`max_in_flight` requests open at once, shared by every task of a run (research R-104, SC-007)."""

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

WINDOW_SECONDS = 1.0

type Monotonic = Callable[[], float]
type Sleep = Callable[[float], Awaitable[None]]


class RateLimiter:
    """A sliding one-second window of start times plus an in-flight semaphore.

    `async with limiter.slot():` waits for a free in-flight place, then for the window to allow
    one more start. The clock and sleep are injectable so tests run on fake time.
    """

    def __init__(
        self,
        max_rps: int,
        max_in_flight: int,
        monotonic: Monotonic = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if max_rps < 1 or max_in_flight < 1:
            raise ValueError("max_rps and max_in_flight must be at least 1")
        self._max_rps = max_rps
        self._monotonic = monotonic
        self._sleep = sleep
        self._starts: deque[float] = deque()
        self._schedule = asyncio.Lock()
        self._in_flight = asyncio.Semaphore(max_in_flight)

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        async with self._in_flight:
            await self._wait_for_window()
            yield

    async def _wait_for_window(self) -> None:
        # One task at a time decides its start, so two never take the same free place.
        async with self._schedule:
            while True:
                now = self._monotonic()
                while self._starts and now - self._starts[0] >= WINDOW_SECONDS:
                    self._starts.popleft()
                if len(self._starts) < self._max_rps:
                    self._starts.append(now)
                    return
                await self._sleep(WINDOW_SECONDS - (now - self._starts[0]))
