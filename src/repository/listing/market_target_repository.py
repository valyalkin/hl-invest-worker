"""The listings and companies `prices-daily` reads and marks (worker-cli.md steps 4-6)."""

from collections.abc import Collection
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.class_share import CLASS_TAGGING_YEAR
from model.domain.market_target import MarketCompany, PriceListing
from model.rules.universe_rules import Scorecard
from repository.class_share.class_share_entity import ClassShareCountEntity
from repository.company.company_entity import CompanyEntity
from repository.database.errors import translate_connection_errors
from repository.fact.fact_entity import FinancialFactEntity
from repository.listing.listing_entity import ListingEntity
from repository.measures.measures_entity import CompanyLatestEntity

ACTIVE = "ACTIVE"
SHARES_OUTSTANDING = "shares_outstanding"


class MarketTargetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def price_listings(self) -> list[PriceListing]:
        """Live listings of active companies that have a provider symbol, biggest company first
        (latest market cap, else public float), so a budget-limited backfill loads them first."""
        listing, company, latest = ListingEntity, CompanyEntity, CompanyLatestEntity
        size = func.coalesce(latest.market_cap, company.public_float)
        query = (
            select(
                listing.id,
                listing.company_id,
                listing.provider_symbol,
                listing.history_loaded_at,
                size.label("size"),
            )
            .join(company, company.id == listing.company_id)
            .outerjoin(latest, latest.company_id == company.id)
            .where(
                company.status == ACTIVE,
                listing.delisted_on.is_(None),
                listing.provider_symbol.is_not(None),
            )
            .order_by(size.desc().nulls_last(), listing.ticker)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return [
            PriceListing(
                listing_id=row.id,
                company_id=row.company_id,
                provider_symbol=row.provider_symbol,
                history_loaded_at=row.history_loaded_at,
                size=row.size,
            )
            for row in rows
        ]

    async def market_companies(self, company_ids: Collection[UUID]) -> list[MarketCompany]:
        if not company_ids:
            return []
        listing, company = ListingEntity, CompanyEntity
        live = (
            select(listing.company_id, func.count().label("classes"))
            .where(listing.delisted_on.is_(None), listing.company_id.in_(company_ids))
            .group_by(listing.company_id)
            .subquery()
        )
        fact = FinancialFactEntity
        # A total only from before class tagging began (Visa's 2009 cover) does not count: the
        # same rule fundamentals-refresh uses to decide who needs class counts.
        has_total = (
            exists()
            .where(
                fact.company_id == company.id,
                fact.fact_key == SHARES_OUTSTANDING,
                fact.filed_on >= date(CLASS_TAGGING_YEAR, 1, 1),
            )
            .correlate(company)
        )
        shares = ClassShareCountEntity
        has_class_counts = exists().where(shares.company_id == company.id).correlate(company)
        query = (
            select(
                company.id,
                company.cik,
                company.scorecard_model,
                company.class_facts_loaded_at,
                listing.id.label("primary_listing_id"),
                live.c.classes,
                has_total.label("has_total"),
                has_class_counts.label("has_class_counts"),
            )
            .join(listing, (listing.company_id == company.id) & listing.is_primary)
            .join(live, live.c.company_id == company.id)
            .where(company.id.in_(company_ids), company.status == ACTIVE)
            .where(listing.delisted_on.is_(None))
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return [
            MarketCompany(
                company_id=row.id,
                cik=row.cik,
                scorecard=Scorecard(row.scorecard_model),
                primary_listing_id=row.primary_listing_id,
                # Loaded class counts are always used: they price each class at its own close.
                needs_class_counts=row.classes > 1 or not row.has_total or row.has_class_counts,
                class_facts_loaded_at=row.class_facts_loaded_at,
            )
            for row in rows
        ]

    async def live_listings(self, company_id: UUID) -> list[tuple[UUID, str]]:
        """The company's live listings as (id, ticker), for per-class market cap."""
        listing = ListingEntity
        query = (
            select(listing.id, listing.ticker)
            .where(listing.company_id == company_id, listing.delisted_on.is_(None))
            .order_by(listing.sec_order)
        )
        async with translate_connection_errors():
            return [(row.id, row.ticker) for row in (await self._session.execute(query)).all()]

    async def companies_without_latest(self) -> set[UUID]:
        """Active companies with no `company_market_latest` row yet: a company whose class
        counts just arrived (analysis I1), or one a stopped run did not finish."""
        company, latest = CompanyEntity, CompanyLatestEntity
        query = (
            select(company.id)
            .outerjoin(latest, latest.company_id == company.id)
            .where(company.status == ACTIVE, latest.company_id.is_(None))
        )
        async with translate_connection_errors():
            return set((await self._session.scalars(query)).all())

    async def mark_history_loaded(self, listing_id: UUID, at: datetime) -> None:
        async with translate_connection_errors():
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id == listing_id)
                .values(history_loaded_at=at)
            )

    async def mark_history_loading(self, listing_ids: Collection[UUID]) -> None:
        """After an outage longer than bulk catch-up: these listings reload per listing (R-204)."""
        if not listing_ids:
            return
        async with translate_connection_errors():
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id.in_(listing_ids))
                .values(history_loaded_at=None)
            )
