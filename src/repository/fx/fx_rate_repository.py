"""ECB reference rates as published (003 R-215). Insert only (ON CONFLICT DO NOTHING); the
service commits."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from model.domain.fx_rate import FxRow
from repository.database.base import Base
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors

SOURCE = "ECB"
COLUMNS_PER_ROW = 6


class FxRateEntity(Base):
    __tablename__ = "fx_rates"

    base: Mapped[str] = mapped_column(String(3), primary_key=True)
    quote: Mapped[str] = mapped_column(String(3), primary_key=True)
    rate_date: Mapped[date] = mapped_column(Date, primary_key=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    source: Mapped[str] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FxRateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest_dates(self, base: str) -> dict[str, date]:
        """The newest stored date per quote."""
        query = (
            select(FxRateEntity.quote, func.max(FxRateEntity.rate_date))
            .where(FxRateEntity.base == base)
            .group_by(FxRateEntity.quote)
        )
        async with translate_connection_errors():
            result = await self._session.execute(query)
            return {quote: day for quote, day in result.all()}  # noqa: C416 - Row to tuple

    async def stored(self, base: str, start: date, end: date) -> dict[tuple[str, date], Decimal]:
        query = select(FxRateEntity.quote, FxRateEntity.rate_date, FxRateEntity.rate).where(
            FxRateEntity.base == base, FxRateEntity.rate_date.between(start, end)
        )
        async with translate_connection_errors():
            result = await self._session.execute(query)
            return {(quote, day): rate for quote, day, rate in result.all()}

    async def insert(self, fx_rows: Sequence[FxRow], retrieved_at: datetime) -> int:
        values = [
            {
                "base": row.base,
                "quote": row.quote,
                "rate_date": row.rate_date,
                "rate": row.rate,
                "source": SOURCE,
                "retrieved_at": retrieved_at,
            }
            for row in fx_rows
        ]
        inserted = 0
        for batch in batches(values, COLUMNS_PER_ROW):
            statement = (
                insert(FxRateEntity)
                .values(list(batch))
                .on_conflict_do_nothing(index_elements=["base", "quote", "rate_date"])
                .returning(FxRateEntity.rate_date)
            )
            async with translate_connection_errors():
                inserted += len((await self._session.execute(statement)).all())
        return inserted
