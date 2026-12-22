"""Liquidity under universe-rules 2.0.0 (research R-214). Pure: no I/O, `today` passed in.

Measured on the company's most-traded listing. Not applied while no listing has a typical daily
traded value yet (fewer than `adtv_min_bars` bars). An active company below the threshold is kept
until it has been below on every run for `retain_period_months`.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from model.domain.company import CompanyStatus
from model.rules.universe_rules import UniverseRules
from service.universe.calendar import months_before


@dataclass(frozen=True)
class LiquidityPrior:
    status: CompanyStatus
    liquidity_below_since: date | None


@dataclass(frozen=True)
class Liquidity:
    applied: bool
    passes: bool
    below_since: date | None
    kept_below: bool
    measured: Decimal | None
    threshold: Decimal


def most_traded(adtvs: Iterable[Decimal | None]) -> Decimal | None:
    """The highest typical daily traded value among the company's listings, if any has one."""
    known = [value for value in adtvs if value is not None]
    return max(known) if known else None


def liquidity(
    rules: UniverseRules, adtv: Decimal | None, prior: LiquidityPrior | None, today: date
) -> Liquidity:
    threshold = rules.liquidity.admission_adtv_usd
    carried = prior.liquidity_below_since if prior is not None else None
    if adtv is None:
        return Liquidity(
            applied=False,
            passes=True,
            below_since=carried,
            kept_below=False,
            measured=None,
            threshold=threshold,
        )
    if adtv >= threshold:
        return Liquidity(
            applied=True,
            passes=True,
            below_since=None,
            kept_below=False,
            measured=adtv,
            threshold=threshold,
        )
    if prior is None or prior.status is CompanyStatus.INACTIVE:
        return Liquidity(
            applied=True,
            passes=False,
            below_since=None,
            kept_below=False,
            measured=adtv,
            threshold=threshold,
        )
    below_since = carried or today
    passes = below_since > months_before(today, rules.liquidity.retain_period_months)
    return Liquidity(
        applied=True,
        passes=passes,
        below_since=below_since,
        kept_below=passes,
        measured=adtv,
        threshold=threshold,
    )
