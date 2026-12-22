"""Builds `prices-daily` against the recorded EODHD fixtures, and seeds listings and facts."""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from client.eodhd.call_budget import CallBudget
from client.eodhd.eodhd_client import EodhdClient, build_eodhd_client
from client.eodhd.replay_transport import ReplayTransport
from config.edgar import PROJECT_ROOT
from config.eodhd import EodhdSettings
from model.domain.job_run import RunOutcome
from model.rules.market_rules import load_market_rules
from runner.dependencies import Dependencies
from service.prices.prices_job import PricesJob
from tests.support.universe import run_job

JOB = "prices-daily"
EODHD_FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "eodhd"
# The recorded bars end on Monday 2026-12-21; the run "happens" early on the 22nd.
RUN_AT = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)


class CountingTransport(httpx.AsyncBaseTransport):
    """Replays the fixtures; `/api/user` reports `used` calls already spent today."""

    def __init__(self, fixtures: Path = EODHD_FIXTURES, used: int = 0, limit: int = 10_000) -> None:
        self._replay = ReplayTransport(fixtures)
        self._used = used
        self._limit = limit
        self.requests: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path)
        if request.url.path == "/api/user":
            body = json.dumps({"apiRequests": self._used, "dailyRateLimit": self._limit})
            return httpx.Response(200, content=body.encode(), request=request)
        return await self._replay.handle_async_request(request)


def recorded_bulk_rows() -> list[dict[str, object]]:
    """The recorded bulk day of 2026-12-21 (1,219 rows)."""
    path = EODHD_FIXTURES / "eod-bulk-last-day" / "US__date=2026-12-21.json"
    rows: list[dict[str, object]] = json.loads(path.read_text())
    return rows


def prices_job(
    dependencies: Dependencies,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    now: datetime = RUN_AT,
    budget: int = 9_000,
    reserve: int = 300,
) -> PricesJob:
    settings = EodhdSettings(
        eodhd_mode="replay", eodhd_daily_call_budget=budget, eodhd_call_reserve=reserve
    )
    replay = transport or CountingTransport()

    def client(allowance: CallBudget) -> EodhdClient:
        return build_eodhd_client(settings, allowance, replay)

    return PricesJob(
        rules=load_market_rules(PROJECT_ROOT / "rules"),
        settings=settings,
        client_factory=client,
        unit_of_work=dependencies.database.unit_of_work,
        now=lambda: now,
    )


async def run_prices(dependencies: Dependencies, job: PricesJob) -> RunOutcome:
    return await run_job(dependencies, job, JOB)


async def seed_listing(
    engine: AsyncEngine,
    company_id: UUID,
    ticker: str,
    *,
    primary: bool = True,
    history_loaded: bool = False,
    provider_symbol: str | None = None,
) -> UUID:
    listing_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO listings (id, company_id, exchange_mic, ticker, currency, is_primary,"
                " sec_order, listed_from, provider_symbol, history_loaded_at)"
                " VALUES (:id, :company, 'XNAS', :ticker, 'USD', :primary, 0, '2026-12-11',"
                " :symbol, CASE WHEN :loaded THEN now() END)"
            ),
            {
                "id": listing_id,
                "company": company_id,
                "ticker": ticker,
                "primary": primary,
                "symbol": provider_symbol or f"{ticker}.US",
                "loaded": history_loaded,
            },
        )
    return listing_id


async def seed_facts(
    engine: AsyncEngine,
    company_id: UUID,
    facts: Sequence[tuple[str, str, date, int]],
    *,
    filed: date = date(2026, 2, 1),
    accession: str | None = None,
) -> None:
    """(key, value, period end, fiscal year) rows from one 10-K filed on `filed`."""
    number = accession or f"0009999999-26-{uuid4().int % 1_000_000:06d}"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO filings (accession_number, company_id, form, filed_on, period_end,"
                " source) VALUES (:accession, :company, '10-K', :filed, NULL, 'EDGAR')"
                " ON CONFLICT DO NOTHING"
            ),
            {"accession": number, "company": company_id, "filed": filed},
        )
        for key, value, end, fiscal_year in facts:
            unit = "shares" if key == "shares_outstanding" else "USD"
            await connection.execute(
                text(
                    "INSERT INTO financial_facts (id, company_id, fact_key, period_kind,"
                    " fiscal_year, period_start, period_end, value, unit, currency, concept,"
                    " is_fallback, accession_number, filed_on, source, retrieved_at,"
                    " rules_version, change_kind) VALUES (:id, :company, :key, 'ANNUAL', :fy,"
                    " NULL, :end, :value, :unit, :currency, 'test', false, :accession, :filed,"
                    " 'EDGAR', now(), 'fact-rules@1.2.0', 'ORIGINAL')"
                ),
                {
                    "id": uuid4(),
                    "company": company_id,
                    "key": key,
                    "fy": fiscal_year,
                    "end": end,
                    "value": Decimal(value),
                    "unit": unit,
                    "currency": None if unit == "shares" else "USD",
                    "accession": number,
                    "filed": filed,
                },
            )


async def seed_calendar(engine: AsyncEngine, days: Sequence[date]) -> None:
    async with engine.begin() as connection:
        for day in days:
            await connection.execute(
                text(
                    "INSERT INTO trading_days (market, trade_date, source, retrieved_at)"
                    " VALUES ('US', :day, 'EODHD', now())"
                ),
                {"day": day},
            )


async def forget_trading_day(engine: AsyncEngine, day: date) -> None:
    """Makes `day` a missed day again, so the next run reads it as new (with its actions)."""
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM trading_days WHERE trade_date = :d"), {"d": day})


async def provider_calls(engine: AsyncEngine) -> list[tuple[int | None, str | None]]:
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT provider_calls, outcome_detail FROM job_runs"
                    " WHERE job_name = 'prices-daily' ORDER BY started_at"
                )
            )
        ).all()
    return [(row[0], row[1]) for row in rows]
