"""Builds `universe-refresh` against the recorded fixtures, with fake time and no waiting."""

import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from client.edgar.edgar_client import EdgarClient
from client.edgar.rate_limiter import RateLimiter
from client.edgar.replay_transport import ReplayTransport
from client.eodhd.call_budget import CallBudget
from client.eodhd.eodhd_client import EodhdClient, build_eodhd_client
from client.eodhd.errors import NoProviderKey
from config.edgar import PROJECT_ROOT
from config.eodhd import EodhdSettings
from model.domain.job_run import RunOutcome
from model.rules.market_rules import load_market_rules
from model.rules.universe_rules import UniverseRules, load_universe_rules
from runner.dependencies import Dependencies
from service.job_run.job_run_service import JobCallable
from service.universe.universe_job import UniverseJob

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "edgar"
RECORDED_ON = date(2026, 12, 11)


async def no_wait(_seconds: float) -> None:
    return None


def universe_job(
    dependencies: Dependencies,
    *,
    fixtures: Path = FIXTURES,
    today: date = RECORDED_ON,
    share: str = "0.05",
    transport: httpx.AsyncBaseTransport | None = None,
    rules: UniverseRules | None = None,
    eodhd: httpx.AsyncBaseTransport | None = None,
    no_provider_key: bool = False,
) -> UniverseJob:
    """Without [eodhd] (and not [no_provider_key]) the job has no price provider at all, as in
    002; with it, universe-rules 2.0.0 runs on the recorded EODHD fixtures."""
    http = httpx.AsyncClient(transport=transport or ReplayTransport(fixtures))
    settings = EodhdSettings(eodhd_mode="replay")

    def client(allowance: CallBudget) -> EodhdClient:
        if no_provider_key:
            raise NoProviderKey
        return build_eodhd_client(settings, allowance, eodhd)

    with_provider = eodhd is not None or no_provider_key
    return UniverseJob(
        rules=rules or load_universe_rules(PROJECT_ROOT / "rules"),
        edgar=EdgarClient(http, RateLimiter(10, 4), sleep=no_wait),
        unit_of_work=dependencies.database.unit_of_work,
        fetch_failure_share=Decimal(share),
        today=lambda: today,
        market_rules=load_market_rules(PROJECT_ROOT / "rules") if with_provider else None,
        eodhd=client if with_provider else None,
        eodhd_settings=settings if with_provider else None,
    )


async def run_job(
    dependencies: Dependencies, job: JobCallable, name: str = "universe-refresh"
) -> RunOutcome:
    async with dependencies.database.unit_of_work() as uow:
        row = await uow.jobs.get(name)
    assert row is not None
    return await dependencies.job_runs.run(row, job)


def copy_fixtures(target: Path) -> Path:
    shutil.copytree(FIXTURES, target, ignore=shutil.ignore_patterns("synthetic"))
    return target


def add_float(fixtures: Path, cik: int, value: int, end: date, frame: str) -> None:
    """Adds a public-float row to a frame file (created when the quarter has none)."""
    path = fixtures / "frames" / f"{frame}.json"
    body = json.loads(path.read_text()) if path.exists() else {"data": []}
    body["data"].append(
        {"cik": cik, "val": value, "end": end.isoformat(), "accn": f"{cik:010d}-99-000001"}
    )
    path.write_text(json.dumps(body))


class FailingFor(httpx.AsyncBaseTransport):
    """Replays the fixtures, but answers `status` for the given CIKs' `endpoint` requests."""

    def __init__(
        self, fixtures: Path, ciks: set[int], status: int, endpoint: str = "submissions"
    ) -> None:
        self._replay = ReplayTransport(fixtures)
        prefix = "/api/xbrl/companyfacts" if endpoint == "companyfacts" else "/submissions"
        self._paths = {f"{prefix}/CIK{cik:010d}.json" for cik in ciks}
        self._status = status
        self.failed = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path in self._paths:
            self.failed += 1
            return httpx.Response(self._status, request=request)
        return await self._replay.handle_async_request(request)
