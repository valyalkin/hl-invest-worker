"""At most one run per job at a time, whatever starts it (research R-015).

`concurrencyPolicy: Forbid` only stops the CronJob overlapping itself; a manual
`kubectl create job --from=cronjob/...` or a local `make run` is not covered by it. A Postgres
session-level advisory lock is: it is held on a dedicated connection for the whole run and
released when that connection ends - including when the process is killed.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from repository.database.engine import Database
from repository.database.errors import translate_connection_errors

LOCK_KEY_SQL = "hashtextextended('job:' || :name, 0)"


class AdvisoryLock:
    def __init__(self, database: Database) -> None:
        self._database = database

    @asynccontextmanager
    async def hold(self, job_name: str) -> AsyncIterator[bool]:
        """Yields whether the lock was acquired. Never waits for another holder.

        Only acquiring is translated into `DatabaseUnavailableError`; whatever the body raises
        passes through unchanged.
        """
        async with AsyncExitStack() as stack:
            async with translate_connection_errors():
                connection = await stack.enter_async_context(self._database.connection())
                acquired = bool(
                    await connection.scalar(
                        text(f"SELECT pg_try_advisory_lock({LOCK_KEY_SQL})"), {"name": job_name}
                    )
                )
                await connection.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    await _unlock(connection, job_name)


async def _unlock(connection: AsyncConnection, job_name: str) -> None:
    """Best effort: if the connection is gone, Postgres has already released the lock with it."""
    try:
        await connection.scalar(
            text(f"SELECT pg_advisory_unlock({LOCK_KEY_SQL})"), {"name": job_name}
        )
        await connection.commit()
    except SQLAlchemyError, OSError:
        logging.getLogger(__name__).warning(
            "advisory_unlock_failed", extra={"fields": {"job": job_name}}
        )
