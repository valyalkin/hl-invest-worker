"""The review list of a universe run (FR-014, research R-214). Pure.

One row per change worth a look: admitted, not admitted (only when size or liquidity was the one
rule a newcomer failed), kept below a threshold, dropped, reactivated, primary class changed.
Never-admitted companies appear only here, never in `companies`.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from model.domain.company import Company, CompanyStatus, InactiveReason, PublicFloat
from model.domain.universe_change import ChangeKind, ChangeRule, UniverseChange
from model.rules.universe_rules import UniverseRules
from service.universe.membership import MarketChecks, Verdict


@dataclass(frozen=True)
class _Measured:
    rule: str
    value: Decimal | None
    threshold: Decimal | None


def _size(
    rules: UniverseRules, market: MarketChecks, public_float: PublicFloat | None, *, newcomer: bool
) -> _Measured:
    if market.size is not None:
        return _Measured(ChangeRule.SIZE_MARKET_CAP, market.size.measured, market.size.threshold)
    threshold = rules.size.admission_usd if newcomer else rules.size.public_float.retain_usd
    return _Measured(
        ChangeRule.SIZE_PUBLIC_FLOAT, public_float.amount if public_float else None, threshold
    )


def _liquidity(market: MarketChecks) -> _Measured:
    liquidity = market.liquidity
    return _Measured(
        ChangeRule.LIQUIDITY,
        liquidity.measured if liquidity else None,
        liquidity.threshold if liquidity else None,
    )


def _why(
    rules: UniverseRules,
    reason: InactiveReason | None,
    market: MarketChecks,
    public_float: PublicFloat | None,
    *,
    newcomer: bool,
) -> _Measured | None:
    if reason is InactiveReason.BELOW_SIZE_THRESHOLD:
        return _size(rules, market, public_float, newcomer=newcomer)
    if reason is InactiveReason.BELOW_LIQUIDITY_THRESHOLD:
        return _liquidity(market)
    if reason is not None:
        return _Measured(reason.value, None, None)
    return None


def not_admitted(
    rules: UniverseRules,
    *,
    cik: int,
    name: str,
    verdict: Verdict,
    market: MarketChecks,
    public_float: PublicFloat | None,
) -> UniverseChange | None:
    """A newcomer that failed only size or liquidity; None for any other refusal."""
    if verdict.admitted or verdict.other_reason is not None:
        return None
    why = _why(rules, verdict.reason, market, public_float, newcomer=True)
    if why is None or verdict.reason not in {
        InactiveReason.BELOW_SIZE_THRESHOLD,
        InactiveReason.BELOW_LIQUIDITY_THRESHOLD,
    }:
        return None
    return UniverseChange(
        cik=cik,
        name=name,
        kind=ChangeKind.NOT_ADMITTED,
        rule=why.rule,
        measured_value=why.value,
        threshold=why.threshold,
    )


def company_changes(
    rules: UniverseRules,
    *,
    company_id: UUID,
    current: Company | None,
    company: Company,
    verdict: Verdict,
    market: MarketChecks,
) -> list[UniverseChange]:
    """The rows for a company that has (or now gets) a `companies` row."""

    def row(
        kind: ChangeKind, why: _Measured | None = None, since: date | None = None
    ) -> UniverseChange:
        return UniverseChange(
            cik=company.cik,
            name=company.name,
            kind=kind,
            company_id=company_id,
            rule=why.rule if why else None,
            measured_value=why.value if why else None,
            threshold=why.threshold if why else None,
            below_since=since,
        )

    active = company.status is CompanyStatus.ACTIVE
    if current is None:
        size = _size(rules, market, company.public_float, newcomer=True)
        return [row(ChangeKind.ADMITTED, size)] if active else []
    if current.status is CompanyStatus.INACTIVE:
        return [row(ChangeKind.REACTIVATED)] if active else []
    if not active:
        why = _why(rules, company.inactive_reason, market, company.public_float, newcomer=False)
        since = (
            verdict.size_below_since
            if company.inactive_reason is InactiveReason.BELOW_SIZE_THRESHOLD
            else verdict.liquidity_below_since
            if company.inactive_reason is InactiveReason.BELOW_LIQUIDITY_THRESHOLD
            else None
        )
        return [row(ChangeKind.DROPPED, why, since)]
    rows: list[UniverseChange] = []
    if market.size is not None and market.size.kept_below:
        rows.append(
            row(
                ChangeKind.KEPT_BELOW_SIZE,
                _size(rules, market, company.public_float, newcomer=False),
                market.size.below_since,
            )
        )
    if market.liquidity is not None and market.liquidity.kept_below:
        rows.append(
            row(ChangeKind.KEPT_BELOW_LIQUIDITY, _liquidity(market), market.liquidity.below_since)
        )
    return rows


def primary_changed(
    company: Company,
    company_id: UUID,
    *,
    previous_adtv: Decimal | None,
    new_adtv: Decimal | None,
) -> UniverseChange:
    return UniverseChange(
        cik=company.cik,
        name=company.name,
        kind=ChangeKind.PRIMARY_CHANGED,
        company_id=company_id,
        rule=ChangeRule.PRIMARY_MOST_TRADED,
        measured_value=new_adtv,
        threshold=previous_adtv,
    )
