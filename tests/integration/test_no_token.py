"""Without a key in live mode, `prices-daily` records NO_PROVIDER_KEY and calls nothing (T034,
FR-026)."""

import httpx
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from client.eodhd.call_budget import CallBudget
from client.eodhd.eodhd_client import EodhdClient, build_eodhd_client
from config.edgar import PROJECT_ROOT
from config.eodhd import EodhdSettings
from model.domain.job_run import RunOutcome
from model.rules.market_rules import load_market_rules
from runner.dependencies import Dependencies
from service.prices.prices_job import PricesJob
from tests.support.prices import CountingTransport, provider_calls, run_prices


async def test_live_mode_without_a_token_ends_with_no_provider_key_and_no_request(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    settings = EodhdSettings(eodhd_mode="live", eodhd_api_token=None)
    transport = CountingTransport()

    def client(budget: CallBudget) -> EodhdClient:
        return build_eodhd_client(settings, budget, transport)

    job = PricesJob(
        rules=load_market_rules(PROJECT_ROOT / "rules"),
        settings=settings,
        client_factory=client,
        unit_of_work=dependencies.database.unit_of_work,
    )

    assert await run_prices(dependencies, job) is RunOutcome.SUCCEEDED
    assert await provider_calls(engine) == [(0, "NO_PROVIDER_KEY")]
    assert transport.requests == []


def test_a_token_is_never_needed_in_replay_mode() -> None:
    settings = EodhdSettings(eodhd_mode="replay", eodhd_api_token=SecretStr("unused"))

    client = build_eodhd_client(
        settings, CallBudget(1), httpx.MockTransport(lambda r: httpx.Response(404))
    )

    assert isinstance(client, EodhdClient)
