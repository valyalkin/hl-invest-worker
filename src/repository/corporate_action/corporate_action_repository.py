"""Splits and cash dividends (research R-202). Insert only: a provider value that differs from
the stored one is reported back, never written over it. The service commits."""

from collections.abc import Collection, Sequence
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.corporate_action import CashDividend, Split
from repository.corporate_action.corporate_action_entity import CorporateActionEntity
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors

SOURCE = "EODHD"
SPLIT = "SPLIT"
DIVIDEND = "CASH_DIVIDEND"


class CorporateActionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def splits(self, listing_ids: Collection[UUID]) -> dict[UUID, list[Split]]:
        """Each listing's stored splits, oldest first (listings without any are absent)."""
        if not listing_ids:
            return {}
        a = CorporateActionEntity
        query = (
            select(a)
            .where(a.kind == SPLIT, a.listing_id.in_(listing_ids))
            .order_by(a.listing_id, a.effective_date)
        )
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        result: dict[UUID, list[Split]] = {}
        for row in rows:
            result.setdefault(row.listing_id, []).append(_split(row))
        return result

    async def insert_splits(
        self, splits: Sequence[Split], retrieved_at: datetime
    ) -> tuple[int, list[Split]]:
        """Inserts new splits. Returns (inserted, provider splits that differ from stored ones)."""
        stored = await self._stored(SPLIT, [(s.listing_id, s.effective_date) for s in splits])
        changed = [
            s
            for s in splits
            if (row := stored.get((s.listing_id, s.effective_date))) is not None
            and (row.ratio_numerator, row.ratio_denominator)
            != (Decimal(s.numerator), Decimal(s.denominator))
        ]
        values = [
            {
                "id": uuid4(),
                "listing_id": s.listing_id,
                "kind": SPLIT,
                "effective_date": s.effective_date,
                "ratio_numerator": s.numerator,
                "ratio_denominator": s.denominator,
                "source": SOURCE,
                "retrieved_at": retrieved_at,
            }
            for s in splits
            if (s.listing_id, s.effective_date) not in stored
        ]
        return await self._insert(values), changed

    async def insert_dividends(
        self, dividends: Sequence[CashDividend], retrieved_at: datetime
    ) -> int:
        stored = await self._stored(DIVIDEND, [(d.listing_id, d.ex_date) for d in dividends])
        values = [
            {
                "id": uuid4(),
                "listing_id": d.listing_id,
                "kind": DIVIDEND,
                "effective_date": d.ex_date,
                "amount": d.amount,
                "currency": d.currency,
                "source": SOURCE,
                "retrieved_at": retrieved_at,
            }
            for d in dividends
            if (d.listing_id, d.ex_date) not in stored
        ]
        return await self._insert(values)

    async def _stored(
        self, kind: str, keys: Sequence[tuple[UUID, object]]
    ) -> dict[tuple[UUID, object], CorporateActionEntity]:
        if not keys:
            return {}
        a = CorporateActionEntity
        query = select(a).where(
            a.kind == kind, tuple_(a.listing_id, a.effective_date).in_(list(set(keys)))
        )
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return {(row.listing_id, row.effective_date): row for row in rows}

    async def _insert(self, values: list[dict[str, object]]) -> int:
        inserted = 0
        for batch in batches(values, len(values[0]) if values else 1):
            statement = (
                insert(CorporateActionEntity)
                .values(list(batch))
                .on_conflict_do_nothing(constraint="uq_corporate_actions_event")
                .returning(CorporateActionEntity.id)
            )
            async with translate_connection_errors():
                inserted += len((await self._session.execute(statement)).all())
        return inserted


def _split(row: CorporateActionEntity) -> Split:
    numerator, denominator = row.ratio_numerator, row.ratio_denominator
    if numerator is None or denominator is None:  # the table's CHECK makes this impossible
        raise ValueError(f"split {row.id} has no ratio")
    return Split(
        listing_id=row.listing_id,
        effective_date=row.effective_date,
        numerator=int(numerator),
        denominator=int(denominator),
    )
