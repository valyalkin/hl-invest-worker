"""`prices-daily` (003 contracts/worker-cli.md steps 1-8).

1. No key in live mode: `NO_PROVIDER_KEY`, no request, exit 0 (FR-026).
2. Budget from `/api/user`: every request is charged to it first (R-204, FR-027).
3. Calendar from the reference symbol when `trading_days` is empty (R-208).
4. Daily bulk for the trailing correction window and the missed days (R-204, R-206).
5. Backfill of listings whose history is not loaded, biggest companies first.
6. Measures (R-209, R-210).
7. Coverage of every covered listing, replaced each run (T107, R-208). Not counted as
   written: it is a fresh picture, not new data.
8. `BudgetReached` ends the fetching cleanly: finished units are committed, measures still run,
   and the run records `BUDGET_REACHED`; the next run continues where this one stopped.
"""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from client.eodhd.call_budget import BudgetReached, CallBudget, allowed_from
from client.eodhd.eodhd_client import EodhdClient
from client.eodhd.errors import NoProviderKey
from config.eodhd import EodhdSettings
from model.domain.job_run import OutcomeDetail, RunCounts
from model.rules.market_rules import MarketRules
from service.measures.measure_runner import MeasureRunner
from service.prices.backfill_loader import BackfillLoader
from service.prices.bar_writer import WriteResult
from service.prices.bulk_loader import BulkLoader
from service.prices.calendar import plan_bulk_dates
from service.prices.coverage import compute as compute_coverage
from service.prices.prices_types import UnitOfWorkFactory

log = logging.getLogger(__name__)

JOB = "prices-daily"

type ClientFactory = Callable[[CallBudget], EodhdClient]


def utc_now() -> datetime:
    return datetime.now(UTC)


def last_session(now: datetime) -> date:
    """The latest US session whose bulk file can exist: yesterday in UTC (the job runs at 01:30
    UTC, after the US close)."""
    return now.date() - timedelta(days=1)


class PricesJob:
    def __init__(
        self,
        rules: MarketRules,
        settings: EodhdSettings,
        client_factory: ClientFactory,
        unit_of_work: UnitOfWorkFactory,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._rules = rules
        self._settings = settings
        self._client_factory = client_factory
        self._unit_of_work = unit_of_work
        self._now = now

    @property
    def rule_set_version(self) -> str:
        return self._rules.versioned_name

    async def __call__(self) -> RunCounts:
        try:
            # The run's real allowance is set from /api/user, which costs nothing.
            client = self._client_factory(CallBudget(1))
        except NoProviderKey:
            log.warning("prices_no_provider_key", extra={"fields": {"job": JOB}})
            return RunCounts(provider_calls=0, outcome_detail=OutcomeDetail.NO_PROVIDER_KEY)
        try:
            return await self._run(client)
        finally:
            await client.aclose()

    async def _run(self, client: EodhdClient) -> RunCounts:
        user = await client.user()
        allowed = allowed_from(
            user, self._settings.eodhd_call_reserve, self._settings.eodhd_daily_call_budget
        )
        budget = CallBudget(allowed)
        client.use_budget(budget)
        log.info(
            "eodhd_budget",
            extra={
                "fields": {
                    "remaining": user.daily_rate_limit - user.api_requests,
                    "allowed": allowed,
                }
            },
        )
        through = last_session(self._now())
        bars = WriteResult()
        backfilled: set[UUID] = set()
        bulk_latest: date | None = None
        detail: OutcomeDetail | None = None
        bulk = BulkLoader(client, self._rules, self._unit_of_work, self._now)
        backfill = BackfillLoader(client, self._rules, self._unit_of_work, self._now)

        try:
            async with self._unit_of_work() as uow:
                calendar = await uow.trading_days.all_days()
                listings = await uow.market_targets.price_listings()
            if not calendar:
                calendar = await backfill.load_calendar(through)

            plan = plan_bulk_dates(calendar, through, self._rules) if calendar else None
            loaded = [item for item in listings if item.history_loaded_at is not None]
            if plan is not None and plan.overflow:
                # Cheaper to reload each listing (3 calls) than more than 20 bulk days (R-204).
                async with self._unit_of_work() as uow:
                    await uow.market_targets.mark_history_loading([i.listing_id for i in loaded])
                    await uow.commit()
                calendar = await backfill.load_calendar(through)
                listings = [i.model_copy(update={"history_loaded_at": None}) for i in listings]
                loaded = []
            elif plan is not None and loaded:
                for day in plan.dates:
                    day_result = await bulk.load_day(
                        day, new=day in plan.new_dates, listings=loaded
                    )
                    if day_result.trading_day:
                        bulk_latest = day
                        calendar = sorted({*calendar, day})
                    bars.add(day_result.bars)

            for item in listings:
                if item.history_loaded_at is None:
                    bars.add(await backfill.load_listing(item, through))
                    backfilled.add(item.listing_id)
        except BudgetReached as exc:
            detail = OutcomeDetail.BUDGET_REACHED
            log.warning("prices_budget_reached", extra={"fields": {"reason": exc.safe_message}})

        affected = bars.listings | backfilled
        async with self._unit_of_work() as uow:
            listings = await uow.market_targets.price_listings()
        companies = {item.company_id for item in listings if item.listing_id in affected}
        measures = await MeasureRunner(self._rules, self._unit_of_work, self._now).run(
            affected, companies, calendar
        )

        coverage_rows = await self._coverage(calendar)

        if (
            detail is None
            and not backfilled
            and budget.spent > self._settings.eodhd_daily_call_budget / 2
        ):
            detail = OutcomeDetail.OVER_HALF_BUDGET
        log.info(
            "prices_daily_summary",
            extra={
                "fields": {
                    "barsFetched": bars.received,
                    "barsRejected": bars.rejected,
                    "barsWritten": bars.inserted,
                    "barsCorrected": bars.corrected,
                    "barsVolumeSettled": bars.volume_settled,
                    "listingsRechecked": bars.rechecked,
                    "listingsBackfilled": len(backfilled),
                    "listingMeasures": measures.listing_rows,
                    "companyMeasures": measures.company_rows,
                    "companiesWaitingForClassCounts": measures.companies_waiting,
                    "coverageRows": coverage_rows,
                    "bulkLatestDate": None if bulk_latest is None else bulk_latest.isoformat(),
                    "providerCalls": budget.spent,
                    "rulesVersion": self.rule_set_version,
                }
            },
        )
        return RunCounts(
            fetched=bars.received,
            rejected=bars.rejected,
            written=bars.written + measures.listing_rows + measures.company_rows,
            provider_calls=budget.spent,
            outcome_detail=detail,
        )

    async def _coverage(self, calendar: list[date]) -> int:
        now = self._now()
        days = sorted(calendar)
        async with self._unit_of_work() as uow:
            inputs = await uow.price_coverage.inputs(now)
            rows = [compute_coverage(item, days, now.date()) for item in inputs]
            written = await uow.price_coverage.replace(rows, now)
            await uow.commit()
        return written
