"""Re-running on the same filings changes nothing (T057, SC-006, FR-018)."""

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from config.edgar import PROJECT_ROOT
from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from runner.logging_setup import JsonFormatter
from tests.support.fundamentals import fundamentals_job, run_fundamentals
from tests.support.universe import run_job, universe_job

TABLES = (
    "companies",
    "listings",
    "listing_ticker_history",
    "filings",
    "financial_facts",
    "fact_gaps",
)
# Columns that record when a row was last looked at, not what it holds.
STAMPS = {
    "companies": "last_evaluated_at, facts_loaded_at, facts_loaded_rules_version,"
    " class_facts_loaded_at"
}


async def checksum(engine: AsyncEngine) -> dict[str, Any]:
    sums: dict[str, Any] = {}
    async with engine.connect() as connection:
        for table in TABLES:
            excluded = STAMPS.get(table)
            row = f"(to_jsonb(t) - '{{{excluded}}}'::text[])" if excluded else "to_jsonb(t)"
            sql = f"SELECT count(*) AS n, md5(string_agg({row}::text, '' ORDER BY {row}::text))"
            result = await connection.execute(text(f"{sql} AS sum FROM {table} t"))
            sums[table] = tuple(result.one())
    return sums


def summaries(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    formatter = JsonFormatter()
    return [
        json.loads(formatter.format(r)) for r in caplog.records if r.msg == "fundamentals_summary"
    ]


async def test_a_second_run_loads_nothing_and_changes_nothing(
    dependencies: Dependencies, engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    await run_job(dependencies, universe_job(dependencies))
    await run_fundamentals(dependencies, fundamentals_job(dependencies))
    before = await checksum(engine)

    await run_job(dependencies, universe_job(dependencies))
    assert await run_fundamentals(dependencies, fundamentals_job(dependencies)) is (
        RunOutcome.SUCCEEDED
    )

    second = summaries(caplog)[-1]
    assert (second["companiesLoaded"], second["factsInserted"]) == (0, 0)
    assert await checksum(engine) == before


async def test_new_rules_reload_every_company_but_add_no_rows(
    dependencies: Dependencies,
    engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    caplog.set_level(logging.INFO)
    await run_job(dependencies, universe_job(dependencies))
    await run_fundamentals(dependencies, fundamentals_job(dependencies))
    before = await checksum(engine)
    rules = tmp_path / "rules"
    shutil.copytree(PROJECT_ROOT / "rules", rules)
    path = rules / "fact-rules.yaml"
    # A patch bump of whatever the current version is.
    text = path.read_text()
    major, minor, patch = re.search(r"^version: (\d+)\.(\d+)\.(\d+)$", text, re.M).groups()  # type: ignore[union-attr]
    bumped = f"version: {major}.{minor}.{int(patch) + 1}"
    path.write_text(re.sub(r"^version: .+$", bumped, text, count=1, flags=re.M))

    job = fundamentals_job(dependencies, rules_dir=rules)
    assert await run_fundamentals(dependencies, job) is RunOutcome.SUCCEEDED

    second = summaries(caplog)[-1]
    assert (second["companiesLoaded"], second["factsInserted"]) == (13, 0)
    after = await checksum(engine)
    assert {t: after[t] for t in TABLES if t != "fact_gaps"} == {
        t: before[t] for t in TABLES if t != "fact_gaps"
    }
    assert after["fact_gaps"][0] == before["fact_gaps"][0]  # same gaps, new rules version
