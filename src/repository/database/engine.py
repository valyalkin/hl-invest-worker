"""The engine and the session factory: created once per process, disposed on exit."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from config.database import DatabaseSettings
from repository.database.unit_of_work import UnitOfWork


def database_url(settings: DatabaseSettings) -> URL:
    """Built from parts, so the password never sits in a plain string that could be logged."""
    return URL.create(
        "postgresql+asyncpg",
        username=settings.username.get_secret_value(),
        password=settings.password.get_secret_value(),
        host=settings.host,
        port=settings.port,
        database=settings.name,
    )


class Database:
    def __init__(self, settings: DatabaseSettings) -> None:
        self.engine: AsyncEngine = create_async_engine(
            database_url(settings),
            # One run needs two connections: the advisory lock's and the work's.
            pool_size=2,
            max_overflow=1,
            pool_pre_ping=True,
            # No asyncpg statement cache: each fact-insert batch size is its own statement, and
            # the cached plans of 1,000-row VALUES lists took the homelab Postgres past its
            # memory limit (OOM-killed on the first live fundamentals-refresh, 2026-12-15).
            connect_args={
                "timeout": settings.connect_timeout,
                "prepared_statement_cache_size": 0,
            },
        )
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncIterator[UnitOfWork]:
        """One short transaction. Uncommitted work is rolled back when the block exits."""
        async with self._sessions() as session:
            yield UnitOfWork(session)

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConnection]:
        """A dedicated connection, for a session-level advisory lock."""
        async with self.engine.connect() as connection:
            yield connection

    async def dispose(self) -> None:
        await self.engine.dispose()
