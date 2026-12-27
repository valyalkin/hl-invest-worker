"""`python -m main run <job-name>` (contracts/worker-cli.md "Command" and "Run lifecycle").

1. Parse and check the job name against the registry (exit 2 before any connection).
2. Load and validate settings (exit 2, naming the variable).
3. Look up the job's `jobs` row (unreachable database: exit 1; no row: exit 2).
4-8. Run it under the job's lock and record it (job_run_service), mapping the outcome to an exit
code. SIGTERM/SIGINT cancel the run: it is recorded FAILED and the process exits 143.

`python -m main recalculate-company-measures --cik N [--cik N ...] [--dry-run]` writes the named
companies' market measures again after a rules fix ("Recalculating company measures"). It holds
the `prices-daily` lock, logs one event per company, and is not a job run.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from config.settings import ConfigurationError, Settings
from error.exceptions import WorkerException
from model.domain.job_run import RunOutcome
from model.domain.recalculation import CompanyRecalculated, LatestCap
from model.rules.market_rules import load_market_rules
from runner import exit_codes
from runner.dependencies import Dependencies, build
from runner.logging_setup import configure_logging
from runner.registry import JOBS
from runner.signals import cancel_on_stop_signal
from service.measures.recalculation import CompanyRecalculation, UnknownCompaniesError

log = logging.getLogger(__name__)

RECALCULATE = "recalculate-company-measures"
# Never overlaps the job that writes measures every night.
RECALCULATION_LOCK = "prices-daily"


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
    recalculate = commands.add_parser(
        RECALCULATE, help="write companies' market measures again after a rules fix"
    )
    recalculate.add_argument(
        "--cik", type=int, action="append", required=True, help="a company's CIK; repeatable"
    )
    recalculate.add_argument(
        "--dry-run", action="store_true", help="report the current values, change nothing"
    )
    return parser


async def main(
    argv: Sequence[str],
    load_settings: Callable[[], Settings] = Settings.load,
    build_dependencies: Callable[[Settings], Dependencies] = build,
) -> int:
    try:
        args = _parser().parse_args(argv)
    except _ArgumentError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201 - before logging is configured
        return exit_codes.CONFIGURATION
    if args.command == RECALCULATE:
        return await _recalculate_command(
            args.cik, load_settings, build_dependencies, dry_run=args.dry_run
        )
    job_name: str = args.job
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


async def _recalculate_command(
    ciks: Sequence[int],
    load_settings: Callable[[], Settings],
    build_dependencies: Callable[[Settings], Dependencies],
    *,
    dry_run: bool,
) -> int:
    try:
        settings = load_settings()
        rules = load_market_rules(settings.edgar.rules_dir)
    except ConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201
        return exit_codes.CONFIGURATION
    token = settings.eodhd.eodhd_api_token
    configure_logging(
        settings.logging.level, secrets=[] if token is None else [token.get_secret_value()]
    )
    dependencies = build_dependencies(settings)
    try:
        recalculation = CompanyRecalculation(
            rules, dependencies.database.unit_of_work, lambda: datetime.now(UTC)
        )
        return await _recalculate(recalculation, ciks, dependencies, dry_run=dry_run)
    finally:
        await dependencies.close()


async def _recalculate(
    recalculation: CompanyRecalculation,
    ciks: Sequence[int],
    dependencies: Dependencies,
    *,
    dry_run: bool,
) -> int:
    fields: dict[str, object] = {
        "rules": recalculation.rule_set_version,
        "ciks": sorted(set(ciks)),
        "dryRun": dry_run,
    }
    try:
        async with dependencies.lock.hold(RECALCULATION_LOCK) as acquired:
            if not acquired:
                log.error(
                    "recalculation_not_started",
                    extra={"fields": fields | {"reason": f"{RECALCULATION_LOCK} is running"}},
                )
                return exit_codes.FAILED
            log.info("recalculation_started", extra={"fields": fields})
            results = await recalculation.run(ciks, dry_run=dry_run)
    except UnknownCompaniesError as exc:
        log.error("recalculation_not_started", extra={"fields": fields | {"reason": str(exc)}})
        return exit_codes.CONFIGURATION
    except WorkerException as exc:
        log.error("recalculation_failed", extra={"fields": fields | {"reason": exc.safe_message}})
        return exit_codes.FAILED
    for result in results:
        log.info("company_recalculated", extra={"fields": _result_fields(result)})
    log.info(
        "recalculation_finished",
        extra={
            "fields": fields
            | {
                "companies": len(results),
                "deleted": sum(r.deleted for r in results),
                "written": sum(r.written for r in results),
                "waiting": sum(r.waiting for r in results),
            }
        },
    )
    return exit_codes.OK


def _cap_fields(cap: LatestCap | None) -> dict[str, object] | None:
    if cap is None:
        return None
    return {
        "marketCap": None if cap.market_cap is None else str(cap.market_cap),
        "partial": cap.partial,
        "assumed": cap.assumed,
        "tradeDate": cap.trade_date.isoformat(),
    }


def _result_fields(result: CompanyRecalculated) -> dict[str, object]:
    shown = result.after or result.before
    return {
        "cik": result.cik,
        "ticker": None if shown is None else shown.ticker,
        "before": _cap_fields(result.before),
        "after": _cap_fields(result.after),
        "deleted": result.deleted,
        "written": result.written,
        "waiting": result.waiting,
    }
