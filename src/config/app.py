"""Settings that describe the worker itself."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Upper bound for the dev-only heartbeat delay: long enough to exercise overlap and stop handling,
# far below the CronJob's one-hour deadline.
MAX_HEARTBEAT_DELAY_SECONDS = 300


class AppSettings(BaseSettings):
    """`WORKER_VERSION` and `HEARTBEAT_DELAY_SECONDS` (no prefix: the names are the contract)."""

    model_config = SettingsConfigDict(env_prefix="", frozen=True, extra="ignore")

    # Recorded on every run; the chart sets it to the image tag.
    worker_version: str = Field(default="dev", min_length=1, max_length=64)
    # Test/dev only: makes the heartbeat wait. Never set in the chart.
    heartbeat_delay_seconds: int = Field(default=0, ge=0, le=MAX_HEARTBEAT_DELAY_SECONDS)
