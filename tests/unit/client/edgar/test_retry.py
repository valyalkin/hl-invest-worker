"""Retry policy for one EDGAR request (research R-104)."""

import json
import logging

import httpx
import pytest

from client.edgar.errors import EdgarUnavailable, SecRateLimited
from client.edgar.retry import MAX_RETRIES, backoff_seconds, send_with_retries
from runner.logging_setup import JsonFormatter

REQUEST = httpx.Request("GET", "https://data.sec.gov/submissions/CIK0000320193.json")


class Script:
    """Answers with the given statuses in order (None = a connection error)."""

    def __init__(self, *statuses: int | None) -> None:
        self.statuses = list(statuses)
        self.calls = 0
        self.slept: list[float] = []

    async def send(self) -> httpx.Response:
        status = self.statuses[self.calls]
        self.calls += 1
        if status is None:
            raise httpx.ConnectError("refused", request=REQUEST)
        return httpx.Response(status, request=REQUEST, text="ignored body")

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


async def run(script: Script) -> httpx.Response:
    return await send_with_retries(
        script.send, endpoint="submissions", cik=320193, sleep=script.sleep, jitter=lambda: 1.0
    )


async def test_a_success_is_returned_at_once() -> None:
    script = Script(200)

    assert (await run(script)).status_code == 200
    assert script.slept == []


@pytest.mark.parametrize("failure", [None, 429, 500, 503])
async def test_transient_failures_are_retried_with_exponential_backoff(
    failure: int | None,
) -> None:
    script = Script(failure, failure, failure, 200)

    assert (await run(script)).status_code == 200
    assert script.slept == [1.0, 2.0, 4.0]


async def test_after_four_retries_the_request_is_unavailable() -> None:
    script = Script(*([503] * (MAX_RETRIES + 1)))

    with pytest.raises(EdgarUnavailable) as raised:
        await run(script)

    assert script.calls == MAX_RETRIES + 1
    assert script.slept == [1.0, 2.0, 4.0, 8.0]
    assert raised.value.safe_message == "SEC EDGAR unavailable"


async def test_a_404_is_returned_without_retrying() -> None:
    script = Script(404)

    assert (await run(script)).status_code == 404
    assert script.calls == 1


async def test_any_403_is_the_rate_limit_whatever_its_body() -> None:
    script = Script(403, 200)

    with pytest.raises(SecRateLimited) as raised:
        await run(script)

    assert script.calls == 1
    assert raised.value.safe_message == "SEC rate limit reached"


async def test_another_client_error_is_not_retried() -> None:
    script = Script(400)

    with pytest.raises(EdgarUnavailable):
        await run(script)
    assert script.calls == 1


def test_backoff_grows_to_16_seconds_with_jitter_between_half_and_full() -> None:
    assert [backoff_seconds(n, 1.0) for n in range(1, 7)] == [1, 2, 4, 8, 16, 16]
    assert backoff_seconds(3, 0.0) == 2.0


async def test_each_retry_is_logged_without_the_url_or_user_agent(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)

    await run(Script(500, 200))

    event = json.loads(JsonFormatter().format(caplog.records[0]))
    assert event | {"timestamp": None} == event | {
        "event": "edgar_request_retry",
        "endpoint": "submissions",
        "cik": 320193,
        "status": 500,
        "attempt": 1,
        "delayMs": 1000,
        "timestamp": None,
    }
    assert "data.sec.gov" not in caplog.text
