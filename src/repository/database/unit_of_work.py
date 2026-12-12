"""One transaction's worth of database work, with the service deciding when it commits."""

from sqlalchemy.ext.asyncio import AsyncSession

from repository.company.company_repository import CompanyRepository
from repository.coverage.coverage_repository import CoverageRepository
from repository.fact.fact_repository import FactRepository
from repository.job.job_repository import JobRepository
from repository.job_run.job_run_repository import JobRunRepository
from repository.listing.listing_repository import ListingRepository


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

    async def commit(self) -> None:
        await self._session.commit()
