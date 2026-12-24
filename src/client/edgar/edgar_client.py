"""The one SEC EDGAR client of a run (research R-102, R-104): GET calls with a shared rate limit,
retries, and one 10-minute pause on the SEC's 403 block before a second one ends the run.

003 adds shares-outstanding frames (R-214) and the filing archive, for the cover-page class facts
of full XBRL instances (R-211)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date

import httpx
from pydantic import BaseModel, ValidationError

from client.edgar.errors import EdgarUnavailable, SecRateLimited
from client.edgar.payloads import (
    CompanyFacts,
    FilingIndex,
    Frame,
    Submissions,
    TickersFile,
    loads,
)
from client.edgar.rate_limiter import RateLimiter
from client.edgar.replay_transport import ReplayTransport
from client.edgar.retry import send_with_retries
from config.edgar import EdgarSettings

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
DATA_URL = "https://data.sec.gov"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data"
TIMEOUT_SECONDS = 30.0
RATE_LIMIT_PAUSE_SECONDS = 600.0

type Sleep = Callable[[float], Awaitable[None]]


def cik10(cik: int) -> str:
    return f"CIK{cik:010d}"


def recent_frame_quarters(today: date, count: int) -> list[tuple[int, int]]:
    """The `count` calendar quarters that ended before `today`, newest first: the public-float
    frames to read (each company appears only in the frame of its own fiscal Q2 end, R-102)."""
    year, quarter = today.year, (today.month - 1) // 3 + 1
    quarters = []
    for _ in range(count):
        quarter -= 1
        if quarter == 0:
            year, quarter = year - 1, 4
        quarters.append((year, quarter))
    return quarters


def frame_url(year: int, quarter: int) -> str:
    return f"{DATA_URL}/api/xbrl/frames/dei/EntityPublicFloat/USD/CY{year}Q{quarter}I.json"


def shares_frame_url(year: int, quarter: int) -> str:
    return (
        f"{DATA_URL}/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/"
        f"CY{year}Q{quarter}I.json"
    )


def filing_index_url(cik: int, accession: str) -> str:
    return f"{ARCHIVES_URL}/{cik}/{accession.replace('-', '')}/index.json"


def filing_document_url(cik: int, accession: str, name: str) -> str:
    return f"{ARCHIVES_URL}/{cik}/{accession.replace('-', '')}/{name}"


def submissions_url(cik: int) -> str:
    return f"{DATA_URL}/submissions/{cik10(cik)}.json"


def companyfacts_url(cik: int) -> str:
    return f"{DATA_URL}/api/xbrl/companyfacts/{cik10(cik)}.json"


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
        return await self._get(frame_url(year, quarter), Frame, endpoint="frames")

    async def shares_outstanding_frame(self, year: int, quarter: int) -> Frame | None:
        """Non-dimensional `dei:EntityCommonStockSharesOutstanding` of every filer for a quarter
        (R-214): a newcomer's market-cap estimate. Multi-class filers report per class and are
        absent; their float still makes them candidates."""
        return await self._get(shares_frame_url(year, quarter), Frame, endpoint="frames")

    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None:
        return await self._get(
            filing_index_url(cik, accession), FilingIndex, endpoint="archives", cik=cik
        )

    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None:
        return await self.fetch_raw(
            filing_document_url(cik, accession, name), endpoint="archives", cik=cik
        )

    async def submissions(self, cik: int) -> Submissions | None:
        return await self._get(submissions_url(cik), Submissions, endpoint="submissions", cik=cik)

    async def companyfacts(self, cik: int) -> CompanyFacts | None:
        return await self._get(
            companyfacts_url(cik), CompanyFacts, endpoint="companyfacts", cik=cik
        )

    async def fetch_raw(self, url: str, *, endpoint: str, cik: int | None = None) -> bytes | None:
        """The response body, or None for a 404 (no data for this company or quarter)."""

        async def send() -> httpx.Response:
            # Every attempt, retries included, takes a place in the shared rate window.
            async with self._limiter.slot():
                return await self._http.get(url)

        while True:
            try:
                response = await send_with_retries(
                    send, endpoint=endpoint, cik=cik, sleep=self._sleep
                )
            except SecRateLimited:
                await self._pause_or_give_up()
                continue
            return None if response.status_code == httpx.codes.NOT_FOUND else response.content

    async def _get[T: BaseModel](
        self, url: str, model: type[T], *, endpoint: str, cik: int | None = None
    ) -> T | None:
        body = await self.fetch_raw(url, endpoint=endpoint, cik=cik)
        if body is None:
            return None
        try:
            return model.model_validate(loads(body))
        except (ValueError, ValidationError) as exc:
            raise EdgarUnavailable(endpoint, 200, "returned an unexpected body") from exc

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
