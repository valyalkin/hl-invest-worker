"""EODHD price provider settings (003 worker-cli.md "Environment (added)", research R-201, R-204,
R-222)."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from config.edgar import PROJECT_ROOT

# The operator's plan allows 10,000 calls a day (confirmed P0 2026-12-21).
EODHD_PLAN_DAILY_LIMIT = 10_000
# EODHD allows about 1,000 requests a minute; the client stays well under it.
EODHD_MAX_RPS_LIMIT = 20

type EodhdMode = Literal["live", "replay"]


class EodhdSettings(BaseSettings):
    """`EODHD_MODE`, `EODHD_FIXTURES_DIR`, `EODHD_API_TOKEN`, `EODHD_DAILY_CALL_BUDGET`,
    `EODHD_CALL_RESERVE`, `EODHD_MAX_RPS` (no prefix: the names are the contract).

    A missing token is valid even in `live`: the price jobs then end `SUCCEEDED` with
    `NO_PROVIDER_KEY` (FR-026) rather than failing at startup. The token is a secret, never logged.
    """

    model_config = SettingsConfigDict(env_prefix="", frozen=True, extra="ignore")

    eodhd_mode: EodhdMode = "replay"
    eodhd_fixtures_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "eodhd"
    eodhd_api_token: SecretStr | None = None
    eodhd_daily_call_budget: int = Field(default=9000, ge=1, le=EODHD_PLAN_DAILY_LIMIT)
    # Left unspent by prices-daily for the weekly universe run.
    eodhd_call_reserve: int = Field(default=300, ge=0, le=EODHD_PLAN_DAILY_LIMIT)
    eodhd_max_rps: int = Field(default=10, ge=1, le=EODHD_MAX_RPS_LIMIT)
