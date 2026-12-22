"""The one EODHD client of a run (003 research R-201, R-204, R-222).

Every request is charged to the run's [CallBudget] before it is sent, at its R-201 cost, retries
included: a request that would cross the budget is never sent. Requests are throttled to
`EODHD_MAX_RPS` and retried up to 3 times with backoff on connection errors, 429 and 5xx. The key
is added to each request by an httpx request hook, so it never appears in a URL this code builds,
logs or stores.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import date
from http import HTTPStatus

import httpx
from pydantic import BaseModel, ValidationError

from client.edgar.rate_limiter import RateLimiter
from client.eodhd.call_budget import CallBudget
from client.eodhd.errors import EodhdUnavailable, NoProviderKey
from client.eodhd.payloads import (
    BulkBar,
    BulkDividend,
    BulkSplit,
    Dividend,
    EodBar,
    Split,
    SymbolRow,
    UserInfo,
    loads,
    parse_list,
)
from client.eodhd.redaction import TOKEN_PARAMETER, protect_url_loggers
from client.eodhd.replay_transport import ReplayTransport
from config.eodhd import EodhdSettings

log = logging.getLogger(__name__)

BASE_URL = "https://eodhd.com"
EXCHANGE = "US"
TIMEOUT_SECONDS = 60.0
MAX_RETRIES = 3
FIRST_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 8.0
# R-201: what EODHD charges per request.
SINGLE_COST = 1
BULK_COST = 100
FREE = 0

type Sleep = Callable[[float], Awaitable[None]]
type Jitter = Callable[[], float]


def _retryable(status: int) -> bool:
    return status == HTTPStatus.TOO_MANY_REQUESTS or status >= HTTPStatus.INTERNAL_SERVER_ERROR


def backoff_seconds(attempt: int, jitter: float) -> float:
    """Delay before retry [attempt] (1-based): 1, 2, 4 s (max 8), times a jitter in [0.5, 1]."""
    base: float = min(FIRST_DELAY_SECONDS * float(2 ** (attempt - 1)), MAX_DELAY_SECONDS)
    return base * (0.5 + jitter / 2)


class EodhdClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        limiter: RateLimiter,
        budget: CallBudget,
        sleep: Sleep = asyncio.sleep,
        jitter: Jitter = random.random,
    ) -> None:
        self._http = http
        self._limiter = limiter
        self._budget = budget
        self._sleep = sleep
        self._jitter = jitter

    @property
    def budget(self) -> CallBudget:
        return self._budget

    def use_budget(self, budget: CallBudget) -> None:
        """Set the run's allowance once it is known from [user] (R-204)."""
        self._budget = budget

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------------- endpoints

    async def user(self) -> UserInfo:
        body = await self.fetch_raw("/api/user", {}, cost=FREE, endpoint="user")
        if body is None:
            raise EodhdUnavailable("user", 404)
        return self._parse_one(UserInfo, body, "user")

    async def eod(self, symbol: str, from_: date, to: date) -> list[EodBar]:
        params = {"from": from_.isoformat(), "to": to.isoformat()}
        return await self._list(f"/api/eod/{symbol}", params, EodBar, "eod", symbol=symbol)

    async def splits(self, symbol: str) -> list[Split]:
        return await self._list(f"/api/splits/{symbol}", {}, Split, "splits", symbol=symbol)

    async def dividends(self, symbol: str) -> list[Dividend]:
        return await self._list(f"/api/div/{symbol}", {}, Dividend, "div", symbol=symbol)

    async def bulk_day(self, day: date) -> list[BulkBar]:
        return await self._bulk(day, None, BulkBar)

    async def bulk_splits(self, day: date) -> list[BulkSplit]:
        return await self._bulk(day, "splits", BulkSplit)

    async def bulk_dividends(self, day: date) -> list[BulkDividend]:
        return await self._bulk(day, "dividends", BulkDividend)

    async def symbol_list(self) -> list[SymbolRow]:
        return await self._list(
            f"/api/exchange-symbol-list/{EXCHANGE}", {}, SymbolRow, "symbol-list"
        )

    # --------------------------------------------------------------------------- helpers

    async def _bulk[T: BaseModel](self, day: date, kind: str | None, model: type[T]) -> list[T]:
        params = {"date": day.isoformat()} | ({"type": kind} if kind else {})
        endpoint = "bulk" if kind is None else f"bulk-{kind}"
        return await self._list(
            f"/api/eod-bulk-last-day/{EXCHANGE}",
            params,
            model,
            endpoint,
            cost=BULK_COST,
            day=day,
        )

    async def _list[T: BaseModel](
        self,
        path: str,
        params: dict[str, str],
        model: type[T],
        endpoint: str,
        *,
        cost: int = SINGLE_COST,
        symbol: str | None = None,
        day: date | None = None,
    ) -> list[T]:
        body = await self.fetch_raw(
            path, params, cost=cost, endpoint=endpoint, symbol=symbol, day=day
        )
        if body is None:
            return []
        try:
            return parse_list(model, body)
        except (ValueError, ValidationError) as exc:
            raise EodhdUnavailable(endpoint, 200, "returned an unexpected body") from exc

    @staticmethod
    def _parse_one[T: BaseModel](model: type[T], body: bytes, endpoint: str) -> T:
        try:
            return model.model_validate(loads(body))
        except (ValueError, ValidationError) as exc:
            raise EodhdUnavailable(endpoint, 200, "returned an unexpected body") from exc

    async def fetch_raw(
        self,
        path: str,
        params: dict[str, str],
        *,
        cost: int,
        endpoint: str,
        symbol: str | None = None,
        day: date | None = None,
    ) -> bytes | None:
        """The body, or None for a 404 (a symbol EODHD does not have)."""
        query = params | {"fmt": "json"}
        attempt = 0
        while True:
            if cost:
                self._budget.spend(cost)
            log.info(
                "eodhd_request",
                extra={
                    "fields": {
                        "endpoint": endpoint,
                        "path": path,
                        "symbol": symbol,
                        "date": None if day is None else day.isoformat(),
                        "cost": cost,
                        "attempt": attempt,
                    }
                },
            )
            status: int | None
            try:
                async with self._limiter.slot():
                    response = await self._http.get(path, params=query)
                status = response.status_code
            except httpx.TransportError:
                response, status = None, None
            if response is not None and status is not None and not _retryable(status):
                if status == HTTPStatus.NOT_FOUND:
                    return None
                if response.is_success:
                    return response.content
                raise EodhdUnavailable(endpoint, status, "was refused")
            if attempt == MAX_RETRIES:
                raise EodhdUnavailable(endpoint, status)
            attempt += 1
            delay = backoff_seconds(attempt, self._jitter())
            log.warning(
                "eodhd_request_retry",
                extra={
                    "fields": {
                        "endpoint": endpoint,
                        "status": status,
                        "attempt": attempt,
                        "delayMs": round(delay * 1000),
                    }
                },
            )
            await self._sleep(delay)


def _token_hook(token: str) -> Callable[[httpx.Request], Awaitable[None]]:
    async def add_token(request: httpx.Request) -> None:
        request.url = request.url.copy_merge_params({TOKEN_PARAMETER: token})

    return add_token


def build_eodhd_client(
    settings: EodhdSettings,
    budget: CallBudget,
    transport: httpx.AsyncBaseTransport | None = None,
) -> EodhdClient:
    """`replay` serves the fixture files with no key; `live` needs `EODHD_API_TOKEN`, or raises
    [NoProviderKey] so the job can end with `NO_PROVIDER_KEY` (FR-026)."""
    hooks: list[Callable[[httpx.Request], Awaitable[None]]] = []
    if settings.eodhd_mode == "replay":
        transport = transport or ReplayTransport(settings.eodhd_fixtures_dir)
    elif settings.eodhd_api_token is None:
        raise NoProviderKey
    else:
        token = settings.eodhd_api_token.get_secret_value()
        protect_url_loggers([token])
        hooks.append(_token_hook(token))
    http = httpx.AsyncClient(
        base_url=BASE_URL,
        transport=transport,
        event_hooks={"request": hooks},
        headers={"Accept-Encoding": "gzip"},
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
    )
    return EodhdClient(http, RateLimiter(settings.eodhd_max_rps, settings.eodhd_max_rps), budget)
