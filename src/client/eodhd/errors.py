"""How EODHD failures reach a job. Safe messages only: never a URL query, host or the key."""

from error.exceptions import SystemException, WorkerException


class NoProviderKey(WorkerException):
    """`EODHD_MODE=live` without `EODHD_API_TOKEN`: the price work is skipped and the run ends
    `SUCCEEDED` with `NO_PROVIDER_KEY` (FR-026). Not a failure."""

    def __init__(self) -> None:
        super().__init__("No EODHD API key is configured", {}, "No price provider key")


class EodhdUnavailable(SystemException):
    """A request still failed after every retry (connection error, 429 or 5xx), was refused
    (401/403), or answered with a body that is not the expected shape."""

    def __init__(
        self, endpoint: str, status: int | None, problem: str = "failed after retries"
    ) -> None:
        details = {"endpoint": endpoint} | ({"status": status} if status is not None else {})
        super().__init__(
            f"EODHD {endpoint} {problem} (status {status})", details, "Price provider unavailable"
        )
