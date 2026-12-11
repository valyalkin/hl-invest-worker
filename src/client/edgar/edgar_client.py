"""The one SEC EDGAR client of a run (research R-102, R-104): four GET calls, shared rate limit,
retries, and one 10-minute pause on the SEC's 403 block before a second one ends the run."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import httpx
from pydantic import BaseModel, ValidationError

from client.edgar.errors import EdgarUnavailable, SecRateLimited
from client.edgar.payloads import CompanyFacts, Frame, Submissions, TickersFile, loads
from client.edgar.rate_limiter import RateLimiter
from client.edgar.replay_transport import ReplayTransport
from client.edgar.retry import send_with_retries
from config.edgar import EdgarSettings

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
DATA_URL = "https://data.sec.gov"
TIMEOUT_SECONDS = 30.0
RATE_LIMIT_PAUSE_SECONDS = 600.0

type Sleep = Callable[[float], Awaitable[None]]


def cik10(cik: int) -> str:
    return f"CIK{cik:010d}"


class EdgarClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        limiter: RateLimiter,
        sleep: Sleep = asyncio.sleep,
        pause_seconds: float = RATE_LIMIT_PAUSE_SECONDS,
    ) -> None:
        self._http = http
        self._limiter = limiter
        self._sleep = sleep
        self._pause_seconds = pause_seconds
        self._paused_once = False
        self._pause_lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def tickers(self) -> TickersFile:
        parsed = await self._get(TICKERS_URL, TickersFile, endpoint="tickers")
        if parsed is None:
            raise EdgarUnavailable("tickers", 404)
        return parsed

    async def public_float_frame(self, year: int, quarter: int) -> Frame | None:
        url = f"{DATA_URL}/api/xbrl/frames/dei/EntityPublicFloat/USD/CY{year}Q{quarter}I.json"
        return await self._get(url, Frame, endpoint="frames")

    async def submissions(self, cik: int) -> Submissions | None:
        url = f"{DATA_URL}/submissions/{cik10(cik)}.json"
        return await self._get(url, Submissions, endpoint="submissions", cik=cik)

    async def companyfacts(self, cik: int) -> CompanyFacts | None:
        url = f"{DATA_URL}/api/xbrl/companyfacts/{cik10(cik)}.json"
        return await self._get(url, CompanyFacts, endpoint="companyfacts", cik=cik)

    async def _get[T: BaseModel](
        self, url: str, model: type[T], *, endpoint: str, cik: int | None = None
    ) -> T | None:
        """The parsed body, or None for a 404 (no data for this company or quarter)."""

        async def send() -> httpx.Response:
            # Every attempt, retries included, takes a place in the shared rate window.
            async with self._limiter.slot():
                return await self._http.get(url)

        while True:
            try:
                response = await send_with_retries(send, endpoint=endpoint, cik=cik)
            except SecRateLimited:
                await self._pause_or_give_up()
                continue
            if response.status_code == httpx.codes.NOT_FOUND:
                return None
            try:
                return model.model_validate(loads(response.content))
            except (ValueError, ValidationError) as exc:
                raise EdgarUnavailable(
                    endpoint, response.status_code, "returned an unexpected body"
                ) from exc

    async def _pause_or_give_up(self) -> None:
        """The first 403 pauses every task for the SEC's ~10-minute block; a second one fails."""
        async with self._pause_lock:
            if self._paused_once:
                raise SecRateLimited("any")
            self._paused_once = True
            log.warning(
                "edgar_rate_limited", extra={"fields": {"pauseSeconds": self._pause_seconds}}
            )
            await self._sleep(self._pause_seconds)


def build_edgar_client(
    settings: EdgarSettings, transport: httpx.AsyncBaseTransport | None = None
) -> EdgarClient:
    """`replay` serves the fixture files; `live` the network with the SEC's required contact."""
    headers = {"Accept-Encoding": "gzip"}
    if settings.edgar_mode == "replay":
        transport = transport or ReplayTransport(settings.edgar_fixtures_dir)
    elif settings.sec_user_agent is not None:
        headers["User-Agent"] = settings.sec_user_agent.get_secret_value()
    http = httpx.AsyncClient(
        transport=transport,
        headers=headers,
        timeout=TIMEOUT_SECONDS,
        http1=True,
        http2=False,
        follow_redirects=False,
    )
    return EdgarClient(http, RateLimiter(settings.edgar_max_rps, settings.edgar_max_in_flight))
