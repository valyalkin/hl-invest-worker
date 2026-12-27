"""Reported values mapped onto fact keys (data-model.md `filings`, `financial_facts`)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from model.domain.period import Period


class ChangeKind(StrEnum):
    """How a row differs from the previous row of the same period (research R-110)."""

    ORIGINAL = "ORIGINAL"
    RESTATEMENT = "RESTATEMENT"
    SPLIT = "SPLIT"


class Filing(BaseModel):
    model_config = ConfigDict(frozen=True)

    accession_number: str
    form: str
    filed_on: date
    period_end: date | None


class Observation(BaseModel):
    """One value one filing reported for one period, as mapped onto a fact key."""

    model_config = ConfigDict(frozen=True)

    fact_key: str
    period: Period
    value: Decimal
    unit: str
    concept: str
    accession_number: str
    form: str
    filed_on: date
    is_fallback: bool = False
    derived_from: tuple[str, ...] | None = None
    # 003 R-211: set on values expressed in equivalents of one class ("Class A equivalents").
    share_class_basis: str | None = None

    @property
    def currency(self) -> str | None:
        """ISO 4217 code for money (`USD`) and per-share (`USD/shares`) units; None for shares."""
        code = self.unit.split("/", 1)[0]
        return code if len(code) == 3 and code.isalpha() and code.isupper() else None


class FactRow(BaseModel):
    """An observation that adds information: a new period, or a value that changed (R-110)."""

    model_config = ConfigDict(frozen=True)

    observation: Observation
    change_kind: ChangeKind


class StoredValue(BaseModel):
    """What the database already holds for a (fact, period): enough to decide what is new."""

    model_config = ConfigDict(frozen=True)

    fact_key: str
    period: Period
    value: Decimal
    accession_number: str
    filed_on: date
    share_class_basis: str | None = None
    # 003 T117: the row's id, and whether `fact_exclusions` holds it (wrong in scale, never used).
    fact_id: UUID | None = None
    excluded: bool = False


class ExclusionReason(StrEnum):
    SCALE = "SCALE"


class FactExclusion(BaseModel):
    """A stored version that is never any period's value (`fact_exclusions`, 003 T117)."""

    model_config = ConfigDict(frozen=True)

    fact_id: UUID
    reason: ExclusionReason
    detail: str
