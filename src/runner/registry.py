"""The jobs this worker can run, by name. A new job is an entry here plus a `jobs` row inserted by
a backend migration; the CLI refuses a name that lacks either.

A factory gets the settings and the run's shared dependencies. One that reads rule files raises
`RuleFileError` (a `ConfigurationError`) for a bad file; the CLI exits 2 before the run starts.
"""

from collections.abc import Callable

from client.edgar.edgar_client import build_edgar_client
from client.eodhd.call_budget import CallBudget
from client.eodhd.eodhd_client import EodhdClient, build_eodhd_client
from client.frankfurter.frankfurter_client import FrankfurterClient, build_frankfurter_client
from config.settings import Settings
from model.rules.fact_rules import load_fact_rules
from model.rules.market_rules import load_market_rules
from model.rules.universe_rules import load_universe_rules
from runner.dependencies import Dependencies
from service.fundamentals.fundamentals_job import FundamentalsJob
from service.fx.fx_job import FxJob
from service.heartbeat.heartbeat_job import HeartbeatJob
from service.job_run.job_run_service import JobCallable
from service.prices.prices_job import PricesJob
from service.universe.universe_job import UniverseJob

type JobFactory = Callable[[Settings, Dependencies], JobCallable]


def universe_refresh(settings: Settings, dependencies: Dependencies) -> JobCallable:
    rules_dir = settings.edgar.rules_dir

    def client(budget: CallBudget) -> EodhdClient:
        return build_eodhd_client(settings.eodhd, budget)

    return UniverseJob(
        rules=load_universe_rules(rules_dir),
        edgar=build_edgar_client(settings.edgar),
        unit_of_work=dependencies.database.unit_of_work,
        fetch_failure_share=load_fact_rules(rules_dir).fetch_failure_share,
        market_rules=load_market_rules(rules_dir),
        eodhd=client,
        eodhd_settings=settings.eodhd,
    )


def fundamentals_refresh(settings: Settings, dependencies: Dependencies) -> JobCallable:
    return FundamentalsJob(
        rules=load_fact_rules(settings.edgar.rules_dir),
        edgar=build_edgar_client(settings.edgar),
        unit_of_work=dependencies.database.unit_of_work,
        concurrency=settings.edgar.edgar_max_in_flight,
    )


def prices_daily(settings: Settings, dependencies: Dependencies) -> JobCallable:
    def client(budget: CallBudget) -> EodhdClient:
        return build_eodhd_client(settings.eodhd, budget)

    return PricesJob(
        rules=load_market_rules(settings.edgar.rules_dir),
        settings=settings.eodhd,
        client_factory=client,
        unit_of_work=dependencies.database.unit_of_work,
    )


def fx_daily(settings: Settings, dependencies: Dependencies) -> JobCallable:
    def client() -> FrankfurterClient:
        return build_frankfurter_client(settings.fx)

    return FxJob(
        rules=load_market_rules(settings.edgar.rules_dir),
        client_factory=client,
        unit_of_work=dependencies.database.unit_of_work,
    )


JOBS: dict[str, JobFactory] = {
    "heartbeat": lambda settings, _: HeartbeatJob(settings.app.heartbeat_delay_seconds),
    "universe-refresh": universe_refresh,
    "fundamentals-refresh": fundamentals_refresh,
    "prices-daily": prices_daily,
    "fx-daily": fx_daily,
}
