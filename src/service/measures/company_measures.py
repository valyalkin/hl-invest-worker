"""Company market capitalisation and enterprise value for one trading day (003 research R-210,
FR-008, FR-008a). Pure.

- market cap = shares (on the day's basis) x the primary listing's close, rounded half-even to
  cents. No share count filed by the day: no market cap.
- enterprise value = market cap + total debt - cash, from the latest annual facts filed on or
  before the day. Banks and insurers: NOT_MEANINGFUL. Any missing input: UNAVAILABLE with the
  reason, never computed as if it were zero. Leases, preferred equity and minority interests are
  not added in this feature.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from model.domain.corporate_action import Split
from model.domain.fact import StoredValue
from model.domain.market_measure import CompanyMeasure, EvReason, EvStatus
from model.rules.market_rules import MarketRules
from model.rules.universe_rules import Scorecard
from service.measures.listing_measures import CENT_PLACES, round_half_even
from service.measures.share_counts import single_class_shares

NOT_MEANINGFUL = {Scorecard.BANK: EvReason.BANK, Scorecard.INSURANCE: EvReason.INSURANCE}


class CompanyInputs(BaseModel):
    """Everything a company's daily measure reads besides the close: all versions, any date."""

    model_config = ConfigDict(frozen=True)

    company_id: UUID
    primary_listing_id: UUID
    scorecard: Scorecard
    shares: Sequence[StoredValue]
    total_debt: Sequence[StoredValue]
    cash: Sequence[StoredValue]
    # The primary listing's splits.
    splits: Sequence[Split]


def latest_annual(facts: Sequence[StoredValue], day: date) -> StoredValue | None:
    """The latest fiscal year among values filed on or before `day`; a restatement wins."""
    known = [fact for fact in facts if fact.filed_on <= day]
    return max(known, key=lambda f: (f.period.fiscal_year, f.filed_on), default=None)


def compute_company_measure(
    inputs: CompanyInputs, day: date, close: Decimal, rules: MarketRules
) -> CompanyMeasure:
    count = single_class_shares(inputs.shares, inputs.splits, day)
    market_cap = (
        None if count is None else round_half_even(Fraction(close) * count.shares, CENT_PLACES)
    )
    debt = latest_annual(inputs.total_debt, day)
    cash = latest_annual(inputs.cash, day)

    status, reason = _ev_status(inputs.scorecard, market_cap, debt, cash)
    enterprise_value = None
    if (
        status is EvStatus.VALUE
        and market_cap is not None
        and debt is not None
        and cash is not None
    ):
        enterprise_value = round_half_even(
            Fraction(market_cap) + Fraction(debt.value) - Fraction(cash.value), CENT_PLACES
        )

    return CompanyMeasure(
        company_id=inputs.company_id,
        trade_date=day,
        primary_listing_id=inputs.primary_listing_id,
        market_cap=market_cap,
        shares_as_of=None if count is None else count.as_of,
        shares_accessions=() if count is None else (count.accession,),
        enterprise_value=enterprise_value,
        ev_status=status,
        ev_reason=reason,
        total_debt=None if debt is None else debt.value,
        cash=None if cash is None else cash.value,
        debt_fiscal_year=None if debt is None else debt.period.fiscal_year,
        cash_fiscal_year=None if cash is None else cash.period.fiscal_year,
        rules_version=rules.versioned_name,
    )


def _ev_status(
    scorecard: Scorecard,
    market_cap: Decimal | None,
    debt: StoredValue | None,
    cash: StoredValue | None,
) -> tuple[EvStatus, EvReason | None]:
    if scorecard in NOT_MEANINGFUL:
        return EvStatus.NOT_MEANINGFUL, NOT_MEANINGFUL[scorecard]
    if market_cap is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_MARKET_CAP
    if debt is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_TOTAL_DEBT
    if cash is None:
        return EvStatus.UNAVAILABLE, EvReason.NO_CASH
    return EvStatus.VALUE, None
