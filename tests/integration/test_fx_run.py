"""`fx-daily` on the recorded ECB series (T097, SC-008, worker-cli.md "fx-daily steps")."""

import logging
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from client.frankfurter.frankfurter_client import FrankfurterClient, build_frankfurter_client
from config.edgar import PROJECT_ROOT
from config.fx import FxSettings
from model.domain.job_run import RunOutcome
from model.rules.market_rules import load_market_rules
from runner.dependencies import Dependencies
from service.fx.fx_job import FxJob
from tests.support.universe import run_job

JOB = "fx-daily"
RUN_AT = datetime(2026, 12, 22, 17, 0, tzinfo=UTC)


def fx_job(
    dependencies: Dependencies, client: FrankfurterClient | None = None, now: datetime = RUN_AT
) -> FxJob:
    return FxJob(
        rules=load_market_rules(PROJECT_ROOT / "rules"),
        client_factory=lambda: client or build_frankfurter_client(FxSettings(fx_mode="replay")),
        unit_of_work=dependencies.database.unit_of_work,
        now=lambda: now,
    )


async def rows(engine: AsyncEngine, sql: str) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        return [tuple(r) for r in (await connection.execute(text(sql))).all()]


async def test_the_first_run_loads_from_history_start_and_the_second_inserts_nothing(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    assert await run_job(dependencies, fx_job(dependencies), JOB) is RunOutcome.SUCCEEDED

    [(count, first, last)] = await rows(
        engine, "SELECT count(*), min(rate_date), max(rate_date) FROM fx_rates"
    )
    assert str(first) == "2007-01-02"
    assert str(last) == "2026-12-22"
    assert isinstance(count, int)
    assert count > 10_000
    [(usd, cad)] = await rows(
        engine,
        "SELECT max(rate) FILTER (WHERE quote = 'USD'), max(rate) FILTER (WHERE quote = 'CAD')"
        " FROM fx_rates WHERE rate_date = '2026-12-18'",
    )
    assert isinstance(usd, Decimal)
    assert isinstance(cad, Decimal)
    assert {r[0] for r in await rows(engine, "SELECT DISTINCT source FROM fx_rates")} == {"ECB"}
    [(written, version)] = await rows(
        engine, f"SELECT records_written, rule_set_version FROM job_runs WHERE job_name = '{JOB}'"
    )
    assert written == count
    assert str(version).startswith("market-rules@")

    assert await run_job(dependencies, fx_job(dependencies), JOB) is RunOutcome.SUCCEEDED
    second = await rows(
        engine,
        f"SELECT records_fetched, records_written FROM job_runs WHERE job_name = '{JOB}'"
        " ORDER BY started_at DESC LIMIT 1",
    )
    assert second == [(0, 0)]


async def test_a_changed_published_value_is_logged_and_not_written(
    dependencies: Dependencies, engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO fx_rates (base, quote, rate_date, rate, source, retrieved_at) VALUES"
                " ('EUR', 'USD', '2026-12-18', 9.99, 'ECB', now()),"
                " ('EUR', 'CAD', '2026-12-17', 1.0, 'ECB', now())"
            )
        )

    def answer(_: httpx.Request) -> httpx.Response:
        body = {"base": "EUR", "rates": {"2026-12-18": {"CAD": 1.6243, "USD": 1.1836}}}
        return httpx.Response(200, json=body)

    client = FrankfurterClient(
        httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(answer))
    )
    with caplog.at_level(logging.WARNING):
        outcome = await run_job(dependencies, fx_job(dependencies, client), JOB)

    assert outcome is RunOutcome.SUCCEEDED
    assert await rows(
        engine, "SELECT quote, rate FROM fx_rates WHERE rate_date = '2026-12-18' ORDER BY quote"
    ) == [("CAD", Decimal("1.62430000")), ("USD", Decimal("9.99000000"))]
    assert [r.getMessage() for r in caplog.records].count("fx_rate_changed") == 1
    [(fetched, rejected, written)] = await rows(
        engine,
        "SELECT records_fetched, records_rejected, records_written FROM job_runs"
        f" WHERE job_name = '{JOB}'",
    )
    assert (fetched, rejected, written) == (2, 1, 1)


async def test_frankfurter_failing_fails_the_run(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    client = FrankfurterClient(
        httpx.AsyncClient(
            base_url="https://x", transport=httpx.MockTransport(lambda _: httpx.Response(503))
        ),
        sleep=no_sleep,
    )

    outcome = await run_job(dependencies, fx_job(dependencies, client), JOB)

    assert outcome is RunOutcome.FAILED
    assert await rows(engine, "SELECT count(*) FROM fx_rates") == [(0,)]
    [(status, reason)] = await rows(
        engine, f"SELECT status, failure_reason FROM job_runs WHERE job_name = '{JOB}'"
    )
    assert status == "FAILED"
    assert reason == "FX provider unavailable"
