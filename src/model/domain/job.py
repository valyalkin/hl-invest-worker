"""A registered job: a row of the backend-owned `jobs` table, read-only to the worker."""

from datetime import timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class Job(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    name: str
    display_name: str
    stale_after: timedelta
    max_duration: timedelta
