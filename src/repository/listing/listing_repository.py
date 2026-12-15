"""Each company's primary listing and its former tickers (research R-106). The service commits."""

from datetime import date
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.listing import Listing, PrimaryTicker
from repository.database.errors import translate_connection_errors
from repository.listing.listing_entity import ListingEntity, TickerHistoryEntity

CURRENCY = "USD"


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
