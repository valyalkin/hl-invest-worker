"""Restated values add rows, never replace them (T056, SC-005, FR-011)."""

from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import (
    fundamentals_job,
    run_fundamentals,
    seed_company,
    synthetic_fixtures,
)

RESTATED, SPLIT = 9000007, 9000008


async def fy2023(engine: AsyncEngine, cik: int, key: str) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT f.id, f.value, f.filed_on, f.accession_number, f.change_kind"
                " FROM financial_facts f JOIN companies c ON c.id = f.company_id"
                " WHERE c.cik = :cik AND f.fact_key = :key AND f.fiscal_year = 2023"
                " ORDER BY f.filed_on"
            ),
            {"cik": cik, "key": key},
        )
        return [dict(r) for r in result.mappings().all()]


async def test_a_restatement_is_a_second_row_with_a_later_filing_date(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    await seed_company(engine, RESTATED)
    fixtures = synthetic_fixtures(tmp_path, RESTATED)

    job = fundamentals_job(dependencies, fixtures=fixtures)
    assert await run_fundamentals(dependencies, job) is RunOutcome.SUCCEEDED

    rows = await fy2023(engine, RESTATED, "revenue")
    assert [(r["value"], r["change_kind"]) for r in rows] == [
        (1000, "ORIGINAL"),
        (950, "RESTATEMENT"),
    ]
    assert rows[0]["filed_on"] < rows[1]["filed_on"]


async def test_the_earlier_row_is_never_touched_by_a_later_load(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    company_id = await seed_company(engine, RESTATED)
    fixtures = synthetic_fixtures(tmp_path, RESTATED)
    await run_fundamentals(dependencies, fundamentals_job(dependencies, fixtures=fixtures))
    before = await fy2023(engine, RESTATED, "revenue")
    async with engine.begin() as connection:  # a new 10-K arrives
        await connection.execute(
            text("UPDATE companies SET latest_annual_accession = 'y' WHERE id = :id"),
            {"id": company_id},
        )

    await run_fundamentals(dependencies, fundamentals_job(dependencies, fixtures=fixtures))

    assert await fy2023(engine, RESTATED, "revenue") == before


async def test_split_adjusted_share_counts_are_splits(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    await seed_company(engine, SPLIT)
    fixtures = synthetic_fixtures(tmp_path, SPLIT)

    await run_fundamentals(dependencies, fundamentals_job(dependencies, fixtures=fixtures))

    rows = await fy2023(engine, SPLIT, "diluted_shares")
    assert [(r["value"], r["change_kind"]) for r in rows] == [
        (1000000000, "ORIGINAL"),
        (100000000, "SPLIT"),
    ]
