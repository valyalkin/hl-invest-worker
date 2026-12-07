"""Read-only access to `jobs`, reference data owned and seeded by the backend's migrations."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.job import Job
from repository.database.errors import translate_connection_errors


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, name: str) -> Job | None:
        async with translate_connection_errors():
            result = await self._session.execute(
                text(
                    "SELECT id, name, display_name, stale_after, max_duration "
                    "FROM jobs WHERE name = :name"
                ),
                {"name": name},
            )
            row = result.mappings().one_or_none()
        return None if row is None else Job.model_validate(dict(row))
