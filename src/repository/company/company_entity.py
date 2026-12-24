"""The `companies` columns (backend V3). Never creates the table."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class CompanyEntity(Base):
    __tablename__ = "companies"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    cik: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    former_names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    country: Mapped[str] = mapped_column(String(2))
    reporting_standard: Mapped[str] = mapped_column(String(16))
    sic_code: Mapped[int | None] = mapped_column(SmallInteger)
    sic_description: Mapped[str | None] = mapped_column(String(255))
    scorecard_model: Mapped[str] = mapped_column(String(16))
    cyclical: Mapped[bool] = mapped_column(Boolean)
    fiscal_year_end: Mapped[str | None] = mapped_column(String(4))
    public_float: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    public_float_as_of: Mapped[date | None] = mapped_column(Date)
    public_float_source: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    inactive_reason: Mapped[str | None] = mapped_column(String(32))
    inactive_since: Mapped[date | None] = mapped_column(Date)
    size_unknown: Mapped[bool] = mapped_column(Boolean)
    below_retain_count: Mapped[int] = mapped_column(SmallInteger)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    universe_rules_version: Mapped[str] = mapped_column(String(32))
    latest_annual_accession: Mapped[str | None] = mapped_column(String(20))
    facts_loaded_accession: Mapped[str | None] = mapped_column(String(20))
    facts_loaded_rules_version: Mapped[str | None] = mapped_column(String(32))
    facts_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 003 (backend V7): per-class share counts read; company market measures wait for it.
    class_facts_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    share_class_basis: Mapped[str | None] = mapped_column(String(96))
    size_measure: Mapped[str] = mapped_column(String(16))
    size_below_since: Mapped[date | None] = mapped_column(Date)
    liquidity_below_since: Mapped[date | None] = mapped_column(Date)
