"""The composition root: settings -> database -> repositories -> services. Nothing else builds
collaborators; tests build their own from the same parts."""

from dataclasses import dataclass

from config.settings import Settings
from repository.database.engine import Database
from repository.job_run.advisory_lock import AdvisoryLock
from service.clock import SystemClock
from service.job_run.job_run_service import JobLock, JobRunService
from service.job_run.run_recorder import DatabaseRunRecorder


@dataclass(frozen=True)
class Dependencies:
    database: Database
    job_runs: JobRunService
    # The per-job lock on its own, for a command that must not overlap a job (recalculation).
    lock: JobLock

    async def close(self) -> None:
        await self.database.dispose()


def build(settings: Settings) -> Dependencies:
    database = Database(settings.database)
    lock = AdvisoryLock(database)
    service = JobRunService(
        recorder=DatabaseRunRecorder(database),
        lock=lock,
        clock=SystemClock(),
        worker_version=settings.app.worker_version,
    )
    return Dependencies(database=database, job_runs=service, lock=lock)
