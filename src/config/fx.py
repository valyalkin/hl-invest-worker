"""FX rate settings: ECB reference rates through Frankfurter, free and keyless (research R-215)."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from config.edgar import PROJECT_ROOT

type FxMode = Literal["live", "replay"]


class FxSettings(BaseSettings):
    """`FX_MODE`, `FX_FIXTURES_DIR`. `replay` serves recorded files and never touches the
    network."""

    model_config = SettingsConfigDict(env_prefix="", frozen=True, extra="ignore")

    fx_mode: FxMode = "replay"
    fx_fixtures_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "frankfurter"
