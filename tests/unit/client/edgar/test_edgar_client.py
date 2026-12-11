"""The EDGAR client: URLs, headers, 404s, the 403 pause, and replay mode without the network."""

import json
import logging
import socket
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from client.edgar.edgar_client import (
    EdgarClient,
    build_edgar_client,
    cik10,
    recent_frame_quarters,
)
from client.edgar.errors import EdgarUnavailable, SecRateLimited
from client.edgar.rate_limiter import RateLimiter
from config.edgar import EdgarSettings

AGENT = "HL Invest ops-contact@example.org"
SUBMISSIONS = {
    "cik": "320193",
    "name": "Apple Inc.",
    "entityType": "operating",
    "sic": "3571",
    "sicDescription": "Electronic Computers",
    "fiscalYearEnd": "0927",
    "filings": {"recent": {"accessionNumber": [], "form": [], "filingDate": [], "reportDate": []}},
}


class Recorder:
    """A MockTransport handler that answers from a script and records every request."""

    def __init__(self, *responses: tuple[int, object]) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return httpx.Response(status, json=body)


def live(handler: Recorder) -> EdgarClient:
    settings = EdgarSettings(edgar_mode="live", sec_user_agent=SecretStr(AGENT))
    return build_edgar_client(settings, transport=httpx.MockTransport(handler))


def test_cik_is_padded_to_ten_digits() -> None:
    assert cik10(320193) == "CIK0000320193"


def test_the_frames_read_are_the_quarters_ended_before_today() -> None:
    assert recent_frame_quarters(date(2026, 12, 11), 8) == [
        (2026, 3),
        (2026, 2),
        (2026, 1),
        (2025, 4),
        (2025, 3),
        (2025, 2),
        (2025, 1),
        (2024, 4),
    ]
    assert recent_frame_quarters(date(2026, 1, 1), 1) == [(2025, 4)]


async def test_live_requests_carry_the_contact_and_gzip_and_hit_the_sec_urls() -> None:
    handler = Recorder((200, SUBMISSIONS), (200, {"data": []}), (200, {"cik": 320193, "facts": {}}))
    client = live(handler)

    submissions = await client.submissions(320193)
    await client.public_float_frame(2024, 2)
    await client.companyfacts(320193)

    assert submissions is not None
    assert submissions.sic == 3571
    urls = [str(r.url) for r in handler.requests]
    assert urls[0] == "https://data.sec.gov/submissions/CIK0000320193.json"
    assert (
        urls[1] == "https://data.sec.gov/api/xbrl/frames/dei/EntityPublicFloat/USD/CY2024Q2I.json"
    )
    assert urls[2] == "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    assert handler.requests[0].headers["User-Agent"] == AGENT
    assert handler.requests[0].headers["Accept-Encoding"] == "gzip"
    await client.aclose()


async def test_a_404_is_no_data() -> None:
    client = live(Recorder((404, {})))

    assert await client.submissions(1) is None
    assert await client.companyfacts(1) is None
    assert await client.public_float_frame(2020, 1) is None


async def test_a_missing_tickers_file_is_unavailable() -> None:
    with pytest.raises(EdgarUnavailable):
        await live(Recorder((404, {}))).tickers()


async def test_an_unparseable_body_is_unavailable() -> None:
    with pytest.raises(EdgarUnavailable):
        await live(Recorder((200, {"unexpected": True}))).submissions(320193)


def pausing_client(handler: Recorder, pauses: list[float]) -> EdgarClient:
    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return EdgarClient(http, RateLimiter(10, 4), sleep=sleep, pause_seconds=600)


async def test_the_first_403_pauses_ten_minutes_then_retries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pauses: list[float] = []
    caplog.set_level(logging.WARNING)
    client = pausing_client(Recorder((403, {}), (200, SUBMISSIONS)), pauses)

    assert await client.submissions(320193) is not None
    assert pauses == [600]
    assert any(r.message == "edgar_rate_limited" for r in caplog.records)


async def test_a_second_403_ends_the_run() -> None:
    pauses: list[float] = []
    client = pausing_client(Recorder((403, {})), pauses)

    with pytest.raises(SecRateLimited) as raised:
        await client.submissions(320193)

    assert pauses == [600]
    assert raised.value.safe_message == "SEC rate limit reached"


async def test_replay_mode_serves_fixture_files_and_never_opens_a_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "submissions").mkdir()
    (tmp_path / "submissions" / "CIK0000320193.json").write_text(json.dumps(SUBMISSIONS))
    (tmp_path / "tickers").mkdir()
    (tmp_path / "tickers" / "company_tickers_exchange.json").write_text(
        json.dumps(
            {"fields": ["cik", "name", "ticker", "exchange"], "data": [[1, "A", "A", "NYSE"]]}
        )
    )

    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("replay mode opened a socket")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    client = build_edgar_client(EdgarSettings(edgar_mode="replay", edgar_fixtures_dir=tmp_path))

    submissions = await client.submissions(320193)
    tickers = await client.tickers()

    assert submissions is not None
    assert submissions.name == "Apple Inc."
    assert [row.ticker for row in tickers.rows()] == ["A"]
    assert await client.submissions(999) is None
    assert await client.companyfacts(320193) is None
    assert await client.public_float_frame(2024, 2) is None
    await client.aclose()


async def test_replay_never_sends_the_user_agent(tmp_path: Path) -> None:
    settings = EdgarSettings(edgar_mode="replay", edgar_fixtures_dir=tmp_path)
    handler = Recorder((404, {}))

    client = build_edgar_client(settings, transport=httpx.MockTransport(handler))
    await client.submissions(1)

    assert "User-Agent" not in handler.requests[0].headers or AGENT not in str(
        handler.requests[0].headers
    )
