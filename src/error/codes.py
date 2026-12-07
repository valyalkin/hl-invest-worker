"""The fixed failure reasons a run can record (contracts/worker-cli.md, data-model.md)."""

# A RUNNING row left by a run that was killed before it could record anything.
INTERRUPTED = "Interrupted before finishing"
# SIGTERM/SIGINT: the CronJob deadline, a node drain, `docker stop`, Ctrl-C.
STOPPED = "Stopped by the platform"
# The database could not be reached or answered with a connection error.
DATABASE_UNAVAILABLE = "database unavailable"
# `failure_reason varchar(500)`.
MAX_REASON_LENGTH = 500


def unexpected(display_name: str) -> str:
    """The reason for an exception nobody anticipated: names the job, says nothing else."""
    return f"{display_name} failed: unexpected error"


def truncate(reason: str) -> str:
    return reason if len(reason) <= MAX_REASON_LENGTH else reason[: MAX_REASON_LENGTH - 1] + "…"
