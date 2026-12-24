"""`python -m main run <job-name>` (contracts/worker-cli.md "Command" and "Run lifecycle").

1. Parse and check the job name against the registry (exit 2 before any connection).
2. Load and validate settings (exit 2, naming the variable).
3. Look up the job's `jobs` row (unreachable database: exit 1; no row: exit 2).
4-8. Run it under the job's lock and record it (job_run_service), mapping the outcome to an exit
code. SIGTERM/SIGINT cancel the run: it is recorded FAILED and the process exits 143.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence

from config.settings import ConfigurationError, Settings
from error.exceptions import WorkerException
from model.domain.job_run import RunOutcome
from runner import exit_codes
from runner.dependencies import Dependencies, build
from runner.logging_setup import configure_logging
from runner.registry import JOBS
from runner.signals import cancel_on_stop_signal

log = logging.getLogger(__name__)


class _ArgumentError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _ArgumentError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m main", description="Run one HL Invest worker job.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run a job once")
    run.add_argument("job", help=f"job name, one of: {', '.join(sorted(JOBS))}")
    return parser


async def main(
    argv: Sequence[str],
    load_settings: Callable[[], Settings] = Settings.load,
    build_dependencies: Callable[[Settings], Dependencies] = build,
) -> int:
    try:
        job_name: str = _parser().parse_args(argv).job
    except _ArgumentError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201 - before logging is configured
        return exit_codes.CONFIGURATION
    if job_name not in JOBS:
        print(f"error: Unknown job {job_name!r}", file=sys.stderr)  # noqa: T201
        return exit_codes.CONFIGURATION
    try:
        settings = load_settings()
    except ConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201
        return exit_codes.CONFIGURATION

    token = settings.eodhd.eodhd_api_token
    configure_logging(
        settings.logging.level, secrets=[] if token is None else [token.get_secret_value()]
    )
    dependencies = build_dependencies(settings)
    try:
        return await _run(job_name, settings, dependencies)
    finally:
        await dependencies.close()


async def _run(job_name: str, settings: Settings, dependencies: Dependencies) -> int:
    try:
        async with dependencies.database.unit_of_work() as uow:
            job = await uow.jobs.get(job_name)
    except WorkerException as exc:
        log.error(
            "job_run_not_started", extra={"fields": {"job": job_name, "reason": exc.safe_message}}
        )
        return exit_codes.FAILED
    if job is None:
        log.error(
            "job_run_not_started",
            extra={"fields": {"job": job_name, "reason": "Unknown job: no jobs row"}},
        )
        return exit_codes.CONFIGURATION

    try:
        execute = JOBS[job_name](settings, dependencies)
    except ConfigurationError as exc:
        log.error("job_run_not_started", extra={"fields": {"job": job_name, "reason": str(exc)}})
        return exit_codes.CONFIGURATION
    task = asyncio.ensure_future(dependencies.job_runs.run(job, execute))
    with cancel_on_stop_signal(task):
        try:
            outcome = await task
        except asyncio.CancelledError:
            outcome = RunOutcome.CANCELLED
        except WorkerException as exc:
            log.error(
                "job_run_aborted", extra={"fields": {"job": job_name, "reason": exc.safe_message}}
            )
            outcome = RunOutcome.FAILED
    return exit_codes.for_outcome(outcome)
