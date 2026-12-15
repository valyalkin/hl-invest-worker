"""SEC EDGAR and rule-file settings (002 worker-cli.md "Environment (added)")."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# SEC fair-access policy: at most 10 requests per second per client (research R-104).
SEC_MAX_RPS = 10
PROJECT_ROOT = Path(__file__).resolve().parents[2]

type EdgarMode = Literal["live", "replay"]


class EdgarSettings(BaseSettings):
    """`EDGAR_MODE`, `EDGAR_FIXTURES_DIR`, `SEC_USER_AGENT`, `EDGAR_MAX_RPS`,
    `EDGAR_MAX_IN_FLIGHT`, `RULES_DIR` (no prefix: the names are the contract).

    `replay` serves recorded files and never touches the network, so tests and local runs need no
    contact string; the chart sets `live`.
    """

    model_config = SettingsConfigDict(env_prefix="", frozen=True, extra="ignore")

    # Declared before sec_user_agent: its validator reads the mode.
    edgar_mode: EdgarMode = "replay"
    edgar_fixtures_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "edgar"
    # "<app name> <contact email>", required by the SEC. A secret: never logged or echoed.
    sec_user_agent: SecretStr | None = Field(default=None, validate_default=True)
    edgar_max_rps: int = Field(default=8, ge=1, le=SEC_MAX_RPS)
    edgar_max_in_flight: int = Field(default=4, ge=1, le=SEC_MAX_RPS)
    rules_dir: Path = PROJECT_ROOT / "rules"

    @field_validator("sec_user_agent")
    @classmethod
    def _required_when_live(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        if info.data.get("edgar_mode") != "live":
            return value
        if value is None or not value.get_secret_value().strip():
            raise ValueError("required when EDGAR_MODE is live")
        if "@" not in value.get_secret_value():
            raise ValueError("must contain a contact email address")
        return value
