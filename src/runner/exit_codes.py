"""Process exit codes (contracts/worker-cli.md "Exit codes"). The CronJob sees only these."""

from model.domain.job_run import RunOutcome

OK = 0  # succeeded, or skipped because the same job is already running
FAILED = 1  # the run failed (recorded as FAILED when the database was reachable)
CONFIGURATION = 2  # invalid configuration, bad arguments or an unknown job
STOPPED = 143  # 128 + SIGTERM: stopped by the platform (recorded as FAILED)


def for_outcome(outcome: RunOutcome) -> int:
    match outcome:
        case RunOutcome.SUCCEEDED | RunOutcome.SKIPPED:
            return OK
        case RunOutcome.FAILED:
            return FAILED
        case RunOutcome.CANCELLED:
            return STOPPED
