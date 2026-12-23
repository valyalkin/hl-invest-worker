"""One Postgres for the whole integration suite, its schema built by Flyway from the backend's
migrations. Each test starts with empty `job_runs` and universe tables; `jobs` and
`fact_definitions` are seed data and never truncated."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer

from config.settings import Settings
from repository.database.engine import Database
from runner.dependencies import Dependencies, build
from tests.support import containers
from tests.support.settings import make_settings

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with containers.migrated_postgres() as container:
        yield container


@pytest.fixture(scope="session")
def settings(postgres: PostgresContainer) -> Settings:
    host, port = containers.host_and_port(postgres)
    return make_settings(
        host=host,
        port=port,
        name=containers.DB_NAME,
        username=containers.DB_USER,
        password=containers.DB_PASSWORD,
    )


@pytest.fixture(scope="session")
async def database(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings.database)
    yield database
    await database.dispose()


@pytest.fixture(scope="session")
def engine(database: Database) -> AsyncEngine:
    return database.engine


@pytest.fixture(autouse=True)
async def clean_runs(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE job_runs, companies, trading_days, fx_rates CASCADE")
        )


@pytest.fixture
async def dependencies(settings: Settings) -> AsyncIterator[Dependencies]:
    dependencies = build(settings)
    yield dependencies
    await dependencies.close()


def worker_env(settings: Settings, **extra: str) -> dict[str, str]:
    """The environment the image would get, for tests that start the worker as a process."""
    import os  # noqa: PLC0415 - only the subprocess tests need it

    return {
        "PATH": os.environ["PATH"],
        "DATABASE_HOST": settings.database.host,
        "DATABASE_PORT": str(settings.database.port),
        "DATABASE_NAME": settings.database.name,
        "DATABASE_USERNAME": settings.database.username.get_secret_value(),
        "DATABASE_PASSWORD": settings.database.password.get_secret_value(),
        "WORKER_VERSION": "it-1",
        **extra,
    }
