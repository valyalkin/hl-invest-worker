"""The jobs this worker can run, by name. A new job is an entry here plus a `jobs` row inserted by
a backend migration; the CLI refuses a name that lacks either."""

from collections.abc import Callable

from config.settings import Settings
from service.heartbeat.heartbeat_job import HeartbeatJob
from service.job_run.job_run_service import JobCallable

type JobFactory = Callable[[Settings], JobCallable]

JOBS: dict[str, JobFactory] = {
    "heartbeat": lambda settings: HeartbeatJob(settings.app.heartbeat_delay_seconds),
}
