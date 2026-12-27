"""Per-class share counts from full XBRL instances (research R-211). Insert only: a filing's rows
are written once and never changed. The service commits."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.class_share import ClassCount
from repository.class_share.class_share_entity import ClassShareCountEntity
from repository.database.errors import translate_connection_errors

SOURCE = "EDGAR"
# A cover page without class members is stored under this member.
NO_MEMBER = "dei:NoClassMember"


class ClassShareRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def counts(self, company_id: UUID) -> list[ClassCount]:
        e = ClassShareCountEntity
        query = select(e).where(e.company_id == company_id).order_by(e.filed_on, e.class_member)
        async with translate_connection_errors():
            rows = (await self._session.scalars(query)).all()
        return [
            ClassCount(
                accession=row.accession_number,
                filed_on=row.filed_on,
                member=None if row.class_member == NO_MEMBER else row.class_member,
                trading_symbol=row.trading_symbol,
                shares=int(row.shares),
                as_of=row.as_of,
            )
            for row in rows
        ]

    async def latest_cover_symbols(self) -> dict[UUID, frozenset[str]]:
        """Each company's class tickers on its latest read cover page (latest filing date)."""
        e = ClassShareCountEntity
        latest = (
            select(e.company_id, func.max(e.filed_on).label("filed_on"))
            .group_by(e.company_id)
            .subquery()
        )
        query = (
            select(e.company_id, e.trading_symbol)
            .join(
                latest,
                (latest.c.company_id == e.company_id) & (latest.c.filed_on == e.filed_on),
            )
            .where(e.trading_symbol.is_not(None))
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        symbols: dict[UUID, set[str]] = {}
        for company_id, symbol in rows:
            if symbol:
                symbols.setdefault(company_id, set()).add(symbol)
        return {company_id: frozenset(found) for company_id, found in symbols.items()}

    async def read_accessions(self, company_id: UUID) -> set[str]:
        e = ClassShareCountEntity
        query = select(e.accession_number).where(e.company_id == company_id).distinct()
        async with translate_connection_errors():
            return set((await self._session.scalars(query)).all())

    async def insert(
        self, company_id: UUID, counts: Sequence[ClassCount], retrieved_at: datetime
    ) -> int:
        if not counts:
            return 0
        values = [
            {
                "id": uuid4(),
                "company_id": company_id,
                "accession_number": count.accession,
                "filed_on": count.filed_on,
                "class_member": count.member or NO_MEMBER,
                "trading_symbol": count.trading_symbol,
                "shares": count.shares,
                "as_of": count.as_of,
                "source": SOURCE,
                "retrieved_at": retrieved_at,
            }
            for count in counts
        ]
        statement = (
            insert(ClassShareCountEntity)
            .values(values)
            .on_conflict_do_nothing(constraint="uq_class_share_counts_member")
            .returning(ClassShareCountEntity.id)
        )
        async with translate_connection_errors():
            return len((await self._session.execute(statement)).all())
