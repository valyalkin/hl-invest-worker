"""The EODHD client (T021, research R-201, R-204, R-222): replay never touches the network, every
call is charged at its R-201 cost before it is sent, retries back off, and the key travels only
on the wire."""

import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from client.edgar.rate_limiter import RateLimiter
from client.eodhd.call_budget import BudgetReached, CallBudget
from client.eodhd.eodhd_client import EodhdClient, backoff_seconds, build_eodhd_client
from client.eodhd.errors import EodhdUnavailable, NoProviderKey
from client.eodhd.replay_transport import ReplayTransport, fixture_name
from config.eodhd import EodhdSettings
from runner.logging_setup import JsonFormatter

TOKEN = "tok-test-not-a-real-key"
BAR = {"date": "2020-08-28", "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 10}


async def no_sleep(_: float) -> None:
    return None


def client_over(
    handler: httpx.MockTransport, budget: CallBudget | None = None, token: str | None = TOKEN
) -> EodhdClient:
    settings = EodhdSettings(
        eodhd_mode="live", eodhd_api_token=None if token is None else SecretStr(token)
    )
    client = build_eodhd_client(settings, budget or CallBudget(10_000), transport=handler)
    client._sleep = no_sleep
    return client


def write(root: Path, name: str, content: object) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")


# ------------------------------------------------------------------------------- replay


@pytest.mark.parametrize(
    ("url", "name"),
    [
        (
            "https://eodhd.com/api/eod/AAPL.US?from=2007-01-01&to=2026-12-18&fmt=json",
            "eod/AAPL.US.json",
        ),
        ("https://eodhd.com/api/splits/AAPL.US?fmt=json&api_token=x", "splits/AAPL.US.json"),
        (
            "https://eodhd.com/api/eod-bulk-last-day/US?type=splits&date=2020-08-31&fmt=json",
            "eod-bulk-last-day/US__date=2020-08-31&type=splits.json",
        ),
        ("https://eodhd.com/api/user?api_token=x", "user.json"),
        ("https://eodhd.com/other", None),
    ],
)
def test_a_url_maps_to_one_fixture_name_without_the_token(url: str, name: str | None) -> None:
    assert fixture_name(httpx.URL(url)) == name


async def test_replay_serves_recorded_files_and_filters_eod_by_range(tmp_path: Path) -> None:
    write(tmp_path, "user.json", {"apiRequests": 5, "dailyRateLimit": 10000})
    write(
        tmp_path,
        "eod/AAPL.US.json",
        [BAR | {"date": "2020-08-27"}, BAR | {"date": "2020-08-28"}, BAR | {"date": "2020-08-31"}],
    )
    write(tmp_path, "splits/AAPL.US.json", [{"date": "2020-08-31", "split": "4.000000/1.000000"}])
    settings = EodhdSettings(eodhd_mode="replay", eodhd_fixtures_dir=tmp_path)
    budget = CallBudget(10)
    client = build_eodhd_client(settings, budget)

    user = await client.user()
    bars = await client.eod("AAPL.US", date(2020, 8, 28), date(2020, 8, 31))
    splits = await client.splits("AAPL.US")
    missing = await client.dividends("AAPL.US")

    assert user.api_requests == 5
    assert [bar.date for bar in bars] == [date(2020, 8, 28), date(2020, 8, 31)]
    assert bars[0].close == Decimal("1.5")
    assert splits[0].numerator == 4
    assert missing == []
    # user is free; eod, splits and div cost one each (R-201).
    assert budget.spent == 3
    await client.aclose()


async def test_replay_unknown_urls_are_404_without_a_socket(tmp_path: Path) -> None:
    transport = ReplayTransport(tmp_path)
    request = httpx.Request("GET", "https://eodhd.com/api/eod/ZZZZ.US")

    response = await transport.handle_async_request(request)

    assert response.status_code == 404


# ------------------------------------------------------------------------- budget, costs


async def test_bulk_calls_cost_one_hundred_and_carry_date_and_type() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=[])

    budget = CallBudget(1_000)
    client = client_over(httpx.MockTransport(handler), budget)

    await client.bulk_day(date(2026, 12, 18))
    await client.bulk_splits(date(2026, 12, 18))
    await client.bulk_dividends(date(2026, 12, 18))

    assert budget.spent == 300
    assert [url.params.get("type") for url in seen] == [None, "splits", "dividends"]
    assert {url.params["date"] for url in seen} == {"2026-12-18"}
    assert all(url.path == "/api/eod-bulk-last-day/US" for url in seen)


async def test_a_call_that_would_cross_the_budget_is_never_sent() -> None:
    sent = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal sent
        sent += 1
        return httpx.Response(200, json=[])

    client = client_over(httpx.MockTransport(handler), CallBudget(150))

    await client.bulk_day(date(2026, 12, 18))
    with pytest.raises(BudgetReached):
        await client.bulk_splits(date(2026, 12, 18))

    assert sent == 1


async def test_user_is_free_even_with_an_empty_budget() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"apiRequests": 9990, "dailyRateLimit": 10000})

    client = client_over(httpx.MockTransport(handler), CallBudget(0))

    assert (await client.user()).api_requests == 9990


# ------------------------------------------------------------------------- the key


async def test_the_key_is_on_the_wire_but_never_in_a_log_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=[BAR])

    caplog.set_level(logging.DEBUG)
    client = client_over(httpx.MockTransport(handler))

    await client.eod("KO.US", date(2020, 8, 1), date(2020, 8, 31))

    assert seen[0].params[("api_token")] == TOKEN
    lines = [JsonFormatter().format(record) for record in caplog.records]
    assert all(TOKEN not in line for line in lines)
    request_event = next(json.loads(line) for line in lines if "eodhd_request" in line)
    assert request_event | {"timestamp": None} == request_event | {
        "timestamp": None,
        "endpoint": "eod",
        "path": "/api/eod/KO.US",
        "symbol": "KO.US",
        "cost": 1,
    }


def test_live_mode_without_a_key_raises_no_provider_key() -> None:
    with pytest.raises(NoProviderKey):
        build_eodhd_client(EodhdSettings(eodhd_mode="live"), CallBudget(10))


# ------------------------------------------------------------------------- retries


async def test_429_and_5xx_are_retried_and_each_attempt_is_charged() -> None:
    statuses = iter([429, 503, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        return httpx.Response(status, json=[BAR] if status == 200 else {})

    budget = CallBudget(10)
    client = client_over(httpx.MockTransport(handler), budget)

    bars = await client.eod("KO.US", date(2020, 8, 1), date(2020, 8, 31))

    assert len(bars) == 1
    assert budget.spent == 3


async def test_connection_errors_give_up_after_three_retries() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("refused", request=request)

    client = client_over(httpx.MockTransport(handler))

    with pytest.raises(EodhdUnavailable) as raised:
        await client.splits("KO.US")

    assert attempts == 4
    assert raised.value.safe_message == "Price provider unavailable"


async def test_a_refusal_is_not_retried_and_names_no_url() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(401, json={"error": "bad key"})

    client = client_over(httpx.MockTransport(handler))

    with pytest.raises(EodhdUnavailable, match="was refused") as raised:
        await client.symbol_list()

    assert attempts == 1
    assert TOKEN not in str(raised.value)


async def test_an_unexpected_body_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"not": "a list"})

    client = client_over(httpx.MockTransport(handler))

    with pytest.raises(EodhdUnavailable, match="unexpected body"):
        await client.dividends("KO.US")


async def test_user_404_and_bad_body_are_unavailable() -> None:
    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    def bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with pytest.raises(EodhdUnavailable):
        await client_over(httpx.MockTransport(missing)).user()
    with pytest.raises(EodhdUnavailable, match="unexpected body"):
        await client_over(httpx.MockTransport(bad)).user()


def test_backoff_doubles_with_jitter_and_caps() -> None:
    assert backoff_seconds(1, 1.0) == 1.0
    assert backoff_seconds(2, 0.0) == 1.0
    assert backoff_seconds(3, 1.0) == 4.0
    assert backoff_seconds(10, 1.0) == 8.0


def test_the_budget_can_be_replaced_once_known() -> None:
    client = EodhdClient(httpx.AsyncClient(), RateLimiter(1, 1), CallBudget(0))
    budget = CallBudget(700)

    client.use_budget(budget)

    assert client.budget is budget
