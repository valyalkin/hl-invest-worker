"""`universe-refresh` under universe-rules 2.0.0 on the recorded SEC and EODHD fixtures (003 T070,
research R-205, R-213, R-214)."""

import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.prices import CountingTransport
from tests.support.universe import RECORDED_ON, add_float, copy_fixtures, run_job, universe_job

THIN_CIK = 9_999_001  # a made-up CIK for the recorded thin stock REAX


async def rows(engine: AsyncEngine, sql: str, **params: object) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        result = await connection.execute(text(sql), params)
        return [dict(row._mapping) for row in result]


def with_thin_stock(target: Path) -> Path:
    """The recorded fixtures plus REAX: listed, a public float above US$2B and a clean 10-K, so
    only the liquidity rule can refuse it (its typical daily traded value is about US$8.4M)."""
    fixtures = copy_fixtures(target)
    tickers = fixtures / "tickers" / "company_tickers_exchange.json"
    body = json.loads(tickers.read_text())
    body["data"].append([THIN_CIK, "The Real Brokerage Inc.", "REAX", "Nasdaq"])
    tickers.write_text(json.dumps(body))
    submissions = fixtures / "submissions"
    apple = json.loads((submissions / "CIK0000320193.json").read_text())
    apple |= {"cik": str(THIN_CIK), "name": "The Real Brokerage Inc.", "tickers": ["REAX"]}
    (submissions / f"CIK{THIN_CIK:010d}.json").write_text(json.dumps(apple))
    add_float(fixtures, THIN_CIK, 3_000_000_000, date(2026, 3, 31), "CY2026Q1I")
    return fixtures


async def test_the_recorded_universe_under_2_0(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = with_thin_stock(tmp_path / "edgar")
    eodhd = CountingTransport()
    job = universe_job(dependencies, fixtures=fixtures, eodhd=eodhd)
    assert await run_job(dependencies, job) is RunOutcome.SUCCEEDED

    run = (await rows(engine, "SELECT * FROM job_runs"))[0]
    assert run["rule_set_version"] == "universe-rules@2.0.0"
    assert run["outcome_detail"] is None
    assert run["provider_calls"] > 0
    assert "/api/exchange-symbol-list/US" in eodhd.requests

    # No market cap stored yet: every company is judged on its public float, as in 002.
    companies = await rows(engine, "SELECT cik, size_measure, status FROM companies")
    assert {c["size_measure"] for c in companies} == {"PUBLIC_FLOAT"}

    listings = await rows(
        engine,
        "SELECT c.cik, l.ticker, l.is_primary, l.primary_reason, l.provider_symbol"
        " FROM listings l JOIN companies c ON c.id = l.company_id ORDER BY l.ticker",
    )
    by_ticker = {row["ticker"]: row for row in listings}
    # Every common class the provider lists, with its symbol; never a preferred share or a fund.
    assert {"GOOGL", "GOOG", "BRK-B", "BRK-A", "JPM"} <= set(by_ticker)
    assert not {"JPM-PC", "AMJB", "JPM-PD"} & set(by_ticker)
    assert by_ticker["GOOG"]["provider_symbol"] == "GOOG.US"
    # No traded value yet: the first class in the SEC's order is primary.
    primaries = {row["ticker"] for row in listings if row["is_primary"]}
    assert {"GOOGL", "BRK-B"} <= primaries
    assert not {"GOOG", "BRK-A"} & primaries
    assert by_ticker["GOOGL"]["primary_reason"] == "SEC_FIRST_LISTED"
    # A company the provider does not list keeps one listing without a symbol (shown as
    # not in the price provider).
    assert by_ticker["JNJ"]["provider_symbol"] is None
    per_company = await rows(
        engine,
        "SELECT company_id, count(*) FILTER (WHERE is_primary) AS primaries"
        " FROM listings WHERE delisted_on IS NULL GROUP BY company_id",
    )
    assert {row["primaries"] for row in per_company} == {1}

    # The thin stock passes every rule but liquidity: a review row, and no company row.
    assert not [c for c in companies if c["cik"] == THIN_CIK]
    refused = await rows(
        engine, "SELECT * FROM universe_run_changes WHERE cik = :cik", cik=THIN_CIK
    )
    assert len(refused) == 1
    assert (refused[0]["kind"], refused[0]["rule"], refused[0]["company_id"]) == (
        "NOT_ADMITTED",
        "LIQUIDITY",
        None,
    )
    assert refused[0]["threshold"] == Decimal("10000000.00")
    assert Decimal(5_000_000) < refused[0]["measured_value"] < Decimal(10_000_000)
    admitted = await rows(
        engine, "SELECT count(*) AS n FROM universe_run_changes WHERE kind = 'ADMITTED'"
    )
    assert admitted[0]["n"] == len(companies)


async def test_a_company_below_1b_is_kept_and_its_clock_starts(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    assert (
        await run_job(dependencies, universe_job(dependencies, eodhd=CountingTransport()))
        is RunOutcome.SUCCEEDED
    )
    coca_cola = (await rows(engine, "SELECT id FROM companies WHERE cik = 21344"))[0]["id"]
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO company_market_latest (company_id, trade_date, primary_listing_id,"
                " close, currency, drawdown, high_52w, high_52w_date, high_window_kind,"
                " market_cap, market_cap_partial, enterprise_value, ev_status, ev_reason,"
                " adtv_usd, updated_at)"
                " SELECT :id, :day, l.id, 2.0, 'USD', -0.5, 4.0, :day, 'FULL', 900000000.00,"
                " false, NULL, 'UNAVAILABLE', 'NO_DEBT', 50000000.00, now()"
                " FROM listings l WHERE l.company_id = :id AND l.is_primary"
            ),
            {"id": coca_cola, "day": RECORDED_ON},
        )

    assert (
        await run_job(dependencies, universe_job(dependencies, eodhd=CountingTransport()))
        is RunOutcome.SUCCEEDED
    )

    company = (await rows(engine, "SELECT * FROM companies WHERE id = :id", id=coca_cola))[0]
    assert (company["status"], company["size_measure"]) == ("ACTIVE", "MARKET_CAP")
    assert company["size_below_since"] == RECORDED_ON
    kept = await rows(
        engine,
        "SELECT * FROM universe_run_changes WHERE company_id = :id AND kind = 'KEPT_BELOW_SIZE'",
        id=coca_cola,
    )
    assert len(kept) == 1
    assert (kept[0]["rule"], kept[0]["below_since"]) == ("SIZE_MARKET_CAP", RECORDED_ON)
    assert kept[0]["measured_value"] == Decimal("900000000.00")
    assert kept[0]["threshold"] == Decimal("1000000000.00")


async def test_without_a_provider_key_the_run_uses_002s_rules(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = with_thin_stock(tmp_path / "edgar")
    job = universe_job(dependencies, fixtures=fixtures, no_provider_key=True)
    assert await run_job(dependencies, job) is RunOutcome.SUCCEEDED

    run = (await rows(engine, "SELECT * FROM job_runs"))[0]
    assert (run["outcome_detail"], run["provider_calls"]) == ("NO_PROVIDER_KEY", 0)
    companies = await rows(engine, "SELECT cik, size_measure FROM companies")
    assert {c["size_measure"] for c in companies} == {"PUBLIC_FLOAT"}
    # No liquidity rule: the thin stock is admitted on its float, with one listing.
    assert THIN_CIK in {c["cik"] for c in companies}
    listings = await rows(engine, "SELECT ticker FROM listings")
    assert "GOOG" not in {row["ticker"] for row in listings}
    shutil.rmtree(fixtures)
