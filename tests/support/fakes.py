"""In-memory stand-ins for the run's collaborators, for unit tests of the service and the CLI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from model.domain.job import Job
from model.domain.job_run import JobRun, JobRunStatus, RunCounts

HEARTBEAT = Job(
    id=uuid4(),
    name="heartbeat",
    display_name="Heartbeat",
    stale_after=timedelta(hours=48),
    max_duration=timedelta(hours=1),
)


class FakeRecorder:
    def __init__(self, orphans: int = 0) -> None:
        self.orphans = orphans
        self.events: list[str] = []
        self.runs: dict[str, JobRun] = {}

    async def fail_orphans(self, job_name: str, reason: str) -> int:
        self.events.append(f"fail_orphans:{job_name}:{reason}")
        return self.orphans

    async def start(
        self, job_name: str, worker_version: str, rule_set_version: str | None = None
    ) -> JobRun:
        run = JobRun(
            id=uuid4(),
            job_name=job_name,
            status=JobRunStatus.RUNNING,
            started_at=datetime.now(UTC),
            worker_version=worker_version,
            rule_set_version=rule_set_version,
        )
        self.events.append("start")
        self.runs[str(run.id)] = run
        return run

    async def succeed(self, run: JobRun, counts: RunCounts) -> JobRun:
        self.events.append("succeed")
        finished = run.model_copy(
            update={
                "status": JobRunStatus.SUCCEEDED,
                "finished_at": datetime.now(UTC),
                "counts": counts,
            }
        )
        self.runs[str(run.id)] = finished
        return finished

    async def fail(self, run: JobRun, reason: str) -> JobRun:
        self.events.append(f"fail:{reason}")
        finished = run.model_copy(
            update={
                "status": JobRunStatus.FAILED,
                "finished_at": datetime.now(UTC),
                "failure_reason": reason,
            }
        )
        self.runs[str(run.id)] = finished
        return finished

    @property
    def last(self) -> JobRun:
        return list(self.runs.values())[-1]


class FakeLock:
    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.held = False
        self.released = False

    @asynccontextmanager
    async def hold(self, job_name: str) -> AsyncIterator[bool]:
        self.held = self.available
        try:
            yield self.available
        finally:
            self.released = self.available


class StepClock:
    """Each reading is 0.25 s after the previous one."""

    def __init__(self) -> None:
        self._now = 100.0

    def monotonic(self) -> float:
        self._now += 0.25
        return self._now
