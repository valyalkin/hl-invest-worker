"""The Frankfurter client of an `fx-daily` run (003 research R-215). Free and keyless.

One request covers a whole date range. Connection errors, 429 and 5xx are retried up to 3 times
with backoff; anything still failing, or a body that is not a time series, is
[FxProviderUnavailable].
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import date
from http import HTTPStatus

import httpx
from pydantic import ValidationError

from client.frankfurter.payloads import parse_time_series, rows
from client.frankfurter.replay_transport import ReplayTransport
from config.fx import FxSettings
from error.exceptions import SystemException
from model.domain.fx_rate import FxRow

log = logging.getLogger(__name__)

BASE_URL = "https://api.frankfurter.dev"
BASE = "EUR"
USER_AGENT = "hl-invest-worker"
TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 3

type Sleep = Callable[[float], Awaitable[None]]
type Jitter = Callable[[], float]


class FxProviderUnavailable(SystemException):
    def __init__(self, status: int | None, problem: str = "failed after retries") -> None:
        details = {"endpoint": "timeseries"} | ({"status": status} if status is not None else {})
        super().__init__(
            f"Frankfurter time series {problem} (status {status})",
            details,
            "FX provider unavailable",
        )


def _retryable(status: int) -> bool:
    return status == HTTPStatus.TOO_MANY_REQUESTS or status >= HTTPStatus.INTERNAL_SERVER_ERROR


class FrankfurterClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = random.random,
    ) -> None:
        self._http = http
        self._sleep = sleep
        self._jitter = jitter

    async def aclose(self) -> None:
        await self._http.aclose()

    async def rates(self, start: date, end: date, quotes: frozenset[str]) -> list[FxRow]:
        """Every ECB rate for [quotes] published from [start] to [end], both included."""
        path = f"/v1/{start.isoformat()}..{end.isoformat()}"
        params = {"base": BASE, "symbols": ",".join(sorted(quotes))}
        body = await self._get(path, params)
        try:
            series = parse_time_series(body)
        except (ValidationError, ValueError) as exc:
            raise FxProviderUnavailable(HTTPStatus.OK, "returned an unexpected body") from exc
        if series.base != BASE:
            raise FxProviderUnavailable(HTTPStatus.OK, "returned another base currency")
        return [row for row in rows(series, quotes) if start <= row.rate_date <= end]

    async def _get(self, path: str, params: dict[str, str]) -> bytes:
        status: int | None = None
        for attempt in range(1, MAX_RETRIES + 2):
            try:
                response = await self._http.get(path, params=params)
            except httpx.TransportError:
                status = None
            else:
                status = response.status_code
                if status == HTTPStatus.OK:
                    return response.content
                if not _retryable(status):
                    raise FxProviderUnavailable(status, "was refused")
            if attempt <= MAX_RETRIES:
                delay = min(2.0 ** (attempt - 1), 8.0) * (0.5 + self._jitter() / 2)
                log.warning(
                    "fx_request_retry",
                    extra={"fields": {"attempt": attempt, "status": status}},
                )
                await self._sleep(delay)
        raise FxProviderUnavailable(status)


def build_frankfurter_client(settings: FxSettings) -> FrankfurterClient:
    transport = ReplayTransport(settings.fx_fixtures_dir) if settings.fx_mode == "replay" else None
    http = httpx.AsyncClient(
        base_url=BASE_URL,
        transport=transport,
        timeout=TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    return FrankfurterClient(http)
