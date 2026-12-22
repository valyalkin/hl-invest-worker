"""Writes to `job_runs`: the only table the worker writes (research R-016).

Times come from the database clock (`now()`), the same clock the backend compares them with.
Every write flushes; the service commits.
"""

from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.job_run import JobRun, JobRunStatus, OutcomeDetail, RunCounts
from repository.database.errors import translate_connection_errors
from repository.job_run.job_run_entity import JobRunEntity


class JobRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def fail_orphans(self, job_name: str, reason: str) -> int:
        """Mark this job's `RUNNING` rows `FAILED`. Called only while holding the job's lock, so
        any such row belongs to a run that died without recording its end."""
        async with translate_connection_errors():
            result = await self._session.execute(
                update(JobRunEntity)
                .where(
                    JobRunEntity.job_name == job_name,
                    JobRunEntity.status == JobRunStatus.RUNNING.value,
                )
                .values(
                    status=JobRunStatus.FAILED.value,
                    finished_at=func.greatest(func.now(), JobRunEntity.started_at),
                    failure_reason=reason,
                )
                .returning(JobRunEntity.id)
            )
            return len(result.all())

    async def start(
        self, job_name: str, worker_version: str, rule_set_version: str | None = None
    ) -> JobRun:
        entity = JobRunEntity(
            id=uuid4(),
            job_name=job_name,
            status=JobRunStatus.RUNNING.value,
            started_at=func.now(),
            records_fetched=0,
            records_rejected=0,
            records_written=0,
            worker_version=worker_version,
            rule_set_version=rule_set_version,
        )
        async with translate_connection_errors():
            self._session.add(entity)
            await self._session.flush()
            await self._session.refresh(entity)
        return _to_model(entity)

    async def succeed(self, run_id: UUID, counts: RunCounts) -> JobRun:
        return await self._finish(
            run_id,
            status=JobRunStatus.SUCCEEDED,
            records_fetched=counts.fetched,
            records_rejected=counts.rejected,
            records_written=counts.written,
            failure_reason=None,
            provider_calls=counts.provider_calls,
            outcome_detail=None if counts.outcome_detail is None else counts.outcome_detail.value,
        )

    async def fail(self, run_id: UUID, reason: str) -> JobRun:
        return await self._finish(run_id, status=JobRunStatus.FAILED, failure_reason=reason)

    async def _finish(
        self,
        run_id: UUID,
        status: JobRunStatus,
        failure_reason: str | None,
        **counts: int | str | None,
    ) -> JobRun:
        async with translate_connection_errors():
            result = await self._session.execute(
                update(JobRunEntity)
                .where(JobRunEntity.id == run_id)
                .values(
                    status=status.value,
                    finished_at=func.greatest(func.now(), JobRunEntity.started_at),
                    failure_reason=failure_reason,
                    **counts,
                )
                .returning(JobRunEntity)
            )
            entity = result.scalar_one()
        return _to_model(entity)

    async def running_id(self, job_name: str) -> UUID | None:
        """The job's RUNNING run: the job lock allows only one at a time (003 review rows)."""
        e = JobRunEntity
        query = (
            select(e.id)
            .where(e.job_name == job_name, e.status == "RUNNING")
            .order_by(e.started_at.desc())
            .limit(1)
        )
        async with translate_connection_errors():
            return (await self._session.scalars(query)).first()

    async def get(self, run_id: UUID) -> JobRun | None:
        async with translate_connection_errors():
            entity = await self._session.scalar(
                select(JobRunEntity).where(JobRunEntity.id == run_id)
            )
        return None if entity is None else _to_model(entity)


def _to_model(entity: JobRunEntity) -> JobRun:
    return JobRun(
        id=entity.id,
        job_name=entity.job_name,
        status=JobRunStatus(entity.status),
        started_at=entity.started_at,
        finished_at=entity.finished_at,
        counts=RunCounts(
            fetched=entity.records_fetched,
            rejected=entity.records_rejected,
            written=entity.records_written,
            provider_calls=entity.provider_calls,
            outcome_detail=None
            if entity.outcome_detail is None
            else OutcomeDetail(entity.outcome_detail),
        ),
        failure_reason=entity.failure_reason,
        worker_version=entity.worker_version,
        rule_set_version=entity.rule_set_version,
    )
