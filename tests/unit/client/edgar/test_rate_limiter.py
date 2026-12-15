"""No more than max_rps starts in any one-second window, never more than max_in_flight open
(SC-007), on fake time."""

import asyncio

import pytest

from client.edgar.rate_limiter import RateLimiter


class FakeTime:
    """Monotonic time that only moves when a task sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def max_starts_in_any_window(starts: list[float]) -> int:
    return max(sum(1 for t in starts if s <= t < s + 1.0) for s in starts)


async def test_100_calls_never_exceed_max_rps_in_any_second() -> None:
    clock = FakeTime()
    limiter = RateLimiter(max_rps=8, max_in_flight=4, monotonic=clock.monotonic, sleep=clock.sleep)
    starts: list[float] = []

    async def call() -> None:
        async with limiter.slot():
            starts.append(clock.now)
            await asyncio.sleep(0)

    await asyncio.gather(*(call() for _ in range(100)))

    assert len(starts) == 100
    assert max_starts_in_any_window(starts) <= 8
    # The limiter waits only as long as it must: 100 calls at 8/s take about 12 s.
    assert 11.0 <= clock.now <= 13.0


async def test_never_more_than_max_in_flight_are_open() -> None:
    clock = FakeTime()
    limiter = RateLimiter(max_rps=10, max_in_flight=3, monotonic=clock.monotonic, sleep=clock.sleep)
    open_now = 0
    peak = 0

    async def call() -> None:
        nonlocal open_now, peak
        async with limiter.slot():
            open_now += 1
            peak = max(peak, open_now)
            await clock.sleep(0.5)  # a slow response
            open_now -= 1

    await asyncio.gather(*(call() for _ in range(20)))

    assert peak == 3


async def test_a_quiet_limiter_does_not_wait() -> None:
    clock = FakeTime()
    limiter = RateLimiter(max_rps=8, max_in_flight=4, monotonic=clock.monotonic, sleep=clock.sleep)

    for _ in range(8):
        async with limiter.slot():
            pass

    assert clock.now == 0.0


@pytest.mark.parametrize(("rps", "in_flight"), [(0, 1), (1, 0)])
def test_limits_below_one_are_refused(rps: int, in_flight: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RateLimiter(max_rps=rps, max_in_flight=in_flight)
