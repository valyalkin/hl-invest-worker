"""A missing or rejected value (data-model.md `fact_gaps`, research R-111)."""

from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from model.rules.fact_rules import CheckName


class GapReason(StrEnum):
    """Values match the `fact_gaps.reason` CHECK."""

    NOT_REPORTED = "NOT_REPORTED"
    NO_MAPPED_LINE = "NO_MAPPED_LINE"
    FAILED_CHECK = "FAILED_CHECK"


class Gap(BaseModel):
    model_config = ConfigDict(frozen=True)

    fact_key: str
    fiscal_year: int
    reason: GapReason
    check_name: CheckName | None = None
    raw_value: Decimal | None = None
    raw_unit: str | None = None
    accession_number: str | None = None

    @model_validator(mode="after")
    def _check_iff_failed(self) -> Self:
        if (self.check_name is not None) != (self.reason is GapReason.FAILED_CHECK):
            raise ValueError("check_name is set exactly when the reason is FAILED_CHECK")
        return self
