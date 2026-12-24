"""One execution of a job, and the outcome the runner reports."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class JobRunStatus(StrEnum):
    """What the worker stores. `TIMED_OUT` exists only in the backend's read model."""

    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class RunOutcome(StrEnum):
    """What one invocation of the runner amounted to; the CLI maps it to an exit code."""

    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class OutcomeDetail(StrEnum):
    """Why a `SUCCEEDED` run stopped early or warned (003 R-219, analysis G5)."""

    # The daily call budget ran out; the next run continues where this one stopped.
    BUDGET_REACHED = "BUDGET_REACHED"
    # No provider key is configured, so the job skipped its provider work (FR-026).
    NO_PROVIDER_KEY = "NO_PROVIDER_KEY"
    # A normal daily run spent more than half the call budget: a warning (SC-012).
    OVER_HALF_BUDGET = "OVER_HALF_BUDGET"


class RunCounts(BaseModel):
    """What a job reports when it returns: record counts and, for paid providers (003), the calls
    it was charged and why it ended early. Stored on the run."""

    model_config = ConfigDict(frozen=True)

    fetched: int = Field(default=0, ge=0)
    rejected: int = Field(default=0, ge=0)
    written: int = Field(default=0, ge=0)
    # Calls charged by a paid data provider (EODHD); None for jobs that make none.
    provider_calls: int | None = Field(default=None, ge=0)
    outcome_detail: OutcomeDetail | None = None


class JobRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    job_name: str
    status: JobRunStatus
    started_at: datetime
    finished_at: datetime | None = None
    counts: RunCounts = RunCounts()
    failure_reason: str | None = None
    worker_version: str
    # Rule file version(s) the run used, e.g. `universe-rules@1.0.1` (002); None for the heartbeat.
    rule_set_version: str | None = None
