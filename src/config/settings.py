"""The aggregate of every settings file, built once at startup and passed down explicitly."""

from typing import Self

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_settings import BaseSettings

from config.app import AppSettings
from config.database import DatabaseSettings
from config.edgar import EdgarSettings
from config.eodhd import EodhdSettings
from config.fx import FxSettings
from config.logging import LoggingSettings


class ConfigurationError(Exception):
    """One or more environment variables are missing or invalid. The message names each one and
    never contains a value."""


class Settings(BaseModel):
    """One field per concern; each concern is its own `BaseSettings` with its own env prefix.

    This class reads nothing itself. [load] reads the environment; tests construct it directly.
    """

    model_config = ConfigDict(frozen=True)

    app: AppSettings
    database: DatabaseSettings
    logging: LoggingSettings
    edgar: EdgarSettings
    eodhd: EodhdSettings
    fx: FxSettings

    @classmethod
    def load(cls) -> Self:
        """Read every concern from the environment, reporting every bad variable at once."""
        problems: list[str] = []
        app = _read(AppSettings, problems)
        database = _read(DatabaseSettings, problems)
        logging = _read(LoggingSettings, problems)
        edgar = _read(EdgarSettings, problems)
        eodhd = _read(EodhdSettings, problems)
        fx = _read(FxSettings, problems)
        if (
            app is None
            or database is None
            or logging is None
            or edgar is None
            or eodhd is None
            or fx is None
        ):
            raise ConfigurationError("Invalid configuration: " + "; ".join(problems))
        return cls(app=app, database=database, logging=logging, edgar=edgar, eodhd=eodhd, fx=fx)


def _read[T: BaseSettings](settings_class: type[T], problems: list[str]) -> T | None:
    try:
        return settings_class()
    except ValidationError as exc:
        prefix = str(settings_class.model_config.get("env_prefix", ""))
        for error in exc.errors(include_input=False, include_url=False):
            variable = (prefix + "_".join(str(part) for part in error["loc"])).upper()
            problems.append(f"{variable}: {error['msg']}")
        return None
