"""The `listings`, `listing_ticker_history` and `listing_primary_changes` columns (backend V3,
V7). Never creates the tables."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Numeric, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class ListingEntity(Base):
    __tablename__ = "listings"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    company_id: Mapped[UUID]
    exchange_mic: Mapped[str] = mapped_column(String(4))
    ticker: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(3))
    is_primary: Mapped[bool] = mapped_column(Boolean)
    sec_order: Mapped[int] = mapped_column(SmallInteger)
    listed_from: Mapped[date] = mapped_column(Date)
    delisted_on: Mapped[date | None] = mapped_column(Date)
    # 003 (backend V7): the price provider's symbol, and when its history finished loading.
    provider_symbol: Mapped[str | None] = mapped_column(String(24))
    history_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    primary_reason: Mapped[str] = mapped_column(String(24))
    security_type: Mapped[str] = mapped_column(String(24))


class ListingPrimaryChangeEntity(Base):
    __tablename__ = "listing_primary_changes"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    company_id: Mapped[UUID]
    changed_on: Mapped[date] = mapped_column(Date)
    previous_listing_id: Mapped[UUID]
    new_listing_id: Mapped[UUID]
    previous_adtv_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    new_adtv_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    rules_version: Mapped[str] = mapped_column(String(32))


class TickerHistoryEntity(Base):
    __tablename__ = "listing_ticker_history"

    listing_id: Mapped[UUID] = mapped_column(primary_key=True)
    ticker: Mapped[str] = mapped_column(String(16))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date] = mapped_column(Date, primary_key=True)
