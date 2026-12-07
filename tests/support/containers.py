"""Postgres with the backend's real schema: Flyway applies schema/migrations (research R-016).

The schema is never hand-written here. `make sync-schema` copies the backend's migrations, CI's
schema-drift job fails when the copy differs from the backend's main, and a pinned Flyway
container applies them exactly as the backend does.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network

POSTGRES_IMAGE = "postgres:17.7-alpine"
# Same Flyway version as the backend (Spring Boot 4.1 manages 12.4.0).
FLYWAY_IMAGE = "flyway/flyway:12.4.0-alpine"
MIGRATIONS = Path(__file__).resolve().parents[2] / "schema" / "migrations"
DB_ALIAS = "postgres"
DB_NAME = "hl_invest"
DB_USER = "hl_invest"
DB_PASSWORD = "test-only"
FLYWAY_TIMEOUT_SECONDS = 120


class MigrationError(RuntimeError):
    pass


@contextmanager
def migrated_postgres() -> Iterator[PostgresContainer]:
    with Network() as network:
        postgres = (
            PostgresContainer(
                POSTGRES_IMAGE,
                username=DB_USER,
                password=DB_PASSWORD,
                dbname=DB_NAME,
                driver="asyncpg",
            )
            .with_network(network)
            .with_network_aliases(DB_ALIAS)
        )
        with postgres:
            _migrate(network)
            yield postgres


def _migrate(network: Network) -> None:
    flyway = (
        DockerContainer(FLYWAY_IMAGE)
        .with_network(network)
        .with_volume_mapping(str(MIGRATIONS), "/flyway/sql", "ro")
        .with_command(
            f"-url=jdbc:postgresql://{DB_ALIAS}:5432/{DB_NAME} -user={DB_USER} "
            f"-password={DB_PASSWORD} -locations=filesystem:/flyway/sql -connectRetries=10 migrate"
        )
    )
    flyway.start()
    try:
        result = flyway.get_wrapped_container().wait(timeout=FLYWAY_TIMEOUT_SECONDS)
        if result.get("StatusCode") != 0:
            logs = flyway.get_wrapped_container().logs().decode(errors="replace")
            raise MigrationError(f"Flyway failed:\n{logs}")
    finally:
        flyway.stop()


def host_and_port(postgres: PostgresContainer) -> tuple[str, int]:
    return postgres.get_container_host_ip(), int(postgres.get_exposed_port(5432))
