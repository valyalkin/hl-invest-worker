"""The `job_runs` columns the worker writes. Mirrors the backend's V2 and V5; never creates the
table."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class JobRunEntity(Base):
    __tablename__ = "job_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    records_fetched: Mapped[int] = mapped_column(Integer, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, default=0)
    records_written: Mapped[int] = mapped_column(Integer, default=0)
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    worker_version: Mapped[str] = mapped_column(String(64))
    rule_set_version: Mapped[str | None] = mapped_column(String(48))
