"""The US trading calendar (research R-208). Insert only. The service commits."""

from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy import Date, DateTime, String, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from repository.database.base import Base
from repository.database.batching import batches
from repository.database.errors import translate_connection_errors

MARKET = "US"
SOURCE = "EODHD"


class TradingDayEntity(Base):
    __tablename__ = "trading_days"

    market: Mapped[str] = mapped_column(String(8), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TradingDayRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def all_days(self) -> list[date]:
        query = (
            select(TradingDayEntity.trade_date)
            .where(TradingDayEntity.market == MARKET)
            .order_by(TradingDayEntity.trade_date)
        )
        async with translate_connection_errors():
            return list((await self._session.scalars(query)).all())

    async def latest_before(self, day: date) -> date | None:
        """The last stored trading day before `day`: the bulk day a run on `day` can read."""
        query = select(func.max(TradingDayEntity.trade_date)).where(
            TradingDayEntity.market == MARKET, TradingDayEntity.trade_date < day
        )
        async with translate_connection_errors():
            return await self._session.scalar(query)

    async def add(self, days: Iterable[date], retrieved_at: datetime) -> int:
        values = [
            {"market": MARKET, "trade_date": day, "source": SOURCE, "retrieved_at": retrieved_at}
            for day in sorted(set(days))
        ]
        inserted = 0
        for batch in batches(values, 4):
            statement = (
                insert(TradingDayEntity)
                .values(list(batch))
                .on_conflict_do_nothing(index_elements=["market", "trade_date"])
                .returning(TradingDayEntity.trade_date)
            )
            async with translate_connection_errors():
                inserted += len((await self._session.execute(statement)).all())
        return inserted
