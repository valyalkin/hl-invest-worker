"""`universe-refresh` on the recorded fixtures (SC-001 sample, research R-103..R-107)."""

import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.edgar import PROJECT_ROOT
from model.domain.job_run import RunOutcome
from model.rules.universe_rules import ListingOverride, UniverseRules, load_universe_rules
from runner.dependencies import Dependencies
from runner.logging_setup import JsonFormatter
from tests.support.universe import add_float, copy_fixtures, run_job, universe_job

KO = 21344
ADMITTED = {
    320193: ("Apple Inc.", "AAPL", "XNAS", "GENERAL", False),
    21344: ("COCA COLA CO", "KO", "XNYS", "GENERAL", False),
    200406: ("JOHNSON & JOHNSON", "JNJ", "XNYS", "GENERAL", False),
    1403161: ("VISA INC.", "V", "XNYS", "GENERAL", False),
    19617: ("JPMORGAN CHASE & CO", "JPM", "XNYS", "BANK", False),
    726728: ("REALTY INCOME CORP", "O", "XNYS", "REIT", False),
    1067983: ("BERKSHIRE HATHAWAY INC", "BRK-B", "XNYS", "INSURANCE", False),
    1652044: ("Alphabet Inc.", "GOOGL", "XNAS", "GENERAL", False),
    4962: ("AMERICAN EXPRESS CO", "AXP", "XNYS", "BANK", False),
    1156375: ("CME GROUP INC.", "CME", "XNAS", "GENERAL", False),
    886982: ("GOLDMAN SACHS GROUP INC", "GS", "XNYS", "BANK", False),
    895421: ("MORGAN STANLEY", "MS", "XNYS", "BANK", False),
    316709: ("SCHWAB CHARLES CORP", "SCHW", "XNYS", "BANK", False),
}
NEVER_STORED = {1287750, 1422183, 1655888, 1046179, 3499, 2040475}  # BDCs, TSM, ALX, SPAC


async def rows(engine: AsyncEngine, sql: str) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        return [dict(r) for r in (await connection.execute(text(sql))).mappings().all()]


async def test_the_recorded_universe(
    dependencies: Dependencies, engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    assert await run_job(dependencies, universe_job(dependencies)) is RunOutcome.SUCCEEDED

    run = (await rows(engine, "SELECT * FROM job_runs"))[0]
    assert run["status"] == "SUCCEEDED"
    assert run["rule_set_version"] == "universe-rules@2.0.0"
    assert (run["records_fetched"], run["records_rejected"], run["records_written"]) == (16, 0, 13)

    companies = await rows(
        engine,
        "SELECT c.*, l.ticker, l.exchange_mic, l.is_primary, l.sec_order, l.currency "
        "FROM companies c JOIN listings l ON l.company_id = c.id",
    )
    by_cik = {c["cik"]: c for c in companies}
    assert set(by_cik) == set(ADMITTED)
    assert not NEVER_STORED & set(by_cik)
    for cik, (name, ticker, mic, scorecard, cyclical) in ADMITTED.items():
        c = by_cik[cik]
        assert (c["name"], c["ticker"], c["exchange_mic"]) == (name, ticker, mic), cik
        assert (c["scorecard_model"], c["cyclical"]) == (scorecard, cyclical), cik
        assert (c["status"], c["inactive_reason"], c["size_unknown"]) == ("ACTIVE", None, False)
        assert c["is_primary"]
        assert c["currency"] == "USD"
        assert c["public_float_source"] == "EDGAR"
        assert c["public_float"] > Decimal(2_000_000_000)
        assert c["universe_rules_version"] == "universe-rules@2.0.0"
        assert c["latest_annual_accession"]
        assert (c["country"], c["reporting_standard"]) == ("US", "US_GAAP")
    listings = await rows(engine, "SELECT count(*) AS n FROM listings")
    assert listings[0]["n"] == len(ADMITTED)  # one per company: JPM only JPM, Alphabet only GOOGL
    apple = by_cik[320193]
    assert str(apple["public_float"]) == "3647099000000.00"
    assert apple["public_float_as_of"] == date(2026, 3, 27)
    assert apple["sic_code"] == 3571

    record = next(r for r in caplog.records if r.message == "universe_summary")
    summary = json.loads(JsonFormatter().format(record))
    assert summary | {"timestamp": None, "level": None, "logger": None} == summary | {
        "evaluated": 16,
        "added": 13,
        "notAdmitted": 3,
        "changed": 0,
        "inactivated": 0,
        "reactivated": 0,
        "unchanged": 0,
        "sizeUnknown": 0,
        "rulesVersion": "universe-rules@2.0.0",
        "timestamp": None,
        "level": None,
        "logger": None,
    }


async def test_a_second_run_changes_nothing(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await run_job(dependencies, universe_job(dependencies))
    before = await rows(engine, "SELECT * FROM companies ORDER BY cik")

    assert await run_job(dependencies, universe_job(dependencies)) is RunOutcome.SUCCEEDED

    after = await rows(engine, "SELECT * FROM companies ORDER BY cik")
    ignore = {"last_evaluated_at"}
    assert [{k: v for k, v in r.items() if k not in ignore} for r in after] == [
        {k: v for k, v in r.items() if k not in ignore} for r in before
    ]
    second = (await rows(engine, "SELECT * FROM job_runs ORDER BY started_at DESC"))[0]
    assert (second["records_fetched"], second["records_written"]) == (16, 0)


async def test_a_crash_keeps_the_company_for_two_annual_floats_then_it_returns(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = copy_fixtures(tmp_path / "edgar")
    await run_job(dependencies, universe_job(dependencies, fixtures=fixtures))
    (ko_id,) = [r["id"] for r in await rows(engine, f"SELECT id FROM companies WHERE cik = {KO}")]

    async def ko(today: date) -> dict[str, object]:
        await run_job(dependencies, universe_job(dependencies, fixtures=fixtures, today=today))
        return (await rows(engine, f"SELECT * FROM companies WHERE cik = {KO}"))[0]

    add_float(fixtures, KO, 800_000_000, date(2026, 9, 30), "CY2026Q3I")
    first = await ko(date(2026, 12, 11))
    assert (first["status"], first["below_retain_count"]) == ("ACTIVE", 1)

    add_float(fixtures, KO, 700_000_000, date(2026, 12, 31), "CY2026Q4I")
    second = await ko(date(2027, 1, 15))
    assert (second["status"], second["inactive_reason"]) == ("INACTIVE", "BELOW_SIZE_THRESHOLD")
    assert (second["inactive_since"], second["below_retain_count"]) == (date(2027, 1, 15), 2)

    add_float(fixtures, KO, 2_100_000_000, date(2027, 3, 31), "CY2027Q1I")
    back = await ko(date(2027, 4, 15))
    assert (back["status"], back["inactive_reason"], back["inactive_since"]) == (
        "ACTIVE",
        None,
        None,
    )
    assert (back["id"], back["below_retain_count"]) == (ko_id, 0)
    assert len(await rows(engine, f"SELECT id FROM companies WHERE cik = {KO}")) == 1


async def test_a_ticker_change_keeps_the_listing_and_records_the_former_ticker(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = copy_fixtures(tmp_path / "edgar")
    await run_job(dependencies, universe_job(dependencies, fixtures=fixtures))
    (before,) = await rows(
        engine,
        f"SELECT l.id FROM listings l JOIN companies c ON c.id = l.company_id WHERE c.cik = {KO}",
    )
    path = fixtures / "tickers" / "company_tickers_exchange.json"
    tickers = json.loads(path.read_text())
    tickers["data"] = [[*r[:2], "KOX", r[3]] if r[0] == KO else r for r in tickers["data"]]
    path.write_text(json.dumps(tickers))

    await run_job(
        dependencies, universe_job(dependencies, fixtures=fixtures, today=date(2026, 12, 20))
    )

    (after,) = await rows(
        engine,
        "SELECT l.id, l.ticker FROM listings l JOIN companies c "
        f"ON c.id = l.company_id WHERE c.cik = {KO}",
    )
    assert (after["id"], after["ticker"]) == (before["id"], "KOX")
    history = await rows(engine, "SELECT ticker, valid_from, valid_to FROM listing_ticker_history")
    assert history == [
        {"ticker": "KO", "valid_from": date(2026, 12, 11), "valid_to": date(2026, 12, 20)}
    ]


async def test_a_company_gone_from_the_exchanges_is_delisted_and_kept(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = copy_fixtures(tmp_path / "edgar")
    await run_job(dependencies, universe_job(dependencies, fixtures=fixtures))
    path = fixtures / "tickers" / "company_tickers_exchange.json"
    tickers = json.loads(path.read_text())
    tickers["data"] = [r for r in tickers["data"] if r[0] != KO]
    path.write_text(json.dumps(tickers))

    await run_job(
        dependencies, universe_job(dependencies, fixtures=fixtures, today=date(2026, 12, 20))
    )

    (ko,) = await rows(
        engine,
        "SELECT c.status, c.inactive_reason, l.delisted_on FROM companies c "
        f"JOIN listings l ON l.company_id = c.id WHERE c.cik = {KO}",
    )
    assert ko == {
        "status": "INACTIVE",
        "inactive_reason": "NOT_LISTED",
        "delisted_on": date(2026, 12, 20),
    }


def _with_override(ticker: str) -> UniverseRules:
    rules = load_universe_rules(PROJECT_ROOT / "rules")
    override = ListingOverride(
        cik=KO, ticker=ticker, exchange="NYSE", name="Coca-Cola", reason="test"
    )
    return rules.model_copy(update={"listing_overrides": [override]})


async def test_a_listing_override_admits_a_company_the_tickers_file_leaves_out(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    fixtures = copy_fixtures(tmp_path / "edgar")
    path = fixtures / "tickers" / "company_tickers_exchange.json"
    tickers = json.loads(path.read_text())
    tickers["data"] = [r for r in tickers["data"] if r[0] != KO]
    path.write_text(json.dumps(tickers))

    job = universe_job(dependencies, fixtures=fixtures, rules=_with_override("KO"))
    await run_job(dependencies, job)

    (ko,) = await rows(
        engine,
        "SELECT c.status, l.ticker, l.exchange_mic FROM companies c "
        f"JOIN listings l ON l.company_id = c.id WHERE c.cik = {KO}",
    )
    assert ko == {"status": "ACTIVE", "ticker": "KO", "exchange_mic": "XNYS"}


async def test_the_tickers_file_wins_over_a_listing_override(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    job = universe_job(dependencies, rules=_with_override("KOX"))
    await run_job(dependencies, job)

    (ko,) = await rows(
        engine,
        "SELECT l.ticker FROM companies c JOIN listings l ON l.company_id = c.id "
        f"WHERE c.cik = {KO}",
    )
    assert ko == {"ticker": "KO"}
