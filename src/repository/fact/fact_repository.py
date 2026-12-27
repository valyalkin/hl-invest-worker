"""Writes one company's filings, fact rows and gaps for `fundamentals-refresh` (research R-110).

`filings`, `financial_facts` and `fact_exclusions` are insert-only (`ON CONFLICT DO NOTHING`);
this module never updates or deletes them. `fact_gaps` is the current set, replaced per company.
Times come from the database clock; the service commits.
"""

from collections.abc import Iterable, Sequence
from uuid import UUID, uuid4

from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.fact import FactExclusion, FactRow, Filing, StoredValue
from model.domain.gap import Gap
from model.domain.period import Period, PeriodKind
from repository.database.errors import translate_connection_errors
from repository.fact.fact_entity import (
    FactExclusionEntity,
    FactGapEntity,
    FilingEntity,
    FinancialFactEntity,
)

SOURCE = "EDGAR"


class FactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def stored_values(self, company_id: UUID) -> list[StoredValue]:
        """Every stored row of the company: what the next filing is compared against. A row in
        `fact_exclusions` is returned with `excluded`, so it is never inserted again."""
        f, x = FinancialFactEntity, FactExclusionEntity
        query = select(
            f.id,
            exists().where(x.fact_id == f.id).label("excluded"),
            f.fact_key,
            f.period_kind,
            f.period_start,
            f.period_end,
            f.fiscal_year,
            f.value,
            f.accession_number,
            f.filed_on,
            f.share_class_basis,
        ).where(f.company_id == company_id)
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return [
            StoredValue(
                fact_key=row.fact_key,
                period=Period(
                    kind=PeriodKind(row.period_kind),
                    start=row.period_start,
                    end=row.period_end,
                    fiscal_year=row.fiscal_year,
                ),
                value=row.value,
                accession_number=row.accession_number,
                filed_on=row.filed_on,
                share_class_basis=row.share_class_basis,
                fact_id=row.id,
                excluded=row.excluded,
            )
            for row in rows
        ]

    async def insert_exclusions(
        self, exclusions: Sequence[FactExclusion], rules_version: str
    ) -> int:
        """Records versions found wrong in scale; one already recorded is left as it is."""
        if not exclusions:
            return 0
        values = [
            {
                "fact_id": e.fact_id,
                "reason": e.reason.value,
                "detail": e.detail,
                "rules_version": rules_version,
                "decided_at": func.now(),
            }
            for e in exclusions
        ]
        statement = (
            insert(FactExclusionEntity)
            .values(values)
            .on_conflict_do_nothing()
            .returning(FactExclusionEntity.fact_id)
        )
        async with translate_connection_errors():
            written = (await self._session.execute(statement)).all()
        return len(written)

    async def insert_filings(self, company_id: UUID, filings: Iterable[Filing]) -> None:
        values = [
            {
                "accession_number": f.accession_number,
                "company_id": company_id,
                "form": f.form,
                "filed_on": f.filed_on,
                "period_end": f.period_end,
                "source": SOURCE,
            }
            for f in filings
        ]
        if not values:
            return
        async with translate_connection_errors():
            await self._session.execute(
                insert(FilingEntity).values(values).on_conflict_do_nothing()
            )

    async def insert_facts(
        self, company_id: UUID, rows: Sequence[FactRow], rules_version: str
    ) -> int:
        """Inserts the new rows; returns how many were written."""
        if not rows:
            return 0
        values = [
            {
                "id": uuid4(),
                "company_id": company_id,
                "fact_key": o.fact_key,
                "period_kind": o.period.kind.value,
                "fiscal_year": o.period.fiscal_year,
                "period_start": o.period.start,
                "period_end": o.period.end,
                "value": o.value,
                "unit": o.unit,
                "currency": o.currency,
                "concept": o.concept,
                "is_fallback": o.is_fallback,
                "derived_from": list(o.derived_from) if o.derived_from is not None else None,
                "accession_number": o.accession_number,
                "filed_on": o.filed_on,
                "source": SOURCE,
                "retrieved_at": func.now(),
                "rules_version": rules_version,
                "change_kind": row.change_kind.value,
                "share_class_basis": o.share_class_basis,
            }
            for row in rows
            for o in (row.observation,)
        ]
        written = 0
        async with translate_connection_errors():
            # Batches stay under asyncpg's 32,767 bind parameters (19 columns a row).
            for start in range(0, len(values), 1000):
                result = await self._session.execute(
                    insert(FinancialFactEntity)
                    .values(values[start : start + 1000])
                    .on_conflict_do_nothing()
                    .returning(FinancialFactEntity.id)
                )
                written += len(result.all())
        return written

    async def replace_gaps(self, company_id: UUID, gaps: Sequence[Gap], rules_version: str) -> None:
        async with translate_connection_errors():
            await self._session.execute(
                delete(FactGapEntity).where(FactGapEntity.company_id == company_id)
            )
            if gaps:
                await self._session.execute(
                    insert(FactGapEntity).values(
                        [
                            {
                                "company_id": company_id,
                                "fact_key": g.fact_key,
                                "fiscal_year": g.fiscal_year,
                                "reason": g.reason.value,
                                "check_name": g.check_name.value if g.check_name else None,
                                "raw_value": g.raw_value,
                                "raw_unit": g.raw_unit,
                                "accession_number": g.accession_number,
                                "rules_version": rules_version,
                            }
                            for g in gaps
                        ]
                    )
                )
