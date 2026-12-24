"""One row of a universe run's review list (data-model.md `universe_run_changes`, FR-014)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


class ChangeKind(StrEnum):
    """Values match the `universe_run_changes.kind` CHECK."""

    ADMITTED = "ADMITTED"
    NOT_ADMITTED = "NOT_ADMITTED"
    KEPT_BELOW_SIZE = "KEPT_BELOW_SIZE"
    KEPT_BELOW_LIQUIDITY = "KEPT_BELOW_LIQUIDITY"
    DROPPED = "DROPPED"
    REACTIVATED = "REACTIVATED"
    PRIMARY_CHANGED = "PRIMARY_CHANGED"


class ChangeRule(StrEnum):
    SIZE_MARKET_CAP = "SIZE_MARKET_CAP"
    SIZE_PUBLIC_FLOAT = "SIZE_PUBLIC_FLOAT"
    LIQUIDITY = "LIQUIDITY"
    PRIMARY_MOST_TRADED = "PRIMARY_MOST_TRADED"


@dataclass(frozen=True)
class UniverseChange:
    cik: int
    name: str
    kind: ChangeKind
    company_id: UUID | None = None  # None exactly for NOT_ADMITTED
    rule: str | None = None
    measured_value: Decimal | None = None
    threshold: Decimal | None = None
    below_since: date | None = None
