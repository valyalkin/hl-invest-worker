"""Reads what price coverage is computed from, and replaces `price_coverage` rows (003 T107).

Covers every live listing of an active company, with or without a provider symbol, so
NOT_IN_PRICE_PROVIDER and still-loading listings are listed too. Rows of listings that are no
longer covered are deleted. The service commits.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from model.domain.price_coverage import BarStats, CoverageInputs, ListingCoverage
from repository.company.company_entity import CompanyEntity
from repository.corporate_action.corporate_action_entity import CorporateActionEntity
from repository.database.base import Base
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors
from repository.fact.fact_entity import FinancialFactEntity
from repository.listing.listing_entity import ListingEntity
from repository.price_bar.price_bar_entity import PriceBarEntity, PriceBarRevisionEntity
from repository.trading_day.trading_day_repository import MARKET, TradingDayEntity

ACTIVE = "ACTIVE"
SPLIT = "SPLIT"
CORRECTION_WINDOW = timedelta(days=30)


class PriceCoverageEntity(Base):
    __tablename__ = "price_coverage"

    listing_id: Mapped[UUID] = mapped_column(primary_key=True)
    first_bar_date: Mapped[date | None] = mapped_column(Date)
    last_bar_date: Mapped[date | None] = mapped_column(Date)
    last_valid_bar_date: Mapped[date | None] = mapped_column(Date)
    years: Mapped[Decimal] = mapped_column(Numeric(4, 1))
    gap_days: Mapped[int] = mapped_column(Integer)
    failed_bars: Mapped[int] = mapped_column(Integer)
    corrections_30d: Mapped[int] = mapped_column(Integer)
    history_status: Mapped[str] = mapped_column(String(24))
    split_mismatch: Mapped[bool] = mapped_column(Boolean)
    symbol_pending: Mapped[bool] = mapped_column(Boolean)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PriceCoverageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def inputs(self, now: datetime) -> list[CoverageInputs]:
        listing, bar, day = ListingEntity, PriceBarEntity, TradingDayEntity
        revision = PriceBarRevisionEntity
        valid = bar.check_failed.is_(None)
        listings_query = (
            select(
                listing.id,
                listing.company_id,
                listing.ticker,
                listing.provider_symbol,
                listing.history_loaded_at,
            )
            .join(CompanyEntity, CompanyEntity.id == listing.company_id)
            .where(CompanyEntity.status == ACTIVE, listing.delisted_on.is_(None))
        )
        stats_query = (
            select(
                bar.listing_id,
                func.min(bar.trade_date).label("first_bar_date"),
                func.max(bar.trade_date).label("last_bar_date"),
                func.max(bar.trade_date).filter(valid).label("last_valid_bar_date"),
                func.count(day.trade_date).label("bars_on_trading_days"),
                func.count().filter(~valid).label("failed_bars"),
            )
            .outerjoin(day, and_(day.market == MARKET, day.trade_date == bar.trade_date))
            .group_by(bar.listing_id)
        )
        corrections_query = (
            select(revision.listing_id, func.count().label("corrections"))
            .where(revision.replaced_at >= now - CORRECTION_WINDOW)
            .group_by(revision.listing_id)
        )
        async with translate_connection_errors():
            listings = (await self._session.execute(listings_query)).all()
            stats = {row.listing_id: row for row in await self._session.execute(stats_query)}
            corrections = {
                row.listing_id: int(row.corrections)
                for row in await self._session.execute(corrections_query)
            }
            splits = await self._splits()
            split_facts = await self._split_facts()
        live: dict[UUID, int] = defaultdict(int)
        for row in listings:
            live[row.company_id] += 1
        result = []
        for row in listings:
            found = stats.get(row.id)
            result.append(
                CoverageInputs(
                    listing_id=row.id,
                    ticker=row.ticker,
                    provider_symbol=row.provider_symbol,
                    history_loaded_at=row.history_loaded_at,
                    stats=BarStats()
                    if found is None
                    else BarStats(
                        first_bar_date=found.first_bar_date,
                        last_bar_date=found.last_bar_date,
                        last_valid_bar_date=found.last_valid_bar_date,
                        bars_on_trading_days=found.bars_on_trading_days,
                        failed_bars=found.failed_bars,
                    ),
                    corrections_30d=corrections.get(row.id, 0),
                    splits=tuple(splits.get(row.id, ())),
                    split_fact_dates=tuple(split_facts.get(row.company_id, ())),
                    single_listing=live[row.company_id] == 1,
                )
            )
        return result

    async def replace(self, rows: Iterable[ListingCoverage], computed_at: datetime) -> int:
        values = [row.model_dump(mode="python") | {"computed_at": computed_at} for row in rows]
        kept = [value["listing_id"] for value in values]
        async with translate_connection_errors():
            for batch in batches(values, len(values[0])):
                statement = insert(PriceCoverageEntity).values(batch)
                statement = statement.on_conflict_do_update(
                    index_elements=[PriceCoverageEntity.listing_id],
                    set_={key: statement.excluded[key] for key in batch[0] if key != "listing_id"},
                )
                await self._session.execute(statement)
            await self._session.execute(
                delete(PriceCoverageEntity).where(PriceCoverageEntity.listing_id.not_in(kept))
            )
        return len(values)

    async def _splits(self) -> dict[UUID, list[tuple[date, Fraction]]]:
        action = CorporateActionEntity
        rows = await self._session.execute(
            select(
                action.listing_id,
                action.effective_date,
                action.ratio_numerator,
                action.ratio_denominator,
            ).where(action.kind == SPLIT)
        )
        found: dict[UUID, list[tuple[date, Fraction]]] = defaultdict(list)
        for row in rows:
            ratio = Fraction(int(row.ratio_numerator or 1), int(row.ratio_denominator or 1))
            found[row.listing_id].append((row.effective_date, ratio))
        return found

    async def _split_facts(self) -> dict[UUID, list[date]]:
        fact = FinancialFactEntity
        rows = await self._session.execute(
            select(fact.company_id, fact.filed_on).where(fact.change_kind == SPLIT).distinct()
        )
        found: dict[UUID, list[date]] = defaultdict(list)
        for row in rows:
            found[row.company_id].append(row.filed_on)
        return found
