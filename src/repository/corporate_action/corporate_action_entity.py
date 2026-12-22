"""The `corporate_actions` columns (backend V6). Never creates the table."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Date, DateTime, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class CorporateActionEntity(Base):
    __tablename__ = "corporate_actions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    listing_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(16))
    effective_date: Mapped[date] = mapped_column(Date)
    ratio_numerator: Mapped[Decimal | None] = mapped_column(Numeric(12, 0))
    ratio_denominator: Mapped[Decimal | None] = mapped_column(Numeric(12, 0))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    currency: Mapped[str | None] = mapped_column(String(3))
    source: Mapped[str] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
