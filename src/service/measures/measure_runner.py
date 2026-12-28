"""Measures after the bars are in (worker-cli.md step 6, research R-209, R-210).

Listing measures for every listing with new bars, from the day after its last stored measure.
Company measures for every trading day that has a primary-listing measure but no company measure
yet, for the companies of those listings and any active company with no latest row; a company
waiting for its per-class share counts is skipped (analysis I1). Stored measures are never
recomputed. One transaction per listing and per company.
"""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from model.domain.class_share import ClassCount
from model.domain.corporate_action import Split
from model.domain.market_target import MarketCompany
from model.rules.market_rules import ClassConversion, MarketRules
from repository.database.unit_of_work import UnitOfWork
from service.measures.company_measures import CompanyInputs, compute_company_measure
from service.measures.listing_measures import compute_listing_measures
from service.prices.prices_types import UnitOfWorkFactory

SHARES, DEBT, CASH = "shares_outstanding", "total_debt", "cash"
# A daily pass reads this much history before the first new day: the 52-week window plus room.
HISTORY_MARGIN = timedelta(days=400)


@dataclass
class _Classes:
    """A multi-class company's per-class inputs (US2)."""

    counts: list[ClassCount] = field(default_factory=list)
    splits: dict[str, Sequence[Split]] = field(default_factory=dict)
    closes: dict[date, dict[str, Decimal]] = field(default_factory=dict)
    conversions: list[ClassConversion] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)
    non_class_tickers: list[str] = field(default_factory=list)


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
        self._debt_free = {entry.cik: entry.since_fiscal_year for entry in rules.debt_free}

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
            # A version wrong in scale is never a value (003 T117).
            facts = [f for f in await uow.facts.stored_values(company.company_id) if not f.excluded]
            splits = await uow.corporate_actions.splits([company.primary_listing_id])
            classes = (
                await self._classes(uow, company, last)
                if company.needs_class_counts
                else _Classes()
            )
            inputs = CompanyInputs(
                company_id=company.company_id,
                primary_listing_id=company.primary_listing_id,
                scorecard=company.scorecard,
                shares=[f for f in facts if f.fact_key == SHARES],
                total_debt=[f for f in facts if f.fact_key == DEBT],
                cash=[f for f in facts if f.fact_key == CASH],
                splits=splits.get(company.primary_listing_id, []),
                class_counts=classes.counts,
                class_splits=classes.splits,
                conversions=classes.conversions,
                exclusions=classes.exclusions,
                non_class_tickers=classes.non_class_tickers,
                debt_free_since=self._debt_free.get(company.cik),
            )
            rows = [
                compute_company_measure(
                    inputs,
                    day.trade_date,
                    day.close,
                    self._rules,
                    classes.closes.get(day.trade_date),
                )
                for day in days
            ]
            now = self._now()
            inserted = await uow.measures.insert_company_measures(rows, now)
            await uow.measures.upsert_latest(rows[-1], days[-1], now)
            await uow.commit()
        return inserted

    async def _classes(
        self, uow: UnitOfWork, company: MarketCompany, last: date | None
    ) -> _Classes:
        live = await uow.market_targets.live_listings(company.company_id)
        split_map = await uow.corporate_actions.splits([listing_id for listing_id, _ in live])
        closes: dict[date, dict[str, Decimal]] = {}
        for listing_id, ticker in live:
            for measure in await uow.measures.listing_measures(listing_id, after=last):
                closes.setdefault(measure.trade_date, {})[ticker] = measure.close
        return _Classes(
            counts=await uow.class_shares.counts(company.company_id),
            splits={ticker: split_map.get(listing_id, []) for listing_id, ticker in live},
            closes=closes,
            conversions=[c for c in self._rules.class_conversions if c.cik == company.cik],
            exclusions=[
                e.member for e in self._rules.unlisted_class_exclusions if e.cik == company.cik
            ],
            non_class_tickers=[
                n.ticker for n in self._rules.non_class_listings if n.cik == company.cik
            ],
        )
