"""Run one job and record it (contracts/worker-cli.md "Run lifecycle", steps 4-8).

lock -> sweep orphans -> start (committed, so the backend sees RUNNING) -> execute ->
succeed or fail (committed) -> release the lock. Every step logs one JSON event.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol, runtime_checkable

from error import codes
from error.exceptions import WorkerException
from model.domain.job import Job
from model.domain.job_run import JobRun, RunCounts, RunOutcome
from service.clock import Clock

log = logging.getLogger(__name__)

type JobCallable = Callable[[], Awaitable[RunCounts]]

# How long recording "Stopped by the platform" may take after SIGTERM. Kubernetes' grace period
# is 30 s; this leaves room to release the lock and exit.
STOP_RECORD_BUDGET_SECONDS = 20.0


@runtime_checkable
class VersionedJob(Protocol):
    """A job driven by rule files exposes their version; it is stored on the run (002)."""

    @property
    def rule_set_version(self) -> str: ...


class RunRecorder(Protocol):
    """The writes a run needs, each in its own committed transaction."""

    async def fail_orphans(self, job_name: str, reason: str) -> int: ...
    async def start(
        self, job_name: str, worker_version: str, rule_set_version: str | None = None
    ) -> JobRun: ...
    async def succeed(self, run: JobRun, counts: RunCounts) -> JobRun: ...
    async def fail(self, run: JobRun, reason: str) -> JobRun: ...


class JobLock(Protocol):
    def hold(self, job_name: str) -> AbstractAsyncContextManager[bool]: ...


class JobRunService:
    def __init__(
        self,
        recorder: RunRecorder,
        lock: JobLock,
        clock: Clock,
        worker_version: str,
    ) -> None:
        self._recorder = recorder
        self._lock = lock
        self._clock = clock
        self._worker_version = worker_version

    async def run(self, job: Job, execute: JobCallable) -> RunOutcome:
        """Returns the outcome; re-raises `CancelledError` after recording the stop."""
        async with self._lock.hold(job.name) as acquired:
            if not acquired:
                log.info(
                    "job_run_skipped",
                    extra={"fields": {"job": job.name, "reason": "already running"}},
                )
                return RunOutcome.SKIPPED

            orphans = await self._recorder.fail_orphans(job.name, codes.INTERRUPTED)
            if orphans:
                log.warning(
                    "orphan_runs_failed", extra={"fields": {"job": job.name, "count": orphans}}
                )

            rule_set_version = (
                execute.rule_set_version if isinstance(execute, VersionedJob) else None
            )
            run = await self._recorder.start(job.name, self._worker_version, rule_set_version)
            started = self._clock.monotonic()
            log.info(
                "job_run_started",
                extra={
                    "fields": {
                        "job": job.name,
                        "runId": str(run.id),
                        "workerVersion": self._worker_version,
                        "ruleSetVersion": rule_set_version,
                    }
                },
            )
            try:
                counts = await execute()
            except asyncio.CancelledError:
                await self._record_stop(job, run, started)
                raise
            except WorkerException as exc:
                log.exception(
                    "job_failed", extra={"fields": {"job": job.name, "runId": str(run.id)}}
                )
                await self._finish_failed(job, run, started, exc.safe_message)
                return RunOutcome.FAILED
            except Exception:
                log.exception(
                    "job_failed", extra={"fields": {"job": job.name, "runId": str(run.id)}}
                )
                await self._finish_failed(job, run, started, codes.unexpected(job.display_name))
                return RunOutcome.FAILED

            await self._recorder.succeed(run, counts)
            self._log_finished(
                job, run, started, outcome=RunOutcome.SUCCEEDED, counts=counts, reason=None
            )
            return RunOutcome.SUCCEEDED

    async def _finish_failed(self, job: Job, run: JobRun, started: float, reason: str) -> None:
        reason = codes.truncate(reason)
        await self._recorder.fail(run, reason)
        self._log_finished(
            job, run, started, outcome=RunOutcome.FAILED, counts=RunCounts(), reason=reason
        )

    async def _record_stop(self, job: Job, run: JobRun, started: float) -> None:
        """Record the stop even though this task is being cancelled: shielded, time-boxed."""
        write = asyncio.ensure_future(self._recorder.fail(run, codes.STOPPED))
        try:
            await asyncio.wait_for(asyncio.shield(write), STOP_RECORD_BUDGET_SECONDS)
        except TimeoutError, asyncio.CancelledError:
            log.warning(
                "job_run_stop_not_recorded",
                extra={"fields": {"job": job.name, "runId": str(run.id)}},
            )
            return
        self._log_finished(
            job, run, started, outcome=RunOutcome.FAILED, counts=RunCounts(), reason=codes.STOPPED
        )

    def _log_finished(
        self,
        job: Job,
        run: JobRun,
        started: float,
        *,
        outcome: RunOutcome,
        counts: RunCounts,
        reason: str | None,
    ) -> None:
        fields: dict[str, str | int | None] = {
            "job": job.name,
            "runId": str(run.id),
            "outcome": outcome.value,
            "fetched": counts.fetched,
            "rejected": counts.rejected,
            "written": counts.written,
            "durationMs": round((self._clock.monotonic() - started) * 1000),
            "ruleSetVersion": run.rule_set_version,
            "providerCalls": counts.provider_calls,
            "outcomeDetail": None if counts.outcome_detail is None else counts.outcome_detail.value,
        }
        if reason is not None:
            fields["failureReason"] = reason
        level = logging.INFO if outcome is RunOutcome.SUCCEEDED else logging.WARNING
        log.log(level, "job_run_finished", extra={"fields": fields})
