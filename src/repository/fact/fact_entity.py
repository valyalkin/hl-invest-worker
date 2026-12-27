"""The `filings`, `financial_facts`, `fact_gaps` (backend V4) and `fact_exclusions` (V10) columns;
never creates them."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, Date, DateTime, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class FilingEntity(Base):
    __tablename__ = "filings"

    accession_number: Mapped[str] = mapped_column(String(20), primary_key=True)
    company_id: Mapped[UUID]
    form: Mapped[str] = mapped_column(String(10))
    filed_on: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))


class FinancialFactEntity(Base):
    __tablename__ = "financial_facts"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    company_id: Mapped[UUID]
    fact_key: Mapped[str] = mapped_column(String(48))
    period_kind: Mapped[str] = mapped_column(String(12))
    fiscal_year: Mapped[int] = mapped_column(SmallInteger)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(28, 6))
    unit: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str | None] = mapped_column(String(3))
    concept: Mapped[str] = mapped_column(String(160))
    is_fallback: Mapped[bool] = mapped_column(Boolean)
    derived_from: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    accession_number: Mapped[str] = mapped_column(String(20))
    filed_on: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules_version: Mapped[str] = mapped_column(String(32))
    change_kind: Mapped[str] = mapped_column(String(16))
    share_class_basis: Mapped[str | None] = mapped_column(String(96))


class FactExclusionEntity(Base):
    """A stored version found wrong in scale: never any period's value (003 T117). Insert only."""

    __tablename__ = "fact_exclusions"

    fact_id: Mapped[UUID] = mapped_column(primary_key=True)
    reason: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str] = mapped_column(String(200))
    rules_version: Mapped[str] = mapped_column(String(32))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FactGapEntity(Base):
    __tablename__ = "fact_gaps"

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    fact_key: Mapped[str] = mapped_column(String(48), primary_key=True)
    fiscal_year: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    reason: Mapped[str] = mapped_column(String(16))
    check_name: Mapped[str | None] = mapped_column(String(32))
    raw_value: Mapped[Decimal | None] = mapped_column(Numeric(28, 6))
    raw_unit: Mapped[str | None] = mapped_column(String(16))
    accession_number: Mapped[str | None] = mapped_column(String(20))
    rules_version: Mapped[str] = mapped_column(String(32))
