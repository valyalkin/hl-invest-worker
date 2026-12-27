"""`universe-refresh` (002 contracts/worker-cli.md steps 1-6, research R-101..R-107; 003
worker-cli.md "universe-refresh changes", research R-205, R-213, R-214).

tickers file + 8 public-float frames (+ 8 shares-outstanding frames) -> size candidates (plus
every active company) -> `submissions` per candidate, concurrently through the rate-limited client
-> membership, classification, listings, primary class and the review list -> one transaction per
company. A company whose fetch fails is skipped and counted; the run fails when more than
`fetch_failure_share` of the candidates fail, or on the SEC's second rate-limit block.

With the price provider (universe-rules 2.0.0): its symbol list decides which tickers are common
share classes, one bulk day gives the closes for newcomers' market-cap estimates, and each
newcomer that passes every other rule gets 90 days of bars to measure its traded value. Without a
key, or once the call budget is spent, the rest of the run uses 002's rules: size on the public
float, no liquidity rule, one listing per company.
"""

import asyncio
import logging
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from client.edgar.edgar_client import recent_frame_quarters
from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import (
    CompanyFacts,
    FilingIndex,
    Frame,
    Submissions,
    TickerRow,
    TickersFile,
)
from client.eodhd.call_budget import BudgetReached, CallBudget, allowed_from
from client.eodhd.eodhd_client import EodhdClient
from client.eodhd.errors import EodhdUnavailable, NoProviderKey
from config.eodhd import EodhdSettings
from error.exceptions import SystemException
from model.domain.company import Company, CompanyStatus, PublicFloat
from model.domain.job_run import OutcomeDetail, RunCounts
from model.domain.listing import Listing, LiveListing, PrimaryTicker
from model.domain.universe_change import UniverseChange
from model.rules.market_rules import MarketRules
from model.rules.universe_rules import Mic, SizeMeasure, UniverseRules
from repository.database.unit_of_work import UnitOfWork
from service.job_run.task_group import run_all
from service.universe.classification import classify
from service.universe.cover_estimate import cover_estimates
from service.universe.liquidity import Liquidity, LiquidityPrior, liquidity, most_traded
from service.universe.listing_classes import (
    AddListing,
    ChangeListing,
    CurrentListing,
    DelistListing,
    ListingPlan,
    RemoveListing,
    plan_listings,
    sec_tickers,
)
from service.universe.listings_reconciler import (
    Create,
    Delist,
    Update,
    primary_ticker,
    reconcile,
)
from service.universe.market_size import (
    LatestMarketCap,
    MarketCapSize,
    SizePrior,
    by_market_cap,
    size_measure,
)
from service.universe.membership import (
    MarketChecks,
    PriorState,
    Verdict,
    evaluate,
    latest_floats,
)
from service.universe.primary_rule import ClassCandidate, choose_primary
from service.universe.review_list import company_changes, not_admitted, primary_changed

log = logging.getLogger(__name__)

JOB = "universe-refresh"
CENTS = Decimal("0.01")

type CompanyRows = list[tuple[int, TickerRow]]


class Edgar(Protocol):
    async def tickers(self) -> TickersFile: ...
    async def public_float_frame(self, year: int, quarter: int) -> Frame | None: ...
    async def shares_outstanding_frame(self, year: int, quarter: int) -> Frame | None: ...
    async def submissions(self, cik: int) -> Submissions | None: ...
    async def companyfacts(self, cik: int) -> CompanyFacts | None: ...
    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None: ...
    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None: ...
    async def aclose(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...


type EodhdFactory = Callable[[CallBudget], EodhdClient]


class Outcome(StrEnum):
    ADDED = "added"
    CHANGED = "changed"
    INACTIVATED = "inactivated"
    REACTIVATED = "reactivated"
    UNCHANGED = "unchanged"
    NOT_ADMITTED = "notAdmitted"


WRITTEN = {Outcome.ADDED, Outcome.CHANGED, Outcome.INACTIVATED, Outcome.REACTIVATED}


@dataclass(frozen=True)
class _Snapshot:
    """What the run starts from: the SEC lists and the tables."""

    rows_by_cik: dict[int, CompanyRows]
    listed: set[int]
    floats: dict[int, PublicFloat]
    shares: dict[int, Decimal]
    companies: dict[int, Company]
    live: dict[UUID, list[LiveListing]]
    primaries: dict[UUID, Listing]
    market_caps: dict[UUID, tuple[Decimal, date, int]]
    run_id: UUID | None
    # Class tickers on each company's latest read 10-K cover page (non-class tickers, T117).
    cover_symbols: dict[UUID, frozenset[str]] = field(default_factory=dict)
    # The bulk day the run reads closes from: the last trading day before the run's day.
    bulk_day: date | None = None


@dataclass
class _Provider:
    """The price provider's part of the run. `types` None: 002's rules (no key, or no budget)."""

    client: EodhdClient | None = None
    # The client to close at the end, whether or not it may still call.
    opened: EodhdClient | None = None
    budget: CallBudget | None = None
    types: dict[str, str] | None = None
    closes: dict[str, Decimal] = field(default_factory=dict)
    # Newcomers sized from their cover page: shares per class only (cover_estimate, T117).
    cover_estimates: dict[int, Decimal] = field(default_factory=dict)
    detail: OutcomeDetail | None = None

    def stop(self, detail: OutcomeDetail) -> None:
        self.detail = detail
        self.client = None  # no more calls this run


def utc_today() -> date:
    return datetime.now(UTC).date()


class UniverseJob:
    def __init__(
        self,
        rules: UniverseRules,
        edgar: Edgar,
        unit_of_work: UnitOfWorkFactory,
        fetch_failure_share: Decimal,
        today: Callable[[], date] = utc_today,
        *,
        market_rules: MarketRules | None = None,
        eodhd: EodhdFactory | None = None,
        eodhd_settings: EodhdSettings | None = None,
    ) -> None:
        self._rules = rules
        self._edgar = edgar
        self._unit_of_work = unit_of_work
        self._fetch_failure_share = fetch_failure_share
        self._today = today
        self._market_rules = market_rules
        self._eodhd = eodhd
        self._eodhd_settings = eodhd_settings
        self._write_lock = asyncio.Lock()

    @property
    def rule_set_version(self) -> str:
        return self._rules.rule_set_version

    async def __call__(self) -> RunCounts:
        provider = _Provider()
        try:
            return await self._run(self._today(), provider)
        finally:
            await self._edgar.aclose()
            if provider.opened is not None:
                await provider.opened.aclose()

    async def _run(self, today: date, provider: _Provider) -> RunCounts:
        snapshot = await self._snapshot(today)
        await self._open_provider(provider, snapshot, today)
        provider.cover_estimates = await cover_estimates(
            self._edgar, self._cover_targets(snapshot, provider), provider.closes
        )
        candidates = self._candidates(snapshot, provider)
        outcomes: Counter[Outcome] = Counter()
        refused: list[UniverseChange] = []
        size_unknown = 0
        rejected = 0

        async def one(cik: int) -> None:
            nonlocal size_unknown, rejected
            try:
                outcome, unknown, change = await self._evaluate(cik, snapshot, provider, today)
            except EdgarUnavailable as exc:
                rejected += 1
                log.warning(
                    "company_fetch_failed",
                    extra={"fields": {"job": JOB, "cik": cik, "reason": exc.safe_message}},
                )
                return
            outcomes[outcome] += 1
            size_unknown += unknown
            if change is not None:
                refused.append(change)

        await run_all(one(cik) for cik in candidates)

        if candidates and Decimal(rejected) / len(candidates) > self._fetch_failure_share:
            reason = f"{rejected} of {len(candidates)} companies could not be fetched"
            raise SystemException(reason, {"rejected": rejected, "candidates": len(candidates)})
        if refused and snapshot.run_id is not None:
            async with self._unit_of_work() as uow:
                await uow.universe_changes.insert(
                    snapshot.run_id, sorted(refused, key=lambda c: c.cik)
                )
                await uow.commit()
        calls = provider.budget.spent if provider.budget is not None else 0
        log.info(
            "universe_summary",
            extra={
                "fields": {
                    "evaluated": outcomes.total(),
                    **{outcome.value: outcomes[outcome] for outcome in Outcome},
                    "sizeUnknown": size_unknown,
                    "providerCalls": calls,
                    "marketRules": provider.types is not None,
                    "rulesVersion": self.rule_set_version,
                }
            },
        )
        return RunCounts(
            fetched=outcomes.total(),
            rejected=rejected,
            written=sum(outcomes[o] for o in WRITTEN),
            provider_calls=calls if self._eodhd is not None else None,
            outcome_detail=provider.detail,
        )

    # ------------------------------------------------------------------------------ snapshot

    async def _snapshot(self, today: date) -> _Snapshot:
        rows_by_cik: dict[int, CompanyRows] = defaultdict(list)
        rows = (await self._edgar.tickers()).rows()
        for position, row in enumerate(rows):
            rows_by_cik[row.cik].append((position, row))
        for offset, override in enumerate(self._rules.listing_overrides):
            if override.cik not in rows_by_cik:  # the SEC's own row wins once it is back
                row = TickerRow(
                    cik=override.cik,
                    name=override.name,
                    ticker=override.ticker,
                    exchange=override.exchange,
                )
                rows_by_cik[override.cik].append((len(rows) + offset, row))
        listed = {
            cik
            for cik, rows in rows_by_cik.items()
            if primary_ticker(self._rules, rows) is not None
        }
        quarters = recent_frame_quarters(today, self._rules.public_float_lookback_quarters)
        frames = [await self._edgar.public_float_frame(year, quarter) for year, quarter in quarters]
        floats = latest_floats([f for f in frames if f is not None], listed)
        shares = await self._latest_shares(today, listed)
        async with self._unit_of_work() as uow:
            companies = await uow.companies.all_by_cik()
            live = await uow.listings.live_by_company()
            primaries = await uow.listings.primary_by_company()
            market_caps = await uow.measures.latest_market_caps(today)
            run_id = await uow.job_runs.running_id(JOB)
            cover_symbols = await uow.class_shares.latest_cover_symbols()
            last_trading_day = await uow.trading_days.latest_before(today)
        return _Snapshot(
            dict(rows_by_cik),
            listed,
            floats,
            shares,
            companies,
            live,
            primaries,
            market_caps,
            run_id,
            cover_symbols,
            bulk_day=last_trading_day,
        )

    async def _latest_shares(self, today: date, listed: set[int]) -> dict[int, Decimal]:
        """Each listed CIK's latest non-dimensional shares outstanding, newest quarter first."""
        if self._eodhd is None:
            return {}
        quarters = recent_frame_quarters(today, self._rules.size.candidate_shares_frames_quarters)
        shares: dict[int, Decimal] = {}
        for year, quarter in quarters:
            frame = await self._edgar.shares_outstanding_frame(year, quarter)
            for row in frame.floats() if frame is not None else []:
                if row.cik in listed:
                    shares.setdefault(row.cik, row.val)
        return shares

    async def _open_provider(self, provider: _Provider, snapshot: _Snapshot, today: date) -> None:
        if self._eodhd is None or self._eodhd_settings is None:
            return
        try:
            client = self._eodhd(CallBudget(1))
        except NoProviderKey:
            log.warning("universe_no_provider_key", extra={"fields": {"job": JOB}})
            provider.detail = OutcomeDetail.NO_PROVIDER_KEY
            return
        provider.opened = client
        settings = self._eodhd_settings
        user = await client.user()
        budget = CallBudget(
            allowed_from(user, settings.eodhd_call_reserve, settings.eodhd_daily_call_budget)
        )
        client.use_budget(budget)
        provider.client, provider.budget = client, budget
        try:
            symbols = await client.symbol_list()
            provider.types = {row.code: row.type for row in symbols}
            if snapshot.shares:
                bars = await client.bulk_day(snapshot.bulk_day or previous_weekday(today))
                provider.closes = {bar.code: bar.close for bar in bars}
        except BudgetReached as exc:
            log.warning("universe_budget_reached", extra={"fields": {"reason": exc.safe_message}})
            provider.stop(OutcomeDetail.BUDGET_REACHED)

    # ---------------------------------------------------------------------------- candidates

    def _estimate(self, cik: int, snapshot: _Snapshot, provider: _Provider) -> Decimal | None:
        """A newcomer's market cap: shares outstanding x the close of its first SEC ticker the
        bulk day has (R-214)."""
        shares = snapshot.shares.get(cik)
        if shares is None:
            return provider.cover_estimates.get(cik)
        if not provider.closes:
            return None
        for ticker in sec_tickers(self._rules, snapshot.rows_by_cik.get(cik, [])):
            close = provider.closes.get(ticker.ticker)
            if close is not None:
                return (shares * close).quantize(CENTS)
        return None

    def _cover_targets(self, snapshot: _Snapshot, provider: _Provider) -> list[int]:
        """Listed CIKs, not active, without a shares-frame row, with two or more common tickers
        the provider prices: the companies that report their shares per class only."""
        if provider.types is None or not provider.closes:
            return []
        active = {c.cik for c in snapshot.companies.values() if c.status is CompanyStatus.ACTIVE}
        common_types = self._rules.listings.security_types
        targets = []
        for cik in sorted(snapshot.listed - active - set(snapshot.shares)):
            priced = [
                t
                for t in sec_tickers(self._rules, snapshot.rows_by_cik.get(cik, []))
                if provider.types.get(t.ticker) in common_types and t.ticker in provider.closes
            ]
            if len(priced) >= 2:
                targets.append(cik)
        return targets

    def _candidates(self, snapshot: _Snapshot, provider: _Provider) -> list[int]:
        admission = self._rules.size.admission_usd
        large = {cik for cik, value in snapshot.floats.items() if value.amount >= admission}
        active = {c.cik for c in snapshot.companies.values() if c.status is CompanyStatus.ACTIVE}
        estimated = {
            cik
            for cik in set(snapshot.shares) | set(provider.cover_estimates)
            if cik not in active
            and (estimate := self._estimate(cik, snapshot, provider)) is not None
            and estimate >= admission
        }
        return sorted(large | active | estimated)

    # ---------------------------------------------------------------------------- evaluation

    def _size(
        self, cik: int, current: Company | None, snapshot: _Snapshot, provider: _Provider
    ) -> MarketCapSize | None:
        """On market cap when the company has a recent one (or, for a newcomer or an inactive
        company, an estimate); None: on the public float."""
        if provider.types is None:
            return None
        prior = (
            SizePrior(status=current.status, size_below_since=current.size_below_since)
            if current is not None
            else None
        )
        today = self._today()
        latest = snapshot.market_caps.get(current.id) if current and current.id else None
        if latest is not None:
            value, day, age = latest
            measure = size_measure(self._rules, LatestMarketCap(value, day, age))
            if measure is SizeMeasure.MARKET_CAP:
                return by_market_cap(self._rules, value, prior, today)
        if current is None or current.status is CompanyStatus.INACTIVE:
            estimate = self._estimate(cik, snapshot, provider)
            if estimate is not None:
                return by_market_cap(self._rules, estimate, prior, today)
        return None

    async def _liquidity(
        self,
        cik: int,
        current: Company | None,
        snapshot: _Snapshot,
        provider: _Provider,
        *,
        measure_newcomer: bool,
    ) -> Liquidity | None:
        if provider.types is None:
            return None
        prior = (
            LiquidityPrior(current.status, current.liquidity_below_since)
            if current is not None
            else None
        )
        live = snapshot.live.get(current.id, []) if current and current.id else []
        adtv = most_traded(listing.adtv for listing in live)
        if adtv is None and measure_newcomer:
            adtv = await self._newcomer_adtv(cik, snapshot, provider)
        return liquidity(self._rules, adtv, prior, self._today())

    async def _newcomer_adtv(
        self, cik: int, snapshot: _Snapshot, provider: _Provider
    ) -> Decimal | None:
        """90 days of bars of the newcomer's first common ticker (1 call): the median close x
        volume of the last 63, with at least 21 (R-214)."""
        client, rules = provider.client, self._market_rules
        if client is None or rules is None or provider.types is None:
            return None
        common = [
            t
            for t in sec_tickers(self._rules, snapshot.rows_by_cik.get(cik, []))
            if provider.types.get(t.ticker) in self._rules.listings.security_types
        ]
        if not common:
            return None
        today = self._today()
        since = today - timedelta(days=self._rules.liquidity.candidate_history_days)
        try:
            bars = await client.eod(f"{common[0].ticker}.US", since, today)
        except BudgetReached as exc:
            log.warning("universe_budget_reached", extra={"fields": {"reason": exc.safe_message}})
            provider.stop(OutcomeDetail.BUDGET_REACHED)
            return None
        except EodhdUnavailable as exc:
            log.warning(
                "newcomer_bars_failed",
                extra={"fields": {"cik": cik, "reason": exc.safe_message}},
            )
            return None
        traded = [bar.close * bar.volume for bar in bars][-rules.adtv_window_trading_days :]
        if len(traded) < rules.adtv_min_bars:
            return None
        return Decimal(statistics.median(traded)).quantize(CENTS)

    async def _evaluate(
        self, cik: int, snapshot: _Snapshot, provider: _Provider, today: date
    ) -> tuple[Outcome, bool, UniverseChange | None]:
        listed = cik in snapshot.listed
        filed = await self._edgar.submissions(cik) if listed else None
        current = snapshot.companies.get(cik)
        public_float = snapshot.floats.get(cik)
        prior = _prior(current)
        size = self._size(cik, current, snapshot, provider)

        def judge(market: MarketChecks) -> Verdict:
            return evaluate(
                self._rules,
                listed=listed,
                public_float=public_float,
                submissions=filed,
                prior=prior,
                today=today,
                market=market,
            )

        verdict = judge(MarketChecks(size=size))
        # Bars for a newcomer's traded value only when every other rule passes (R-214).
        measure_newcomer = verdict.admitted and (
            current is None or current.status is CompanyStatus.INACTIVE
        )
        market = MarketChecks(
            size=size,
            liquidity=await self._liquidity(
                cik, current, snapshot, provider, measure_newcomer=measure_newcomer
            ),
        )
        verdict = judge(market)
        if current is None and not verdict.admitted:
            name = filed.name if filed else str(cik)
            refused = not_admitted(
                self._rules,
                cik=cik,
                name=name,
                verdict=verdict,
                market=market,
                public_float=public_float,
            )
            return Outcome.NOT_ADMITTED, False, refused
        company = self._company(
            cik,
            current=current,
            filed=filed,
            public_float=public_float,
            verdict=verdict,
            today=today,
        )
        rows = snapshot.rows_by_cik.get(cik, [])
        async with self._write_lock:
            outcome = await self._write(
                current,
                company,
                rows=rows,
                snapshot=snapshot,
                provider=provider,
                verdict=verdict,
                market=market,
            )
        return outcome, verdict.size_unknown, None

    def _company(
        self,
        cik: int,
        *,
        current: Company | None,
        filed: Submissions | None,
        public_float: PublicFloat | None,
        verdict: Verdict,
        today: date,
    ) -> Company:
        sic = filed.sic if filed else current.sic_code if current else None
        classification = classify(self._rules, cik=cik, sic=sic)
        since = (
            current.inactive_since
            if current is not None and current.status is CompanyStatus.INACTIVE
            else today
        )
        return Company(
            id=current.id if current else None,
            cik=cik,
            name=filed.name if filed else current.name if current else str(cik),
            former_names=tuple(n.name for n in filed.former_names)
            if filed
            else current.former_names
            if current
            else (),
            sic_code=sic,
            sic_description=filed.sic_description
            if filed
            else current.sic_description
            if current
            else None,
            scorecard_model=classification.scorecard,
            cyclical=classification.cyclical,
            fiscal_year_end=filed.fiscal_year_end
            if filed
            else current.fiscal_year_end
            if current
            else None,
            public_float=public_float or (current.public_float if current else None),
            status=CompanyStatus.ACTIVE if verdict.admitted else CompanyStatus.INACTIVE,
            inactive_reason=verdict.reason,
            inactive_since=None if verdict.admitted else since,
            size_unknown=verdict.size_unknown,
            below_retain_count=verdict.below_retain_count,
            universe_rules_version=classification.rules_version,
            latest_annual_accession=verdict.latest_annual_accession
            or (current.latest_annual_accession if current else None),
            size_measure=verdict.size_measure,
            size_below_since=verdict.size_below_since,
            liquidity_below_since=verdict.liquidity_below_since,
        )

    # --------------------------------------------------------------------------------- write

    async def _write(
        self,
        current: Company | None,
        company: Company,
        *,
        rows: CompanyRows,
        snapshot: _Snapshot,
        provider: _Provider,
        verdict: Verdict,
        market: MarketChecks,
    ) -> Outcome:
        """One transaction: the company row, its listings, its primary and its review rows."""
        today = self._today()
        async with self._unit_of_work() as uow:
            if current is None or current.id is None:
                company_id = await uow.companies.insert(company)
                live: list[LiveListing] = []
            else:
                company_id = current.id
                await uow.companies.update(company_id, company)
                live = snapshot.live.get(company_id, [])
            if provider.types is None:
                changed = await self._listings_002(
                    uow, company_id, rows=rows, snapshot=snapshot, live=live, today=today
                )
                switch: UniverseChange | None = None
            else:
                plan = plan_listings(
                    self._rules,
                    sec_tickers(self._rules, rows),
                    provider.types,
                    [_current(listing) for listing in live],
                    today,
                    cover_symbols=snapshot.cover_symbols.get(company_id),
                )
                primaries = {listing.id for listing in live if listing.is_primary}
                await self._apply(uow, company_id, plan, today, primaries)
                switch = await self._primary(
                    uow, company, company_id=company_id, plan=plan, before=live, today=today
                )
                changed = bool(plan.changes) or switch is not None
            changes = company_changes(
                self._rules,
                company_id=company_id,
                current=current,
                company=company,
                verdict=verdict,
                market=market,
            )
            if switch is not None:
                changes.append(switch)
            if changes and snapshot.run_id is not None:
                await uow.universe_changes.insert(snapshot.run_id, changes)
            await uow.commit()
        return _outcome(current, company, listing_changed=changed)

    async def _listings_002(
        self,
        uow: UnitOfWork,
        company_id: UUID,
        *,
        rows: CompanyRows,
        snapshot: _Snapshot,
        live: Sequence[LiveListing],
        today: date,
    ) -> bool:
        """002's single primary listing (no price provider). A company that already has several
        class listings keeps them untouched until the provider is back."""
        if len(live) > 1:
            return False
        listing = snapshot.primaries.get(company_id)
        action = reconcile(listing, primary_ticker(self._rules, rows))
        match action:
            case Create(primary):
                await uow.listings.create(company_id, primary, today)
            case Update(listing_id, primary, former_ticker, former_since):
                former = (
                    (former_ticker, former_since)
                    if former_ticker is not None and former_since is not None
                    else None
                )
                await uow.listings.change(listing_id, primary, former, today)
            case Delist(listing_id):
                await uow.listings.delist(listing_id, today)
            case _:
                return False
        return True

    async def _apply(
        self,
        uow: UnitOfWork,
        company_id: UUID,
        plan: ListingPlan,
        today: date,
        primaries: set[UUID],
    ) -> None:
        for change in plan.changes:
            match change:
                case AddListing(ticker, mic, sec_order, symbol):
                    await uow.listings.add(
                        company_id,
                        ticker=ticker,
                        exchange_mic=mic,
                        sec_order=sec_order,
                        provider_symbol=symbol,
                        today=today,
                    )
                case ChangeListing(listing_id, ticker, mic, sec_order, symbol, former, since):
                    renamed = (former, since) if former is not None and since is not None else None
                    await uow.listings.change(
                        listing_id, _ticker(ticker, mic, sec_order), renamed, today
                    )
                    await uow.listings.set_symbol(listing_id, symbol)
                case DelistListing(listing_id, on):
                    await uow.listings.delist(listing_id, on)
                case RemoveListing(listing_id, ticker):
                    if listing_id in primaries:  # never: a primary is a share class
                        continue
                    await uow.listings.remove(listing_id)
                    log.info(
                        "listing_removed",
                        extra={
                            "fields": {
                                "companyId": str(company_id),
                                "ticker": ticker,
                                "reason": "not a share class on the latest 10-K cover page",
                            }
                        },
                    )
        if plan.not_in_provider or plan.symbol_pending:
            log.info(
                "listing_provider_issues",
                extra={
                    "fields": {
                        "companyId": str(company_id),
                        "notInPriceProvider": list(plan.not_in_provider),
                        "symbolPending": list(plan.symbol_pending),
                    }
                },
            )

    async def _primary(
        self,
        uow: UnitOfWork,
        company: Company,
        *,
        company_id: UUID,
        plan: ListingPlan,
        before: Sequence[LiveListing],
        today: date,
    ) -> UniverseChange | None:
        """The primary rule over the live classes after the plan; a switch is recorded."""
        live_now = (await uow.listings.live_by_company(company_id)).get(company_id, [])
        now = {listing.ticker: listing for listing in live_now}
        renamed = {
            c.listing_id: c.ticker
            for c in plan.changes
            if isinstance(c, ChangeListing) and c.former_ticker is not None
        }
        previous = next((listing for listing in before if listing.is_primary), None)
        previous_ticker = (
            renamed.get(previous.id, previous.ticker) if previous is not None else None
        )
        adtv = {listing.ticker: listing.adtv for listing in before}
        candidates = [
            ClassCandidate(ticker, now[ticker].sec_order, adtv.get(ticker))
            for ticker in plan.live
            if ticker in now
        ]
        choice = choose_primary(self._rules, candidates, previous_ticker)
        if choice is None:
            return None
        chosen = now[choice.ticker]
        await uow.listings.set_primary(company_id, chosen.id, choice.reason.value)
        if previous is None or previous.id == chosen.id:
            return None
        await uow.listings.insert_primary_change(
            company_id,
            changed_on=today,
            previous_listing_id=previous.id,
            new_listing_id=chosen.id,
            previous_adtv=previous.adtv,
            new_adtv=adtv.get(choice.ticker),
            rules_version=self.rule_set_version,
        )
        return primary_changed(
            company, company_id, previous_adtv=previous.adtv, new_adtv=adtv.get(choice.ticker)
        )


def _ticker(ticker: str, mic: Mic, sec_order: int) -> PrimaryTicker:
    return PrimaryTicker(ticker=ticker, exchange_mic=mic, sec_order=sec_order)


def _current(listing: LiveListing) -> CurrentListing:
    return CurrentListing(
        id=listing.id,
        ticker=listing.ticker,
        exchange_mic=listing.exchange_mic,
        sec_order=listing.sec_order,
        provider_symbol=listing.provider_symbol,
        ticker_since=listing.ticker_since,
        last_bar_date=listing.last_bar_date,
    )


def _prior(company: Company | None) -> PriorState | None:
    if company is None:
        return None
    return PriorState(
        status=company.status,
        public_float_as_of=company.public_float.as_of if company.public_float else None,
        below_retain_count=company.below_retain_count,
        size_below_since=company.size_below_since,
        liquidity_below_since=company.liquidity_below_since,
    )


def _outcome(current: Company | None, company: Company, *, listing_changed: bool) -> Outcome:
    if current is None:
        return Outcome.ADDED
    if current.status is CompanyStatus.ACTIVE and company.status is CompanyStatus.INACTIVE:
        return Outcome.INACTIVATED
    if current.status is CompanyStatus.INACTIVE and company.status is CompanyStatus.ACTIVE:
        return Outcome.REACTIVATED
    if listing_changed or company != current:
        return Outcome.CHANGED
    return Outcome.UNCHANGED


def previous_weekday(day: date) -> date:
    """Before the calendar has days (a first run): the weekday before `day`. From a Sunday or a
    Monday that is Friday, never a weekend day the bulk file has nothing for."""
    back = {0: 3, 6: 2}.get(day.weekday(), 1)
    return day - timedelta(days=back)
