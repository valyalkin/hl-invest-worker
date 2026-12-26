"""Price bars for `prices-daily` (research R-202, R-206). Insert new bars, never overwrite one:
[replace_with_revision] is the only update, and it copies the replaced version to
`price_bar_revisions` first, in the same transaction. The service commits."""

from collections.abc import Collection, Iterable
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import DateTime, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.price_bar import PriceBar
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors
from repository.price_bar.price_bar_entity import PriceBarEntity, PriceBarRevisionEntity

SOURCE = "EODHD"


class PriceBarRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def on_date(self, listing_ids: Collection[UUID], day: date) -> dict[UUID, PriceBar]:
        """The stored bars of these listings on one day, by listing."""
        if not listing_ids:
            return {}
        query = select(PriceBarEntity).where(
            PriceBarEntity.trade_date == day, PriceBarEntity.listing_id.in_(listing_ids)
        )
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return {row.listing_id: _to_model(row) for row in rows}

    async def last_valid_before(
        self, listing_ids: Collection[UUID], day: date
    ) -> dict[UUID, PriceBar]:
        """Each listing's last valid bar before `day`: the close the move check compares to."""
        if not listing_ids:
            return {}
        b = PriceBarEntity
        last = (
            select(b.listing_id, func.max(b.trade_date).label("trade_date"))
            .where(b.listing_id.in_(listing_ids), b.trade_date < day, b.check_failed.is_(None))
            .group_by(b.listing_id)
            .subquery()
        )
        query = select(b).join(
            last, (last.c.listing_id == b.listing_id) & (last.c.trade_date == b.trade_date)
        )
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return {row.listing_id: _to_model(row) for row in rows}

    async def history(self, listing_id: UUID, start: date | None = None) -> list[PriceBar]:
        """A listing's stored bars from `start` (all when None), oldest first."""
        query = select(PriceBarEntity).where(PriceBarEntity.listing_id == listing_id)
        if start is not None:
            query = query.where(PriceBarEntity.trade_date >= start)
        query = query.order_by(PriceBarEntity.trade_date)
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return [_to_model(row) for row in rows]

    async def insert_new(self, bars: Iterable[PriceBar], received_at: datetime) -> list[UUID]:
        """Inserts bars not stored yet; returns the listing of each inserted row."""
        values = [_columns(bar, received_at) for bar in bars]
        inserted: list[UUID] = []
        for batch in batches(values, len(values[0]) if values else 1):
            statement = (
                insert(PriceBarEntity)
                .values(list(batch))
                .on_conflict_do_nothing(index_elements=["listing_id", "trade_date"])
                .returning(PriceBarEntity.listing_id)
            )
            async with translate_connection_errors():
                inserted.extend(row[0] for row in (await self._session.execute(statement)).all())
        return inserted

    async def replace_with_revision(
        self, old: PriceBar, new: PriceBar, received_at: datetime
    ) -> PriceBar:
        """Copies the stored version to `price_bar_revisions` (with its own `received_at`), then
        stores `new` as the next revision. Both statements run in the caller's transaction."""
        b, r = PriceBarEntity, PriceBarRevisionEntity
        corrected = new.model_copy(update={"revision": old.revision + 1})
        key = (
            b.listing_id == old.listing_id,
            b.trade_date == old.trade_date,
            b.revision == old.revision,
        )
        copy = insert(r).from_select(
            [
                r.listing_id,
                r.trade_date,
                r.revision,
                r.open,
                r.high,
                r.low,
                r.close,
                r.volume,
                r.currency,
                r.source,
                r.received_at,
                r.check_failed,
                r.replaced_at,
            ],
            select(
                b.listing_id,
                b.trade_date,
                b.revision,
                b.open,
                b.high,
                b.low,
                b.close,
                b.volume,
                b.currency,
                b.source,
                b.received_at,
                b.check_failed,
                literal(received_at, DateTime(timezone=True)),
            ).where(*key),
        )
        async with translate_connection_errors():
            await self._session.execute(copy)
            await self._session.execute(
                update(b).where(*key).values(_columns(corrected, received_at))
            )
        return corrected

    async def settle_volume(self, stored: PriceBar, volume: int, received_at: datetime) -> None:
        """Updates a recent bar's volume in place, without a revision: the provider is still
        settling that day's volume (R-206)."""
        b = PriceBarEntity
        async with translate_connection_errors():
            await self._session.execute(
                update(b)
                .where(
                    b.listing_id == stored.listing_id,
                    b.trade_date == stored.trade_date,
                    b.revision == stored.revision,
                )
                .values(volume=volume, received_at=received_at)
            )

    async def set_checks(self, changes: Iterable[PriceBar]) -> None:
        """Stores each bar's re-run check result (`check_failed` only): a check result is
        derived from the bar's values, so changing it is no correction (R-207)."""
        b = PriceBarEntity
        for bar in changes:
            async with translate_connection_errors():
                await self._session.execute(
                    update(b)
                    .where(b.listing_id == bar.listing_id, b.trade_date == bar.trade_date)
                    .values(check_failed=bar.check_failed)
                )

    async def histories(
        self, listing_ids: Collection[UUID], start: date | None = None
    ) -> dict[UUID, list[PriceBar]]:
        """The stored bars of these listings from `start` (all when None), oldest first."""
        if not listing_ids:
            return {}
        b = PriceBarEntity
        query = select(b).where(b.listing_id.in_(listing_ids))
        if start is not None:
            query = query.where(b.trade_date >= start)
        query = query.order_by(b.listing_id, b.trade_date)
        result: dict[UUID, list[PriceBar]] = {}
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        for row in rows:
            result.setdefault(row.listing_id, []).append(_to_model(row))
        return result

    async def first_dates(self, listing_ids: Collection[UUID]) -> dict[UUID, date]:
        """Each listing's first stored bar date."""
        if not listing_ids:
            return {}
        b = PriceBarEntity
        query = (
            select(b.listing_id, func.min(b.trade_date))
            .where(b.listing_id.in_(listing_ids))
            .group_by(b.listing_id)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return {row[0]: row[1] for row in rows}


def _columns(bar: PriceBar, received_at: datetime) -> dict[str, object]:
    return {
        "listing_id": bar.listing_id,
        "trade_date": bar.trade_date,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
        "currency": bar.currency,
        "source": SOURCE,
        "received_at": received_at,
        "revision": bar.revision,
        "check_failed": bar.check_failed,
    }


def _to_model(row: PriceBarEntity) -> PriceBar:
    return PriceBar(
        listing_id=row.listing_id,
        trade_date=row.trade_date,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        currency=row.currency,
        revision=row.revision,
        check_failed=row.check_failed,
    )
