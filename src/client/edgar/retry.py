"""Retries for one EDGAR request (research R-104): up to 4 retries with exponential backoff and
jitter from 1 s to 16 s on connection errors, 429 and 5xx. 404 is returned to the caller (a company
without data); any 403 raises [SecRateLimited] at once, whatever its body says."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from http import HTTPStatus

import httpx

from client.edgar.errors import EdgarUnavailable, SecRateLimited

log = logging.getLogger(__name__)

MAX_RETRIES = 4
FIRST_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 16.0

type Send = Callable[[], Awaitable[httpx.Response]]
type Sleep = Callable[[float], Awaitable[None]]
type Jitter = Callable[[], float]


def _retryable(status: int) -> bool:
    return status == HTTPStatus.TOO_MANY_REQUESTS or status >= HTTPStatus.INTERNAL_SERVER_ERROR


def backoff_seconds(attempt: int, jitter: float) -> float:
    """Delay before retry `attempt` (1-based): 1, 2, 4, 8 s (max 16), times a jitter in [0.5, 1]."""
    base: float = min(FIRST_DELAY_SECONDS * float(2 ** (attempt - 1)), MAX_DELAY_SECONDS)
    return base * (0.5 + jitter / 2)


async def send_with_retries(
    send: Send,
    *,
    endpoint: str,
    cik: int | None = None,
    sleep: Sleep = asyncio.sleep,
    jitter: Jitter = random.random,
) -> httpx.Response:
    """Returns a 2xx or 404 response; raises [SecRateLimited] or [EdgarUnavailable]."""
    attempt = 0
    while True:
        status: int | None
        try:
            response = await send()
            status = response.status_code
        except httpx.TransportError:
            response, status = None, None
        if status == HTTPStatus.FORBIDDEN:
            raise SecRateLimited(endpoint)
        if response is not None and status is not None and not _retryable(status):
            if status == HTTPStatus.NOT_FOUND or response.is_success:
                return response
            raise EdgarUnavailable(endpoint, status)
        if attempt == MAX_RETRIES:
            raise EdgarUnavailable(endpoint, status)
        attempt += 1
        delay = backoff_seconds(attempt, jitter())
        log.warning(
            "edgar_request_retry",
            extra={
                "fields": {
                    "endpoint": endpoint,
                    "cik": cik,
                    "status": status,
                    "attempt": attempt,
                    "delayMs": round(delay * 1000),
                }
            },
        )
        await sleep(delay)
