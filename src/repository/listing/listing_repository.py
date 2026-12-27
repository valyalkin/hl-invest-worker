"""Listings, their former tickers and primary changes (002 research R-106; 003 R-205, R-213).
The service commits."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.listing import Listing, LiveListing, PrimaryTicker
from model.rules.universe_rules import Mic
from repository.database.errors import translate_connection_errors
from repository.listing.listing_entity import (
    ListingEntity,
    ListingPrimaryChangeEntity,
    TickerHistoryEntity,
)
from repository.measures.measures_entity import ListingMeasureEntity
from repository.price_bar.price_bar_entity import PriceBarEntity

CURRENCY = "USD"
# Tables holding a listing's own data, children first (none cascades).
_LISTING_DATA = (
    ("price_bar_revisions", "listing_id"),
    ("price_bars", "listing_id"),
    ("corporate_actions", "listing_id"),
    ("listing_market_measures", "listing_id"),
    ("price_coverage", "listing_id"),
    ("listing_ticker_history", "listing_id"),
    ("listing_primary_changes", "previous_listing_id"),
    ("listing_primary_changes", "new_listing_id"),
)
SEC_FIRST_LISTED = "SEC_FIRST_LISTED"
COMMON_STOCK = "COMMON_STOCK"


class ListingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def primary_by_company(self) -> dict[UUID, Listing]:
        """Each company's primary listing: the live one, else its most recently delisted one."""
        last_change = (
            select(
                TickerHistoryEntity.listing_id,
                func.max(TickerHistoryEntity.valid_to).label("changed_on"),
            )
            .group_by(TickerHistoryEntity.listing_id)
            .subquery()
        )
        query = (
            select(ListingEntity, last_change.c.changed_on)
            .outerjoin(last_change, last_change.c.listing_id == ListingEntity.id)
            .where(ListingEntity.is_primary)
            .order_by(
                ListingEntity.company_id,
                ListingEntity.delisted_on.is_not(None),
                ListingEntity.delisted_on.desc(),
            )
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        listings: dict[UUID, Listing] = {}
        for entity, changed_on in rows:
            listings.setdefault(entity.company_id, _to_model(entity, changed_on))
        return listings

    async def live_by_company(
        self, company_id: UUID | None = None
    ) -> dict[UUID, list[LiveListing]]:
        """Every live listing by company (or only [company_id]'s), in SEC order, with its last bar
        date and its latest typical daily traded value."""
        mine = select(ListingEntity.id).where(ListingEntity.delisted_on.is_(None))
        if company_id is not None:
            mine = mine.where(ListingEntity.company_id == company_id)
        ids = mine.scalar_subquery()
        last_change = (
            select(
                TickerHistoryEntity.listing_id,
                func.max(TickerHistoryEntity.valid_to).label("changed_on"),
            )
            .where(TickerHistoryEntity.listing_id.in_(ids))
            .group_by(TickerHistoryEntity.listing_id)
            .subquery()
        )
        last_bar = (
            select(PriceBarEntity.listing_id, func.max(PriceBarEntity.trade_date).label("day"))
            .where(PriceBarEntity.listing_id.in_(ids))
            .group_by(PriceBarEntity.listing_id)
            .subquery()
        )
        m = ListingMeasureEntity
        latest_measure = (
            select(m.listing_id, func.max(m.trade_date).label("day"))
            .where(m.listing_id.in_(ids))
            .group_by(m.listing_id)
        ).subquery()
        adtv = (
            select(m.listing_id, m.adtv_usd)
            .join(
                latest_measure,
                (latest_measure.c.listing_id == m.listing_id)
                & (latest_measure.c.day == m.trade_date),
            )
            .subquery()
        )
        query = (
            select(ListingEntity, last_change.c.changed_on, last_bar.c.day, adtv.c.adtv_usd)
            .outerjoin(last_change, last_change.c.listing_id == ListingEntity.id)
            .outerjoin(last_bar, last_bar.c.listing_id == ListingEntity.id)
            .outerjoin(adtv, adtv.c.listing_id == ListingEntity.id)
            .where(ListingEntity.id.in_(ids))
            .order_by(ListingEntity.company_id, ListingEntity.sec_order, ListingEntity.ticker)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        live: dict[UUID, list[LiveListing]] = defaultdict(list)
        for entity, changed_on, last_bar_date, adtv_usd in rows:
            live[entity.company_id].append(
                LiveListing(
                    id=entity.id,
                    company_id=entity.company_id,
                    exchange_mic=cast("Mic", entity.exchange_mic),
                    ticker=entity.ticker,
                    sec_order=entity.sec_order,
                    provider_symbol=entity.provider_symbol,
                    ticker_since=changed_on or entity.listed_from,
                    is_primary=entity.is_primary,
                    last_bar_date=last_bar_date,
                    adtv=adtv_usd,
                )
            )
        return dict(live)

    async def add(
        self,
        company_id: UUID,
        *,
        ticker: str,
        exchange_mic: Mic,
        sec_order: int,
        provider_symbol: str | None,
        today: date,
    ) -> UUID:
        """A new class listing, not primary until `set_primary` says so."""
        listing_id = uuid4()
        async with translate_connection_errors():
            self._session.add(
                ListingEntity(
                    id=listing_id,
                    company_id=company_id,
                    exchange_mic=exchange_mic,
                    ticker=ticker,
                    currency=CURRENCY,
                    is_primary=False,
                    sec_order=sec_order,
                    listed_from=today,
                    delisted_on=None,
                    provider_symbol=provider_symbol,
                    primary_reason=SEC_FIRST_LISTED,
                    security_type=COMMON_STOCK,
                )
            )
            await self._session.flush()
        return listing_id

    async def set_symbol(self, listing_id: UUID, provider_symbol: str | None) -> None:
        async with translate_connection_errors():
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id == listing_id)
                .values(provider_symbol=provider_symbol)
            )

    async def set_primary(self, company_id: UUID, listing_id: UUID, reason: str) -> None:
        """One primary per company: the others are cleared first (the partial unique index)."""
        async with translate_connection_errors():
            await self._session.execute(
                update(ListingEntity)
                .where(
                    ListingEntity.company_id == company_id,
                    ListingEntity.is_primary,
                    ListingEntity.id != listing_id,
                )
                .values(is_primary=False)
            )
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id == listing_id)
                .values(is_primary=True, primary_reason=reason)
            )

    async def insert_primary_change(
        self,
        company_id: UUID,
        *,
        changed_on: date,
        previous_listing_id: UUID,
        new_listing_id: UUID,
        previous_adtv: Decimal | None,
        new_adtv: Decimal | None,
        rules_version: str,
    ) -> None:
        async with translate_connection_errors():
            self._session.add(
                ListingPrimaryChangeEntity(
                    id=uuid4(),
                    company_id=company_id,
                    changed_on=changed_on,
                    previous_listing_id=previous_listing_id,
                    new_listing_id=new_listing_id,
                    previous_adtv_usd=previous_adtv,
                    new_adtv_usd=new_adtv,
                    rules_version=rules_version,
                )
            )
            await self._session.flush()

    async def create(self, company_id: UUID, primary: PrimaryTicker, today: date) -> None:
        async with translate_connection_errors():
            self._session.add(
                ListingEntity(
                    id=uuid4(),
                    company_id=company_id,
                    exchange_mic=primary.exchange_mic,
                    ticker=primary.ticker,
                    currency=CURRENCY,
                    is_primary=True,
                    sec_order=primary.sec_order,
                    listed_from=today,
                    delisted_on=None,
                    primary_reason=SEC_FIRST_LISTED,
                    security_type=COMMON_STOCK,
                )
            )
            await self._session.flush()

    async def change(
        self,
        listing_id: UUID,
        primary: PrimaryTicker,
        former: tuple[str, date] | None,
        today: date,
    ) -> None:
        """New ticker, exchange or SEC position; a former ticker goes to the history."""
        async with translate_connection_errors():
            if former is not None:
                ticker, since = former
                self._session.add(
                    TickerHistoryEntity(
                        listing_id=listing_id, ticker=ticker, valid_from=since, valid_to=today
                    )
                )
                await self._session.flush()
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id == listing_id)
                .values(
                    ticker=primary.ticker,
                    exchange_mic=primary.exchange_mic,
                    sec_order=primary.sec_order,
                )
            )

    async def remove(self, listing_id: UUID) -> None:
        """Deletes a listing that is not a share class (a note or unit) and everything stored for
        it. A primary is never touched: company measures point at primaries only."""
        async with translate_connection_errors():
            primary = await self._session.scalar(
                select(ListingEntity.is_primary).where(ListingEntity.id == listing_id)
            )
            if primary is None or primary:
                return
            for table, column in _LISTING_DATA:
                await self._session.execute(
                    text(f"DELETE FROM {table} WHERE {column} = :id"),  # noqa: S608 - fixed names
                    {"id": listing_id},
                )
            await self._session.execute(
                text("DELETE FROM listings WHERE id = :id AND NOT is_primary"), {"id": listing_id}
            )

    async def delist(self, listing_id: UUID, today: date) -> None:
        async with translate_connection_errors():
            await self._session.execute(
                update(ListingEntity)
                .where(ListingEntity.id == listing_id)
                .values(delisted_on=today)
            )


def _to_model(entity: ListingEntity, changed_on: date | None) -> Listing:
    return Listing(
        id=entity.id,
        company_id=entity.company_id,
        exchange_mic=cast("Literal['XNYS', 'XNAS']", entity.exchange_mic),
        ticker=entity.ticker,
        sec_order=entity.sec_order,
        listed_from=entity.listed_from,
        ticker_since=changed_on or entity.listed_from,
        delisted_on=entity.delisted_on,
    )
