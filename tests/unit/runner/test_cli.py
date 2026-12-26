"""The CLI's argument, configuration and exit-code contract (contracts/worker-cli.md)."""

import asyncio
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest

from config.settings import ConfigurationError, Settings
from error.exceptions import SystemException
from model.domain.job import Job
from model.domain.job_run import RunOutcome
from runner import cli, exit_codes
from runner.dependencies import Dependencies, build
from service.job_run.job_run_service import JobCallable
from tests.support.fakes import HEARTBEAT
from tests.support.settings import make_settings


@dataclass
class FakeJobs:
    job: Job | None
    error: Exception | None = None

    async def get(self, name: str) -> Job | None:
        if self.error:
            raise self.error
        return self.job


@dataclass
class FakeUow:
    jobs: FakeJobs


@dataclass
class FakeDatabase:
    jobs: FakeJobs

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncIterator[FakeUow]:
        yield FakeUow(self.jobs)


@dataclass
class FakeJobRuns:
    outcome: RunOutcome = RunOutcome.SUCCEEDED
    error: Exception | None = None
    wait: bool = False
    started: asyncio.Event = field(default_factory=asyncio.Event)

    async def run(self, job: Job, execute: JobCallable) -> RunOutcome:
        self.started.set()
        if self.wait:
            await asyncio.sleep(60)
        if self.error:
            raise self.error
        return self.outcome


@dataclass
class FakeDependencies:
    database: FakeDatabase
    job_runs: FakeJobRuns
    closed: bool = False

    async def close(self) -> None:
        self.closed = True


def fake(job: Job | None = HEARTBEAT, **runs: object) -> FakeDependencies:
    return FakeDependencies(FakeDatabase(FakeJobs(job)), FakeJobRuns(**runs))  # type: ignore[arg-type]


async def run_cli(argv: list[str], dependencies: FakeDependencies) -> int:
    return await cli.main(
        argv,
        load_settings=make_settings,
        build_dependencies=lambda _settings: dependencies,  # type: ignore[arg-type,return-value]
    )


def never_build(_settings: Settings) -> Dependencies:
    raise AssertionError("no database may be touched")


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (RunOutcome.SUCCEEDED, 0),
        (RunOutcome.SKIPPED, 0),
        (RunOutcome.FAILED, 1),
        (RunOutcome.CANCELLED, 143),
    ],
)
def test_outcomes_map_to_exit_codes(outcome: RunOutcome, code: int) -> None:
    assert exit_codes.for_outcome(outcome) == code


async def test_run_heartbeat_dispatches_and_closes() -> None:
    dependencies = fake()

    assert await run_cli(["run", "heartbeat"], dependencies) == 0
    assert dependencies.job_runs.started.is_set()
    assert dependencies.closed


async def test_a_failed_run_exits_1() -> None:
    assert await run_cli(["run", "heartbeat"], fake(outcome=RunOutcome.FAILED)) == 1


async def test_an_unknown_job_exits_2_before_any_connection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = await cli.main(
        ["run", "prices"], load_settings=make_settings, build_dependencies=never_build
    )

    assert code == 2
    assert "Unknown job" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["run"],
        ["walk", "heartbeat"],
        ["recalculate-company-measures"],
        ["recalculate-company-measures", "--cik", "META"],
    ],
)
async def test_bad_arguments_exit_2(argv: list[str]) -> None:
    assert await cli.main(argv, load_settings=make_settings, build_dependencies=never_build) == 2


async def test_missing_settings_exit_2_naming_the_variable(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken() -> Settings:
        raise ConfigurationError("Invalid configuration: DATABASE_HOST: Field required")

    code = await cli.main(
        ["run", "heartbeat"], load_settings=broken, build_dependencies=never_build
    )

    assert code == 2
    assert "DATABASE_HOST" in capsys.readouterr().err


async def test_a_job_without_a_jobs_row_exits_2() -> None:
    dependencies = fake(job=None)

    assert await run_cli(["run", "heartbeat"], dependencies) == 2
    assert not dependencies.job_runs.started.is_set()


async def test_an_unreachable_database_exits_1() -> None:
    dependencies = fake()
    dependencies.database.jobs.error = SystemException(
        "refused", safe_message="database unavailable"
    )

    assert await run_cli(["run", "heartbeat"], dependencies) == 1
    assert dependencies.closed


async def test_a_database_failure_during_the_run_exits_1() -> None:
    assert await run_cli(["run", "heartbeat"], fake(error=SystemException("lost"))) == 1


async def test_sigterm_cancels_the_run_and_exits_143() -> None:
    dependencies = fake(wait=True)
    main = asyncio.ensure_future(run_cli(["run", "heartbeat"], dependencies))
    await dependencies.job_runs.started.wait()

    signal.raise_signal(signal.SIGTERM)

    assert await asyncio.wait_for(main, 5) == 143


def test_the_composition_root_builds_without_connecting() -> None:
    dependencies = build(make_settings())

    assert dependencies.job_runs is not None
    asyncio.run(dependencies.close())
