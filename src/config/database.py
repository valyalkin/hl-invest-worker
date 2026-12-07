"""Settings for the Postgres connection."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """`DATABASE_*` environment variables (contracts/worker-cli.md "Environment").

    Host, name and credentials have **no default**: a missing value fails startup naming the
    variable instead of pointing the worker at the wrong database. The credentials are
    `SecretStr`, so they never appear in `repr()`, `str()` or a log line.
    """

    model_config = SettingsConfigDict(env_prefix="DATABASE_", frozen=True, extra="ignore")

    host: str = Field(min_length=1)
    port: int = Field(default=5432, ge=1, le=65535)
    name: str = Field(min_length=1)
    username: SecretStr
    password: SecretStr
    # Seconds to wait for a connection before the run fails as "database unavailable".
    connect_timeout: float = Field(default=5.0, gt=0)
