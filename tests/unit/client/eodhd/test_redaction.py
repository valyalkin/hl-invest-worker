"""The EODHD key never reaches a log line or a stored URL (T020, research R-222)."""

import json
import logging

import httpx
import pytest

from client.eodhd.redaction import SecretRedactionFilter, redact_params, redact_text, redact_url
from runner.logging_setup import configure_logging

TOKEN = "tok-test-not-a-real-key"


def test_a_url_loses_only_its_token() -> None:
    url = f"https://eodhd.com/api/eod/AAPL.US?from=2007-01-01&api_token={TOKEN}&fmt=json"

    redacted = redact_url(url)

    assert TOKEN not in redacted
    assert "api_token" not in redacted
    assert redacted == "https://eodhd.com/api/eod/AAPL.US?from=2007-01-01&fmt=json"


def test_a_url_with_only_a_token_loses_its_query() -> None:
    assert redact_url(httpx.URL(f"https://eodhd.com/api/user?api_token={TOKEN}")) == (
        "https://eodhd.com/api/user"
    )


def test_query_params_lose_the_token() -> None:
    assert redact_params({"api_token": TOKEN, "fmt": "json"}) == {"fmt": "json"}


def test_text_loses_known_secrets_and_any_token_value() -> None:
    text = f"GET /api/div/KO.US?api_token=other-value&fmt=json failed for {TOKEN}"

    redacted = redact_text(text, [TOKEN])

    assert TOKEN not in redacted
    assert "other-value" not in redacted
    assert "api_token=***" in redacted


def test_the_filter_redacts_messages_args_and_fields(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", secrets=[TOKEN])
    log = logging.getLogger("test.redaction")

    log.info("request %s", f"https://eodhd.com/api/user?api_token={TOKEN}")
    log.info("eodhd_request", extra={"fields": {"url": f"x?api_token={TOKEN}", "cost": 100}})

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert all(TOKEN not in json.dumps(line) for line in lines)
    assert lines[0]["event"] == "request https://eodhd.com/api/user?api_token=***"
    assert lines[1]["cost"] == 100


def test_httpx_request_logging_never_shows_the_url(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", secrets=[TOKEN])

    logging.getLogger("httpx").info(
        "HTTP Request: GET https://eodhd.com/api/user?api_token=%s", TOKEN
    )

    assert TOKEN not in capsys.readouterr().out


async def test_a_request_through_a_real_client_never_logs_the_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("DEBUG", secrets=[TOKEN])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"apiRequests": 1, "dailyRateLimit": 10000})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await client.get("https://eodhd.com/api/user", params={"api_token": TOKEN})

    assert TOKEN not in capsys.readouterr().out


def test_a_filter_without_secrets_still_masks_token_values() -> None:
    record = logging.LogRecord("x", logging.INFO, "f", 1, "u?api_token=abc&x=1", None, None)

    SecretRedactionFilter().filter(record)

    assert record.getMessage() == "u?api_token=***&x=1"
