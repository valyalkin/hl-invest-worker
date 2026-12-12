"""Writes one company's `company_coverage` row for `fundamentals-refresh` (research R-115).

One row per company, replaced on every load. `computed_at` comes from the database clock; the
service commits.
"""

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.coverage import Coverage
from repository.coverage.coverage_entity import CompanyCoverageEntity
from repository.database.errors import translate_connection_errors


class CoverageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert(self, company_id: UUID, coverage: Coverage, rules_version: str) -> None:
        values = coverage.model_dump() | {
            "company_id": company_id,
            "rules_version": rules_version,
            "computed_at": func.now(),
        }
        statement = insert(CompanyCoverageEntity).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=[CompanyCoverageEntity.company_id],
            set_={key: statement.excluded[key] for key in values if key != "company_id"},
        )
        async with translate_connection_errors():
            await self._session.execute(statement)
