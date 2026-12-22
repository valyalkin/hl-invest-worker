"""The test configuration: built explicitly, never read from the environment."""

from pydantic import SecretStr

from config.app import AppSettings
from config.database import DatabaseSettings
from config.edgar import EdgarSettings
from config.eodhd import EodhdSettings
from config.fx import FxSettings
from config.logging import LoggingSettings
from config.settings import Settings


def make_settings(  # noqa: PLR0917
    host: str = "127.0.0.1",
    port: int = 1,
    name: str = "unused",
    username: str = "unused",
    password: str = "unused",  # noqa: S107 - a throwaway test value
    heartbeat_delay_seconds: int = 0,
    worker_version: str = "test-1",
) -> Settings:
    return Settings(
        app=AppSettings(
            worker_version=worker_version, heartbeat_delay_seconds=heartbeat_delay_seconds
        ),
        database=DatabaseSettings(
            host=host,
            port=port,
            name=name,
            username=SecretStr(username),
            password=SecretStr(password),
            connect_timeout=2.0,
        ),
        logging=LoggingSettings(level="INFO"),
        edgar=EdgarSettings(edgar_mode="replay"),
        eodhd=EodhdSettings(eodhd_mode="replay"),
        fx=FxSettings(fx_mode="replay"),
    )
