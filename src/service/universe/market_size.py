"""Size under universe-rules 2.0.0 (research R-214). Pure: no I/O, `today` passed in.

A company is sized on its latest market cap when that is recent enough, else on 002's public-float
rule. On market cap, an active company below the retain threshold is kept until it has been below
on every run for `retain_period_months`; one run at or above resets the clock.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from model.domain.company import CompanyStatus
from model.rules.universe_rules import SizeMeasure, UniverseRules
from service.universe.calendar import months_before


@dataclass(frozen=True)
class LatestMarketCap:
    """The company's `company_market_latest` value and how many trading days old it is."""

    value: Decimal
    trade_date: date
    trading_days_old: int


@dataclass(frozen=True)
class SizePrior:
    status: CompanyStatus
    size_below_since: date | None


@dataclass(frozen=True)
class MarketCapSize:
    passes: bool
    below_since: date | None
    # Active, below the retain threshold, and still inside the retain period.
    kept_below: bool
    measured: Decimal
    threshold: Decimal


def size_measure(rules: UniverseRules, latest: LatestMarketCap | None) -> SizeMeasure:
    """The first measure in `measure_preference` the company has."""
    for measure in rules.size.measure_preference:
        if measure is SizeMeasure.PUBLIC_FLOAT:
            return measure
        if (
            latest is not None
            and latest.trading_days_old <= rules.size.market_cap.max_measure_age_trading_days
        ):
            return measure
    return SizeMeasure.PUBLIC_FLOAT


def by_market_cap(
    rules: UniverseRules, market_cap: Decimal, prior: SizePrior | None, today: date
) -> MarketCapSize:
    size = rules.size
    if prior is None or prior.status is CompanyStatus.INACTIVE:
        threshold = size.admission_usd
        return MarketCapSize(
            passes=market_cap >= threshold,
            below_since=None,
            kept_below=False,
            measured=market_cap,
            threshold=threshold,
        )
    threshold = size.market_cap.retain_usd
    if market_cap >= threshold:
        return MarketCapSize(
            passes=True,
            below_since=None,
            kept_below=False,
            measured=market_cap,
            threshold=threshold,
        )
    below_since = prior.size_below_since or today
    passes = below_since > months_before(today, size.market_cap.retain_period_months)
    return MarketCapSize(
        passes=passes,
        below_since=below_since,
        kept_below=passes,
        measured=market_cap,
        threshold=threshold,
    )
