"""[RunRecorder] over the database: each write is its own unit of work, committed at once."""

from model.domain.job_run import JobRun, RunCounts
from repository.database.engine import Database


class DatabaseRunRecorder:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def fail_orphans(self, job_name: str, reason: str) -> int:
        async with self._database.unit_of_work() as uow:
            count = await uow.job_runs.fail_orphans(job_name, reason)
            await uow.commit()
            return count

    async def start(
        self, job_name: str, worker_version: str, rule_set_version: str | None = None
    ) -> JobRun:
        async with self._database.unit_of_work() as uow:
            run = await uow.job_runs.start(job_name, worker_version, rule_set_version)
            await uow.commit()
            return run

    async def succeed(self, run: JobRun, counts: RunCounts) -> JobRun:
        async with self._database.unit_of_work() as uow:
            finished = await uow.job_runs.succeed(run.id, counts)
            await uow.commit()
            return finished

    async def fail(self, run: JobRun, reason: str) -> JobRun:
        async with self._database.unit_of_work() as uow:
            finished = await uow.job_runs.fail(run.id, reason)
            await uow.commit()
            return finished
