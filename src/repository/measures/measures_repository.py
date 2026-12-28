"""Daily measures (research R-209, R-210). `listing_market_measures` and
`company_market_measures` are insert only and never recomputed by a job (R-206);
`company_market_latest` is upserted, one row per company. The one exception is
`recalculate-company-measures`, run by hand after a rules fix: it deletes a company's rows so
the measures are written again (`delete_company`). The service commits."""

from collections.abc import Collection, Sequence
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.market_measure import CompanyMeasure, HighWindowKind, ListingMeasure
from model.domain.recalculation import LatestCap
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors
from repository.listing.listing_entity import ListingEntity
from repository.measures.measures_entity import (
    CompanyLatestEntity,
    CompanyMeasureEntity,
    ListingMeasureEntity,
)
from repository.trading_day.trading_day_repository import TradingDayEntity


class MeasuresRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------------------ universe

    async def latest_market_caps(self, today: date) -> dict[UUID, tuple[Decimal, date, int]]:
        """Each company's latest market cap, its date, and how many trading days after that date
        there have been up to `today` (universe-rules 2.0.0's freshness check, R-214)."""
        latest, day = CompanyLatestEntity, TradingDayEntity
        age = (
            select(func.count())
            .where(day.trade_date > latest.trade_date, day.trade_date <= today)
            .correlate(latest)
            .scalar_subquery()
        )
        query = select(latest.company_id, latest.market_cap, latest.trade_date, age).where(
            latest.market_cap.is_not(None)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return {row[0]: (row[1], row[2], row[3]) for row in rows}

    # ----------------------------------------------------------------------------- listings

    async def last_listing_measure(self, listing_ids: Collection[UUID]) -> dict[UUID, date]:
        if not listing_ids:
            return {}
        m = ListingMeasureEntity
        query = (
            select(m.listing_id, func.max(m.trade_date))
            .where(m.listing_id.in_(listing_ids))
            .group_by(m.listing_id)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return {row[0]: row[1] for row in rows}

    async def listing_measures(
        self, listing_id: UUID, after: date | None = None
    ) -> list[ListingMeasure]:
        """A listing's stored measures dated after `after` (all when None), oldest first."""
        m = ListingMeasureEntity
        query = select(m).where(m.listing_id == listing_id)
        if after is not None:
            query = query.where(m.trade_date > after)
        query = query.order_by(m.trade_date)
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return [_listing(row) for row in rows]

    async def insert_listing_measures(
        self, rows: Sequence[ListingMeasure], computed_at: datetime
    ) -> int:
        values = [row.model_dump(mode="python") | {"computed_at": computed_at} for row in rows]
        return await self._insert(ListingMeasureEntity, values, ["listing_id", "trade_date"])

    # ---------------------------------------------------------------------------- companies

    async def last_company_measure(self, company_id: UUID) -> date | None:
        m = CompanyMeasureEntity
        query = select(func.max(m.trade_date)).where(m.company_id == company_id)
        async with translate_connection_errors():
            return (await self._session.scalars(query)).first()

    async def insert_company_measures(
        self, rows: Sequence[CompanyMeasure], computed_at: datetime
    ) -> int:
        values = [
            row.model_dump(mode="python")
            | {
                "missing_classes": list(row.missing_classes),
                "assumed_classes": list(row.assumed_classes),
                "shares_accessions": list(row.shares_accessions),
                "computed_at": computed_at,
            }
            for row in rows
        ]
        return await self._insert(CompanyMeasureEntity, values, ["company_id", "trade_date"])

    async def upsert_latest(
        self, company: CompanyMeasure, listing: ListingMeasure, updated_at: datetime
    ) -> None:
        values = {
            "company_id": company.company_id,
            "trade_date": company.trade_date,
            "primary_listing_id": company.primary_listing_id,
            "close": listing.close,
            "currency": company.market_cap_currency,
            "drawdown": listing.drawdown,
            "high_52w": listing.high_52w,
            "high_52w_date": listing.high_52w_date,
            "high_window_kind": listing.high_window_kind,
            "market_cap": company.market_cap,
            "market_cap_partial": company.market_cap_partial,
            "market_cap_assumed": bool(company.assumed_classes),
            "enterprise_value": company.enterprise_value,
            "ev_status": company.ev_status,
            "ev_reason": company.ev_reason,
            "debt_reviewed_none": company.debt_reviewed_none,
            "adtv_usd": listing.adtv_usd,
            "updated_at": updated_at,
        }
        statement = insert(CompanyLatestEntity).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["company_id"],
            set_={key: statement.excluded[key] for key in values if key != "company_id"},
        )
        async with translate_connection_errors():
            await self._session.execute(statement)

    async def latest_caps(self, company_ids: Collection[UUID]) -> dict[UUID, LatestCap]:
        """The latest market cap of each company that has one, with its primary ticker."""
        if not company_ids:
            return {}
        latest, listing = CompanyLatestEntity, ListingEntity
        query = (
            select(
                latest.company_id,
                listing.ticker,
                latest.trade_date,
                latest.market_cap,
                latest.market_cap_partial,
                latest.market_cap_assumed,
            )
            .join(listing, listing.id == latest.primary_listing_id)
            .where(latest.company_id.in_(company_ids))
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return {
            row[0]: LatestCap(
                ticker=row[1],
                trade_date=row[2],
                market_cap=row[3],
                partial=row[4],
                assumed=row[5],
            )
            for row in rows
        }

    async def delete_company(self, company_id: UUID) -> int:
        """Deletes a company's daily measures and its latest row; returns the daily rows
        deleted. Listing measures are kept: they depend on prices only."""
        async with translate_connection_errors():
            result = await self._session.execute(
                delete(CompanyMeasureEntity)
                .where(CompanyMeasureEntity.company_id == company_id)
                .returning(CompanyMeasureEntity.trade_date)
            )
            deleted = len(result.all())
            await self._session.execute(
                delete(CompanyLatestEntity).where(CompanyLatestEntity.company_id == company_id)
            )
        return deleted

    async def _insert(
        self,
        entity: type[ListingMeasureEntity] | type[CompanyMeasureEntity],
        values: list[dict[str, object]],
        key: list[str],
    ) -> int:
        inserted = 0
        for batch in batches(values, len(values[0]) if values else 1):
            statement = (
                insert(entity)
                .values(list(batch))
                .on_conflict_do_nothing(index_elements=key)
                .returning(getattr(entity, key[0]))
            )
            async with translate_connection_errors():
                inserted += len((await self._session.execute(statement)).all())
        return inserted


def _listing(row: ListingMeasureEntity) -> ListingMeasure:
    return ListingMeasure(
        listing_id=row.listing_id,
        trade_date=row.trade_date,
        close=row.close,
        high_52w=row.high_52w,
        high_52w_date=row.high_52w_date,
        drawdown=row.drawdown,
        high_window_kind=HighWindowKind(row.high_window_kind),
        adtv_usd=row.adtv_usd,
        rules_version=row.rules_version,
    )
