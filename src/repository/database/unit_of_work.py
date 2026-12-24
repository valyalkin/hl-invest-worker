"""One transaction's worth of database work, with the service deciding when it commits."""

from sqlalchemy.ext.asyncio import AsyncSession

from repository.class_share.class_share_repository import ClassShareRepository
from repository.company.company_repository import CompanyRepository
from repository.corporate_action.corporate_action_repository import CorporateActionRepository
from repository.coverage.coverage_repository import CoverageRepository
from repository.fact.fact_repository import FactRepository
from repository.fx.fx_rate_repository import FxRateRepository
from repository.job.job_repository import JobRepository
from repository.job_run.job_run_repository import JobRunRepository
from repository.listing.listing_repository import ListingRepository
from repository.listing.market_target_repository import MarketTargetRepository
from repository.measures.measures_repository import MeasuresRepository
from repository.price_bar.price_bar_repository import PriceBarRepository
from repository.price_coverage.price_coverage_repository import PriceCoverageRepository
from repository.trading_day.trading_day_repository import TradingDayRepository
from repository.universe_change.universe_change_repository import (
    UniverseChangeRepository,
)


class UnitOfWork:
    """Repositories that share one session, and the commit that makes their writes durable.

    The service calls [commit]. Each lifecycle step of a run (sweep, start, finish) is its own unit
    of work, so a `RUNNING` row is visible to the backend while the job executes.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.jobs = JobRepository(session)
        self.job_runs = JobRunRepository(session)
        self.companies = CompanyRepository(session)
        self.listings = ListingRepository(session)
        self.facts = FactRepository(session)
        self.coverage = CoverageRepository(session)
        # 003 prices-daily
        self.market_targets = MarketTargetRepository(session)
        self.price_bars = PriceBarRepository(session)
        self.corporate_actions = CorporateActionRepository(session)
        self.trading_days = TradingDayRepository(session)
        self.fx_rates = FxRateRepository(session)
        self.measures = MeasuresRepository(session)
        # 003 US2
        self.class_shares = ClassShareRepository(session)
        self.universe_changes = UniverseChangeRepository(session)
        # 003 US5
        self.price_coverage = PriceCoverageRepository(session)

    async def commit(self) -> None:
        await self._session.commit()
