"""The run lifecycle (contracts/worker-cli.md steps 4-8) with fake collaborators."""

import asyncio
import json
import logging

import pytest

from error import codes
from error.exceptions import SystemException
from model.domain.job_run import JobRunStatus, OutcomeDetail, RunCounts, RunOutcome
from runner.logging_setup import JsonFormatter
from service.heartbeat.heartbeat_job import HeartbeatJob
from service.job_run.job_run_service import JobRunService
from tests.support.fakes import HEARTBEAT, FakeLock, FakeRecorder, StepClock


def service(recorder: FakeRecorder, lock: FakeLock | None = None) -> JobRunService:
    return JobRunService(recorder, lock or FakeLock(), StepClock(), worker_version="test-1")


async def started_event(recorder: FakeRecorder) -> None:
    """Wait until the run row has been written, without polling."""
    for _ in range(100):
        if "start" in recorder.events:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never started")


def events(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    formatter = JsonFormatter()
    return [json.loads(formatter.format(record)) for record in caplog.records]


async def test_a_held_lock_skips_and_writes_nothing(caplog: pytest.LogCaptureFixture) -> None:
    recorder = FakeRecorder()
    caplog.set_level(logging.INFO)

    outcome = await service(recorder, FakeLock(available=False)).run(HEARTBEAT, HeartbeatJob())

    assert outcome is RunOutcome.SKIPPED
    assert recorder.events == []
    assert events(caplog)[-1] == events(caplog)[-1] | {
        "event": "job_run_skipped",
        "job": "heartbeat",
        "reason": "already running",
    }


async def test_orphans_are_failed_before_the_new_run_starts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = FakeRecorder(orphans=2)
    caplog.set_level(logging.INFO)

    await service(recorder).run(HEARTBEAT, HeartbeatJob())

    assert recorder.events[:2] == [f"fail_orphans:heartbeat:{codes.INTERRUPTED}", "start"]
    orphan_event = next(e for e in events(caplog) if e["event"] == "orphan_runs_failed")
    assert orphan_event["count"] == 2


async def test_a_success_records_counts_and_logs_the_summary(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = FakeRecorder()
    lock = FakeLock()
    caplog.set_level(logging.INFO)

    outcome = await service(recorder, lock).run(HEARTBEAT, HeartbeatJob())

    assert outcome is RunOutcome.SUCCEEDED
    assert recorder.last.status is JobRunStatus.SUCCEEDED
    assert recorder.last.counts == RunCounts(fetched=0, rejected=0, written=0)
    assert recorder.last.finished_at is not None
    assert lock.released
    started, finished = (e for e in events(caplog) if str(e["event"]).startswith("job_run_"))
    assert started["event"] == "job_run_started"
    assert started["workerVersion"] == "test-1"
    assert finished | {"durationMs": 0} == finished | {
        "event": "job_run_finished",
        "runId": str(recorder.last.id),
        "outcome": "SUCCEEDED",
        "fetched": 0,
        "rejected": 0,
        "written": 0,
        "durationMs": 0,
    }
    assert finished["durationMs"] == 250
    assert "failureReason" not in finished
    assert started["ruleSetVersion"] is None
    assert finished["ruleSetVersion"] is None
    assert recorder.last.rule_set_version is None


class VersionedJob:
    """A job driven by rule files, as universe-refresh and fundamentals-refresh are (002)."""

    rule_set_version = "universe-rules@1.0.1"

    async def __call__(self) -> RunCounts:
        return RunCounts(fetched=3, rejected=1, written=2)


async def test_a_versioned_job_records_and_logs_its_rule_set_version(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = FakeRecorder()
    caplog.set_level(logging.INFO)

    outcome = await service(recorder).run(HEARTBEAT, VersionedJob())

    assert outcome is RunOutcome.SUCCEEDED
    assert recorder.last.rule_set_version == "universe-rules@1.0.1"
    assert recorder.last.counts == RunCounts(fetched=3, rejected=1, written=2)
    started, finished = (e for e in events(caplog) if str(e["event"]).startswith("job_run_"))
    assert started["ruleSetVersion"] == "universe-rules@1.0.1"
    assert finished["ruleSetVersion"] == "universe-rules@1.0.1"


class BudgetLimitedJob:
    """A price job that ran out of its daily call budget (003 R-219)."""

    async def __call__(self) -> RunCounts:
        return RunCounts(
            fetched=900,
            written=880,
            provider_calls=9000,
            outcome_detail=OutcomeDetail.BUDGET_REACHED,
        )


async def test_a_budget_reached_run_succeeds_and_records_its_detail_and_calls(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = FakeRecorder()
    caplog.set_level(logging.INFO)

    outcome = await service(recorder).run(HEARTBEAT, BudgetLimitedJob())

    assert outcome is RunOutcome.SUCCEEDED
    assert recorder.last.status is JobRunStatus.SUCCEEDED
    assert recorder.last.counts.outcome_detail is OutcomeDetail.BUDGET_REACHED
    assert recorder.last.counts.provider_calls == 9000
    finished = next(e for e in events(caplog) if e["event"] == "job_run_finished")
    assert finished["outcomeDetail"] == "BUDGET_REACHED"
    assert finished["providerCalls"] == 9000


async def test_a_run_without_provider_calls_logs_nulls(caplog: pytest.LogCaptureFixture) -> None:
    recorder = FakeRecorder()
    caplog.set_level(logging.INFO)

    await service(recorder).run(HEARTBEAT, HeartbeatJob())

    finished = next(e for e in events(caplog) if e["event"] == "job_run_finished")
    assert finished["outcomeDetail"] is None
    assert finished["providerCalls"] is None


async def test_a_system_exception_fails_with_its_safe_message_and_no_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder = FakeRecorder()
    caplog.set_level(logging.INFO)

    async def broken() -> RunCounts:
        raise SystemException(
            "SELECT 1 failed on db.internal:5432",
            safe_message="Heartbeat failed: database query failed",
        )

    outcome = await service(recorder).run(HEARTBEAT, broken)

    assert outcome is RunOutcome.FAILED
    assert recorder.last.failure_reason == "Heartbeat failed: database query failed"
    finished = events(caplog)[-1]
    assert finished["failureReason"] == "Heartbeat failed: database query failed"
    assert "db.internal" not in caplog.text or "db.internal" not in json.dumps(events(caplog))


async def test_an_unexpected_exception_fails_with_a_generic_reason() -> None:
    recorder = FakeRecorder()

    async def broken() -> RunCounts:
        raise KeyError("internal detail")

    outcome = await service(recorder).run(HEARTBEAT, broken)

    assert outcome is RunOutcome.FAILED
    assert recorder.last.failure_reason == "Heartbeat failed: unexpected error"


async def test_a_long_reason_is_truncated_to_500() -> None:
    recorder = FakeRecorder()

    async def broken() -> RunCounts:
        raise SystemException("x" * 900)

    await service(recorder).run(HEARTBEAT, broken)

    assert recorder.last.failure_reason is not None
    assert len(recorder.last.failure_reason) == 500


async def test_cancellation_records_the_stop_and_re_raises() -> None:
    recorder = FakeRecorder()
    lock = FakeLock()
    task = asyncio.ensure_future(
        service(recorder, lock).run(HEARTBEAT, HeartbeatJob(delay_seconds=60))
    )
    await started_event(recorder)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert recorder.last.status is JobRunStatus.FAILED
    assert recorder.last.failure_reason == codes.STOPPED
    assert lock.released


async def test_a_stop_that_cannot_be_recorded_in_time_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("service.job_run.job_run_service.STOP_RECORD_BUDGET_SECONDS", 0.01)
    recorder = FakeRecorder()

    async def slow_fail(run: object, reason: str) -> object:
        await asyncio.sleep(1)
        raise AssertionError("not reached")

    monkeypatch.setattr(recorder, "fail", slow_fail)
    task = asyncio.ensure_future(service(recorder).run(HEARTBEAT, HeartbeatJob(delay_seconds=60)))
    await started_event(recorder)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert any(e["event"] == "job_run_stop_not_recorded" for e in events(caplog))


async def test_the_heartbeat_waits_its_delay_and_counts_nothing() -> None:
    assert await HeartbeatJob(delay_seconds=0)() == RunCounts()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(HeartbeatJob(delay_seconds=5)(), 0.01)
