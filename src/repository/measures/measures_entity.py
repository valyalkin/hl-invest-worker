"""The `listing_market_measures`, `company_market_measures` and `company_market_latest` columns
(backend V6). Never creates the tables."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Numeric, SmallInteger, String
from sqlalchemy.dialects.postgresql import ARRAY, TEXT
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base


class ListingMeasureEntity(Base):
    __tablename__ = "listing_market_measures"

    listing_id: Mapped[UUID] = mapped_column(primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    high_52w: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    high_52w_date: Mapped[date] = mapped_column(Date)
    drawdown: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    high_window_kind: Mapped[str] = mapped_column(String(16))
    adtv_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules_version: Mapped[str] = mapped_column(String(32))


class CompanyMeasureEntity(Base):
    __tablename__ = "company_market_measures"

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    market_cap: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    market_cap_currency: Mapped[str] = mapped_column(String(3))
    market_cap_partial: Mapped[bool] = mapped_column(Boolean)
    missing_classes: Mapped[list[str]] = mapped_column(ARRAY(TEXT))
    assumed_classes: Mapped[list[str]] = mapped_column(ARRAY(TEXT))
    shares_as_of: Mapped[date | None] = mapped_column(Date)
    shares_accessions: Mapped[list[str]] = mapped_column(ARRAY(TEXT))
    enterprise_value: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    ev_status: Mapped[str] = mapped_column(String(16))
    ev_reason: Mapped[str | None] = mapped_column(String(32))
    total_debt: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    cash: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    debt_fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    cash_fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    debt_reviewed_none: Mapped[bool] = mapped_column(Boolean)
    primary_listing_id: Mapped[UUID]
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules_version: Mapped[str] = mapped_column(String(32))


class CompanyLatestEntity(Base):
    __tablename__ = "company_market_latest"

    company_id: Mapped[UUID] = mapped_column(primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date)
    primary_listing_id: Mapped[UUID]
    close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    currency: Mapped[str] = mapped_column(String(3))
    drawdown: Mapped[Decimal] = mapped_column(Numeric(9, 6))
    high_52w: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    high_52w_date: Mapped[date] = mapped_column(Date)
    high_window_kind: Mapped[str] = mapped_column(String(16))
    market_cap: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    market_cap_partial: Mapped[bool] = mapped_column(Boolean)
    market_cap_assumed: Mapped[bool] = mapped_column(Boolean)
    enterprise_value: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    ev_status: Mapped[str] = mapped_column(String(16))
    ev_reason: Mapped[str | None] = mapped_column(String(32))
    debt_reviewed_none: Mapped[bool] = mapped_column(Boolean)
    adtv_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
