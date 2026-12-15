"""A reporting period of a fact (data-model.md `financial_facts`, research R-110)."""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PeriodKind(StrEnum):
    ANNUAL = "ANNUAL"
    TRANSITION = "TRANSITION"


class Period(BaseModel):
    """`start` is None for balance-sheet (instant) and cover-page facts."""

    model_config = ConfigDict(frozen=True)

    kind: PeriodKind
    start: date | None
    end: date
    fiscal_year: int
