"""The Frankfurter client (T097): replay serves the recorded series cut to the asked range, one
request per range, retries with backoff, and a failure is `FxProviderUnavailable`."""

from datetime import date
from decimal import Decimal

import httpx
import pytest

from client.frankfurter.frankfurter_client import (
    FrankfurterClient,
    FxProviderUnavailable,
    build_frankfurter_client,
)
from config.fx import FxSettings

BOTH = frozenset({"USD", "CAD"})


async def no_sleep(_: float) -> None:
    return None


def over(handler: httpx.MockTransport) -> FrankfurterClient:
    http = httpx.AsyncClient(base_url="https://api.frankfurter.dev", transport=handler)
    return FrankfurterClient(http, sleep=no_sleep, jitter=lambda: 0.0)


async def test_replay_serves_the_asked_range_from_the_recording() -> None:
    client = build_frankfurter_client(FxSettings(fx_mode="replay"))
    try:
        result = await client.rates(date(2026, 12, 14), date(2026, 12, 20), BOTH)
    finally:
        await client.aclose()

    days = sorted({r.rate_date for r in result})
    assert days == [date(2026, 12, d) for d in (14, 15, 16, 17, 18)]
    assert {r.quote for r in result} == {"USD", "CAD"}
    assert all(r.rate > 0 for r in result)


async def test_a_holiday_start_does_not_bring_in_the_day_before() -> None:
    # Frankfurter answers 2007-01-01.. with 2006-12-29 too; the client keeps only the range.
    client = build_frankfurter_client(FxSettings(fx_mode="replay"))
    try:
        result = await client.rates(date(2007, 1, 1), date(2007, 1, 3), BOTH)
    finally:
        await client.aclose()

    assert sorted({r.rate_date for r in result}) == [date(2007, 1, 2), date(2007, 1, 3)]


async def test_one_request_asks_for_eur_and_the_quotes() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        body = {"base": "EUR", "rates": {"2026-12-18": {"CAD": 1.6243, "USD": 1.1836}}}
        return httpx.Response(200, json=body)

    result = await over(httpx.MockTransport(handler)).rates(
        date(2026, 12, 18), date(2026, 12, 18), BOTH
    )

    assert len(seen) == 1
    assert seen[0].path == "/v1/2026-12-18..2026-12-18"
    assert dict(seen[0].params) == {"base": "EUR", "symbols": "CAD,USD"}
    assert [(r.quote, r.rate) for r in result] == [
        ("CAD", Decimal("1.6243")),
        ("USD", Decimal("1.1836")),
    ]


async def test_a_5xx_is_retried_then_succeeds() -> None:
    answers = iter([503, 502, 200])

    def handler(_: httpx.Request) -> httpx.Response:
        status = next(answers)
        body = {"base": "EUR", "rates": {}} if status == 200 else {}
        return httpx.Response(status, json=body)

    assert (
        await over(httpx.MockTransport(handler)).rates(date(2026, 12, 18), date(2026, 12, 18), BOTH)
        == []
    )


async def test_a_5xx_after_every_retry_is_unavailable() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    with pytest.raises(FxProviderUnavailable) as raised:
        await over(httpx.MockTransport(handler)).rates(date(2026, 12, 18), date(2026, 12, 18), BOTH)
    assert calls == 4
    assert raised.value.details == {"endpoint": "timeseries", "status": 500}


async def test_a_connection_error_after_every_retry_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(FxProviderUnavailable):
        await over(httpx.MockTransport(handler)).rates(date(2026, 12, 18), date(2026, 12, 18), BOTH)


@pytest.mark.parametrize(
    ("status", "body"),
    [(404, {}), (200, {"unexpected": True}), (200, {"base": "USD", "rates": {}})],
)
async def test_a_refusal_or_a_wrong_body_is_not_retried(status: int, body: object) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json=body)

    with pytest.raises(FxProviderUnavailable):
        await over(httpx.MockTransport(handler)).rates(date(2026, 12, 18), date(2026, 12, 18), BOTH)
    assert calls == 1


async def test_replay_answers_an_unknown_path_with_404() -> None:
    client = build_frankfurter_client(FxSettings(fx_mode="replay"))
    try:
        response = await client._http.get("/v1/latest")
    finally:
        await client.aclose()
    assert response.status_code == 404
