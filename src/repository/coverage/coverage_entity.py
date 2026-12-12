"""The `company_coverage` columns (backend V4); never creates them."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Date, DateTime, Integer, SmallInteger, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class CompanyCoverageEntity(Base):
    __tablename__ = "company_coverage"

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    core_years: Mapped[dict[str, int]] = mapped_column(JSONB)
    min_core_years: Mapped[int] = mapped_column(SmallInteger)
    gaps_not_reported: Mapped[int] = mapped_column(Integer)
    gaps_no_mapped_line: Mapped[int] = mapped_column(Integer)
    gaps_failed_check: Mapped[int] = mapped_column(Integer)
    first_fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    last_fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    last_fiscal_year_end: Mapped[date | None] = mapped_column(Date)
    last_annual_filed_on: Mapped[date | None] = mapped_column(Date)
    fundamentals_stale_after: Mapped[date | None] = mapped_column(Date)
    rules_version: Mapped[str] = mapped_column(String(32))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
