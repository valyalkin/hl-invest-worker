"""Measures after the bars are in (worker-cli.md step 6, research R-209, R-210).

Listing measures for every listing with new bars, from the day after its last stored measure.
Company measures for every trading day that has a primary-listing measure but no company measure
yet, for the companies of those listings and any active company with no latest row; a company
waiting for its per-class share counts is skipped (analysis I1). Stored measures are never
recomputed. One transaction per listing and per company.
"""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from model.domain.market_target import MarketCompany
from model.rules.market_rules import MarketRules
from service.measures.company_measures import CompanyInputs, compute_company_measure
from service.measures.listing_measures import compute_listing_measures
from service.prices.prices_types import UnitOfWorkFactory

SHARES, DEBT, CASH = "shares_outstanding", "total_debt", "cash"
# A daily pass reads this much history before the first new day: the 52-week window plus room.
HISTORY_MARGIN = timedelta(days=400)


@dataclass
class MeasureResult:
    listing_rows: int = 0
    company_rows: int = 0
    companies_waiting: int = 0


class MeasureRunner:
    def __init__(
        self,
        rules: MarketRules,
        unit_of_work: UnitOfWorkFactory,
        now: Callable[[], datetime],
    ) -> None:
        self._rules = rules
        self._unit_of_work = unit_of_work
        self._now = now

    async def run(
        self, listing_ids: Collection[UUID], company_ids: Collection[UUID], calendar: Sequence[date]
    ) -> MeasureResult:
        result = MeasureResult()
        first_trading_day = min(
            (day for day in calendar if day >= self._rules.history_start), default=None
        )
        for listing_id in sorted(listing_ids):
            result.listing_rows += await self._listing(listing_id, first_trading_day)

        async with self._unit_of_work() as uow:
            candidates = set(company_ids) | await uow.market_targets.companies_without_latest()
            companies = await uow.market_targets.market_companies(candidates)
        for company in sorted(companies, key=lambda c: c.company_id):
            if company.waiting_for_class_counts:
                result.companies_waiting += 1
                continue
            result.company_rows += await self._company(company)
        return result

    async def _listing(self, listing_id: UUID, first_trading_day: date | None) -> int:
        async with self._unit_of_work() as uow:
            last = (await uow.measures.last_listing_measure([listing_id])).get(listing_id)
            first = (await uow.price_bars.first_dates([listing_id])).get(listing_id)
            if first is None:
                return 0
            since = None if last is None else last + timedelta(days=1)
            bars = await uow.price_bars.history(
                listing_id, None if since is None else since - HISTORY_MARGIN
            )
            splits = (await uow.corporate_actions.splits([listing_id])).get(listing_id, [])
            rows = compute_listing_measures(
                bars,
                splits,
                self._rules,
                # The stored history starts on the calendar's first day: the listing traded
                # before `history_start`, so its first bar is not its listing day.
                history_truncated=first_trading_day is not None and first <= first_trading_day,
                since=since,
                first_bar_date=first,
            )
            inserted = await uow.measures.insert_listing_measures(rows, self._now())
            await uow.commit()
        return inserted

    async def _company(self, company: MarketCompany) -> int:
        async with self._unit_of_work() as uow:
            last = await uow.measures.last_company_measure(company.company_id)
            days = await uow.measures.listing_measures(company.primary_listing_id, after=last)
            if not days:
                return 0
            facts = await uow.facts.stored_values(company.company_id)
            splits = await uow.corporate_actions.splits([company.primary_listing_id])
            inputs = CompanyInputs(
                company_id=company.company_id,
                primary_listing_id=company.primary_listing_id,
                scorecard=company.scorecard,
                shares=[f for f in facts if f.fact_key == SHARES],
                total_debt=[f for f in facts if f.fact_key == DEBT],
                cash=[f for f in facts if f.fact_key == CASH],
                splits=splits.get(company.primary_listing_id, []),
            )
            rows = [
                compute_company_measure(inputs, day.trade_date, day.close, self._rules)
                for day in days
            ]
            now = self._now()
            inserted = await uow.measures.insert_company_measures(rows, now)
            await uow.measures.upsert_latest(rows[-1], days[-1], now)
            await uow.commit()
        return inserted
