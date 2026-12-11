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


class RunCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    fetched: int = Field(default=0, ge=0)
    rejected: int = Field(default=0, ge=0)
    written: int = Field(default=0, ge=0)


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
