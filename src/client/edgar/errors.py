"""How SEC EDGAR failures reach a job. Safe messages only: no URL query, host or user agent."""

from error.exceptions import SystemException

RATE_LIMIT_REASON = "SEC rate limit reached"


class SecRateLimited(SystemException):
    """The SEC answered 403: its fair-access block (research R-104). The body is never read."""

    def __init__(self, endpoint: str) -> None:
        super().__init__(
            f"SEC EDGAR refused {endpoint} with 403", {"endpoint": endpoint}, RATE_LIMIT_REASON
        )


class EdgarUnavailable(SystemException):
    """A request still failed after every retry (connection error, 429 or 5xx), or answered with
    a body that is not the expected shape."""

    def __init__(
        self, endpoint: str, status: int | None, problem: str = "failed after retries"
    ) -> None:
        details = {"endpoint": endpoint} | ({"status": status} if status is not None else {})
        super().__init__(
            f"SEC EDGAR {endpoint} {problem} (status {status})",
            details,
            "SEC EDGAR unavailable",
        )
