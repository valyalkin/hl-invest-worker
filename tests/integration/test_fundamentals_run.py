"""`fundamentals-refresh` after `universe-refresh` on the recorded fixtures (T055)."""

import json
import logging
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from runner.logging_setup import JsonFormatter
from tests.support.fundamentals import fundamentals_job, run_fundamentals
from tests.support.universe import run_job, universe_job

APPLE, KO, JPM = 320193, 21344, 19617
ADMITTED = 13


async def rows(engine: AsyncEngine, sql: str) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        return [dict(r) for r in (await connection.execute(text(sql))).mappings().all()]


async def load(dependencies: Dependencies) -> RunOutcome:
    assert await run_job(dependencies, universe_job(dependencies)) is RunOutcome.SUCCEEDED
    return await run_fundamentals(dependencies, fundamentals_job(dependencies))


def summary(caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
    formatter = JsonFormatter()
    lines: list[dict[str, Any]] = [
        json.loads(formatter.format(r)) for r in caplog.records if r.msg == "fundamentals_summary"
    ]
    assert len(lines) == 1
    return lines[0]


async def test_facts_filings_and_gaps_are_written(
    dependencies: Dependencies, engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    assert await load(dependencies) is RunOutcome.SUCCEEDED

    [run] = await rows(engine, "SELECT * FROM job_runs WHERE job_name = 'fundamentals-refresh'")
    assert run["status"] == "SUCCEEDED"
    assert run["rule_set_version"] == "fact-rules@1.2.0"
    [facts] = await rows(engine, "SELECT count(*) AS n FROM financial_facts")
    assert (run["records_fetched"], run["records_rejected"]) == (ADMITTED, 0)
    assert run["records_written"] == facts["n"] > 0

    line = summary(caplog)
    assert line["companiesLoaded"] == ADMITTED
    assert line["factsInserted"] == facts["n"]
    assert line["rulesVersion"] == "fact-rules@1.2.0"
    [gaps] = await rows(engine, "SELECT count(*) AS n FROM fact_gaps")
    assert line["gapsNotReported"] + line["gapsNoMappedLine"] + line["gapsFailedCheck"] == gaps["n"]
    assert line["gapsNoMappedLine"] > 0

    companies = await rows(
        engine,
        "SELECT latest_annual_accession, facts_loaded_accession, facts_loaded_rules_version,"
        " facts_loaded_at FROM companies WHERE status = 'ACTIVE'",
    )
    assert len(companies) == ADMITTED
    for company in companies:
        assert company["facts_loaded_accession"] == company["latest_annual_accession"]
        assert company["facts_loaded_rules_version"] == "fact-rules@1.2.0"
        assert company["facts_loaded_at"] is not None


async def test_every_row_carries_its_provenance(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load(dependencies)

    [missing] = await rows(
        engine,
        "SELECT count(*) AS n FROM financial_facts f LEFT JOIN filings g USING (accession_number)"
        " WHERE g.accession_number IS NULL OR f.concept = '' OR f.retrieved_at IS NULL"
        " OR f.rules_version <> 'fact-rules@1.2.0' OR f.source <> 'EDGAR'"
        " OR f.filed_on <> g.filed_on",
    )
    assert missing["n"] == 0
    [revenue] = await rows(
        engine,
        "SELECT f.value, f.concept, f.accession_number, f.filed_on, f.unit, f.currency,"
        " f.change_kind, g.form FROM financial_facts f JOIN filings g USING (accession_number)"
        f" JOIN companies c ON c.id = f.company_id WHERE c.cik = {APPLE}"
        " AND f.fact_key = 'revenue' AND f.fiscal_year = 2024 AND f.period_kind = 'ANNUAL'",
    )
    assert revenue["value"] == 391035000000
    assert revenue["concept"] == "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
    assert revenue["accession_number"] == "0000320193-24-000123"
    assert (revenue["unit"], revenue["currency"], revenue["form"]) == ("USD", "USD", "10-K")
    assert revenue["change_kind"] == "ORIGINAL"


async def test_comparatives_repeated_unchanged_are_stored_once(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load(dependencies)

    # Apple reports FY2023 revenue in its 2023, 2024 and 2025 10-Ks, unchanged.
    stored = await rows(
        engine,
        "SELECT f.accession_number FROM financial_facts f JOIN companies c ON c.id = f.company_id"
        f" WHERE c.cik = {APPLE} AND f.fact_key = 'revenue' AND f.fiscal_year = 2023"
        " AND f.period_kind = 'ANNUAL'",
    )
    assert [r["accession_number"] for r in stored] == ["0000320193-23-000106"]


async def test_gaps_are_rows_never_zero_values(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load(dependencies)

    # JPMorgan reports no cost of revenue: not applicable to banks, so no gap and no value.
    jpm = await rows(
        engine,
        "SELECT g.fact_key, g.reason FROM fact_gaps g JOIN companies c ON c.id = g.company_id"
        f" WHERE c.cik = {JPM}",
    )
    assert jpm
    assert not {"cost_of_revenue", "long_term_debt", "capex"} & {g["fact_key"] for g in jpm}
    [overlap] = await rows(
        engine,
        "SELECT count(*) AS n FROM fact_gaps g JOIN financial_facts f"
        " ON f.company_id = g.company_id AND f.fact_key = g.fact_key"
        " AND f.fiscal_year = g.fiscal_year AND f.period_kind = 'ANNUAL'",
    )
    assert overlap["n"] == 0


async def test_one_coverage_row_per_loaded_company(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load(dependencies)

    coverage = await rows(
        engine,
        "SELECT c.cik, c.scorecard_model, v.* FROM company_coverage v"
        " JOIN companies c ON c.id = v.company_id",
    )
    assert len(coverage) == ADMITTED
    by_cik = {row["cik"]: row for row in coverage}
    apple = by_cik[APPLE]
    assert apple["rules_version"] == "fact-rules@1.2.0"
    assert apple["core_years"]["revenue"] >= 10
    assert apple["min_core_years"] == min(apple["core_years"].values())
    assert apple["last_fiscal_year_end"].month == 9
    assert apple["last_annual_filed_on"] > apple["last_fiscal_year_end"]
    assert apple["fundamentals_stale_after"].month == 12  # September + 15 months
    jpm = by_cik[JPM]
    assert jpm["scorecard_model"] == "BANK"
    assert "net_interest_income" in jpm["core_years"]
    assert "capex" not in jpm["core_years"]
    [gaps] = await rows(
        engine,
        "SELECT count(*) AS n FROM fact_gaps g JOIN companies c ON c.id = g.company_id"
        f" WHERE c.cik = {KO}",
    )
    ko = by_cik[KO]
    assert (
        ko["gaps_not_reported"] + ko["gaps_no_mapped_line"] + ko["gaps_failed_check"] == gaps["n"]
    )


async def test_a_company_not_reloaded_keeps_its_coverage_row(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    await load(dependencies)
    before = await rows(engine, "SELECT company_id, computed_at FROM company_coverage")

    assert (
        await run_fundamentals(dependencies, fundamentals_job(dependencies)) is RunOutcome.SUCCEEDED
    )

    after = await rows(engine, "SELECT company_id, computed_at FROM company_coverage")
    assert sorted(map(str, before), key=str) == sorted(map(str, after), key=str)
