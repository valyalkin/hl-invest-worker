"""Which listing is the company's primary (research R-213). Pure.

The most-traded class (typical daily traded value) is primary. The current primary keeps its place
unless another class trades more than `primary_switch_margin` above it, so two classes trading
alike do not swap back and forth. Without any traded value, the first SEC-listed class is primary.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from model.rules.universe_rules import UniverseRules


class PrimaryReason(StrEnum):
    """Values match the `listings.primary_reason` CHECK."""

    MOST_TRADED = "MOST_TRADED"
    SEC_FIRST_LISTED = "SEC_FIRST_LISTED"
    ONLY_LISTING = "ONLY_LISTING"


@dataclass(frozen=True)
class ClassCandidate:
    ticker: str
    sec_order: int
    adtv: Decimal | None


@dataclass(frozen=True)
class PrimaryChoice:
    ticker: str
    reason: PrimaryReason
    # Set when an existing primary hands over: both traded values go to the change row.
    switched_from: str | None = None
    previous_adtv: Decimal | None = None
    new_adtv: Decimal | None = None


def choose_primary(
    rules: UniverseRules, candidates: Sequence[ClassCandidate], current: str | None
) -> PrimaryChoice | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return _choice(candidates[0], PrimaryReason.ONLY_LISTING, current, candidates)
    traded = [c for c in candidates if c.adtv is not None]
    if not traded:
        first = min(candidates, key=lambda c: c.sec_order)
        return _choice(first, PrimaryReason.SEC_FIRST_LISTED, current, candidates)
    best = max(traded, key=lambda c: (c.adtv or Decimal(0), -c.sec_order))
    incumbent = next((c for c in traded if c.ticker == current), None)
    if incumbent is not None and best.ticker != incumbent.ticker:
        margin = Decimal(1) + rules.listings.primary_switch_margin
        if (best.adtv or Decimal(0)) <= (incumbent.adtv or Decimal(0)) * margin:
            best = incumbent
    return _choice(best, PrimaryReason.MOST_TRADED, current, candidates)


def _choice(
    chosen: ClassCandidate,
    reason: PrimaryReason,
    current: str | None,
    candidates: Sequence[ClassCandidate],
) -> PrimaryChoice:
    previous = next((c for c in candidates if c.ticker == current), None)
    if previous is None or previous.ticker == chosen.ticker:
        return PrimaryChoice(ticker=chosen.ticker, reason=reason)
    return PrimaryChoice(
        ticker=chosen.ticker,
        reason=reason,
        switched_from=previous.ticker,
        previous_adtv=previous.adtv,
        new_adtv=chosen.adtv,
    )
