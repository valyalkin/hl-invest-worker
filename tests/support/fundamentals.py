"""Builds `fundamentals-refresh` against fixtures, and seeds companies for synthetic payloads."""

import shutil
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from client.edgar.edgar_client import EdgarClient
from client.edgar.rate_limiter import RateLimiter
from client.edgar.replay_transport import ReplayTransport
from config.edgar import PROJECT_ROOT
from model.domain.job_run import RunOutcome
from model.rules.fact_rules import load_fact_rules
from runner.dependencies import Dependencies
from service.fundamentals.fundamentals_job import FundamentalsJob
from tests.support.universe import FIXTURES, no_wait, run_job

JOB = "fundamentals-refresh"


def fundamentals_job(
    dependencies: Dependencies,
    *,
    fixtures: Path = FIXTURES,
    rules_dir: Path = PROJECT_ROOT / "rules",
    transport: httpx.AsyncBaseTransport | None = None,
    failure_share: Decimal | None = None,
) -> FundamentalsJob:
    http = httpx.AsyncClient(transport=transport or ReplayTransport(fixtures))
    rules = load_fact_rules(rules_dir)
    if failure_share is not None:
        rules = rules.model_copy(update={"fetch_failure_share": failure_share})
    return FundamentalsJob(
        rules=rules,
        edgar=EdgarClient(http, RateLimiter(10, 4), sleep=no_wait),
        unit_of_work=dependencies.database.unit_of_work,
    )


async def run_fundamentals(dependencies: Dependencies, job: FundamentalsJob) -> RunOutcome:
    return await run_job(dependencies, job, JOB)


def synthetic_fixtures(target: Path, *ciks: int) -> Path:
    """A fixtures directory holding only the given synthetic companies' `companyfacts`."""
    source = FIXTURES / "synthetic" / "companyfacts"
    (target / "companyfacts").mkdir(parents=True)
    for cik in ciks:
        name = f"CIK{cik:010d}.json"
        shutil.copy(source / name, target / "companyfacts" / name)
    return target


async def seed_company(
    engine: AsyncEngine, cik: int, scorecard: str = "GENERAL", accession: str = "x"
) -> UUID:
    """An active company row as `universe-refresh` would leave it."""
    company_id = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO companies (id, cik, name, former_names, country, reporting_standard,"
                " scorecard_model, cyclical, status, size_unknown, below_retain_count,"
                " first_seen_at, last_evaluated_at, universe_rules_version,"
                " latest_annual_accession)"
                " VALUES (:id, :cik, :name, '{}', 'US', 'US_GAAP', :scorecard, false, 'ACTIVE',"
                " false, 0, now(), now(), 'universe-rules@1.2.0', :accession)"
            ),
            {
                "id": company_id,
                "cik": cik,
                "name": f"Synthetic {cik}",
                "scorecard": scorecard,
                "accession": accession,
            },
        )
    return company_id
