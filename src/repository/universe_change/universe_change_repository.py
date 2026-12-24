"""The review list of each universe run (`universe_run_changes`, FR-014). Insert only."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Date, Integer, Numeric, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from model.domain.universe_change import UniverseChange
from repository.database.base import Base
from repository.database.errors import translate_connection_errors


class UniverseChangeEntity(Base):
    __tablename__ = "universe_run_changes"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    job_run_id: Mapped[UUID]
    cik: Mapped[int] = mapped_column(Integer)
    company_id: Mapped[UUID | None]
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(24))
    rule: Mapped[str | None] = mapped_column(String(32))
    measured_value: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    threshold: Mapped[Decimal | None] = mapped_column(Numeric(22, 2))
    below_since: Mapped[date | None] = mapped_column(Date)


class UniverseChangeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert(self, job_run_id: UUID, changes: Sequence[UniverseChange]) -> None:
        if not changes:
            return
        async with translate_connection_errors():
            self._session.add_all(
                UniverseChangeEntity(
                    id=uuid4(),
                    job_run_id=job_run_id,
                    cik=change.cik,
                    company_id=change.company_id,
                    name=change.name[:255],
                    kind=change.kind.value,
                    rule=change.rule,
                    measured_value=change.measured_value,
                    threshold=change.threshold,
                    below_since=change.below_since,
                )
                for change in changes
            )
            await self._session.flush()
