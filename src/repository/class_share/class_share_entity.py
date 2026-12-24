"""The `class_share_counts` columns (backend V7). Never creates the table."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Date, DateTime, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class ClassShareCountEntity(Base):
    __tablename__ = "class_share_counts"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    company_id: Mapped[UUID]
    accession_number: Mapped[str] = mapped_column(String(20))
    filed_on: Mapped[date] = mapped_column(Date)
    class_member: Mapped[str] = mapped_column(String(96))
    trading_symbol: Mapped[str | None] = mapped_column(String(16))
    shares: Mapped[Decimal] = mapped_column(Numeric(20, 0))
    as_of: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
