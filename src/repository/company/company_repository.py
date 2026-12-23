"""Reads and writes `companies` for the universe and fundamentals jobs. Rows are never deleted
(FR-006).

Times come from the database clock; the service commits.
"""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.company import (
    Company,
    CompanyStatus,
    FactsTarget,
    InactiveReason,
    PublicFloat,
)
from model.rules.universe_rules import Scorecard, SizeMeasure
from repository.company.company_entity import CompanyEntity
from repository.database.errors import translate_connection_errors
from repository.listing.listing_entity import ListingEntity

COUNTRY = "US"
REPORTING_STANDARD = "US_GAAP"
FLOAT_SOURCE = "EDGAR"


def _columns(company: Company) -> dict[str, Any]:
    public_float = company.public_float
    return {
        "cik": company.cik,
        "name": company.name,
        "former_names": list(company.former_names),
        "sic_code": company.sic_code,
        "sic_description": company.sic_description,
        "scorecard_model": company.scorecard_model.value,
        "cyclical": company.cyclical,
        "fiscal_year_end": company.fiscal_year_end,
        "public_float": public_float.amount if public_float else None,
        "public_float_as_of": public_float.as_of if public_float else None,
        "public_float_source": FLOAT_SOURCE if public_float else None,
        "status": company.status.value,
        "inactive_reason": company.inactive_reason.value if company.inactive_reason else None,
        "inactive_since": company.inactive_since,
        "size_unknown": company.size_unknown,
        "below_retain_count": company.below_retain_count,
        "universe_rules_version": company.universe_rules_version,
        "latest_annual_accession": company.latest_annual_accession,
        "size_measure": company.size_measure.value,
        "size_below_since": company.size_below_since,
        "liquidity_below_since": company.liquidity_below_since,
    }


def _to_model(entity: CompanyEntity) -> Company:
    public_float = (
        PublicFloat(amount=entity.public_float, as_of=entity.public_float_as_of)
        if entity.public_float is not None and entity.public_float_as_of is not None
        else None
    )
    return Company(
        id=entity.id,
        cik=entity.cik,
        name=entity.name,
        former_names=tuple(entity.former_names),
        sic_code=entity.sic_code,
        sic_description=entity.sic_description,
        scorecard_model=Scorecard(entity.scorecard_model),
        cyclical=entity.cyclical,
        fiscal_year_end=entity.fiscal_year_end,
        public_float=public_float,
        status=CompanyStatus(entity.status),
        inactive_reason=InactiveReason(entity.inactive_reason) if entity.inactive_reason else None,
        inactive_since=entity.inactive_since,
        size_unknown=entity.size_unknown,
        below_retain_count=entity.below_retain_count,
        universe_rules_version=entity.universe_rules_version,
        latest_annual_accession=entity.latest_annual_accession,
        size_measure=SizeMeasure(entity.size_measure),
        size_below_since=entity.size_below_since,
        liquidity_below_since=entity.liquidity_below_since,
    )


class CompanyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def all_by_cik(self) -> dict[int, Company]:
        """Every company ever admitted (about 2,000 rows), keyed by CIK."""
        async with translate_connection_errors():
            entities = (await self._session.scalars(select(CompanyEntity))).all()
        return {entity.cik: _to_model(entity) for entity in entities}

    async def insert(self, company: Company) -> UUID:
        company_id = uuid4()
        async with translate_connection_errors():
            self._session.add(
                CompanyEntity(
                    id=company_id,
                    country=COUNTRY,
                    reporting_standard=REPORTING_STANDARD,
                    first_seen_at=func.now(),
                    last_evaluated_at=func.now(),
                    **_columns(company),
                )
            )
            await self._session.flush()
        return company_id

    async def update(self, company_id: UUID, company: Company) -> None:
        """Writes every universe-owned column and stamps `last_evaluated_at`."""
        async with translate_connection_errors():
            await self._session.execute(
                update(CompanyEntity)
                .where(CompanyEntity.id == company_id)
                .values(last_evaluated_at=func.now(), **_columns(company))
            )

    async def needing_facts(self, rules_version: str) -> list[FactsTarget]:
        """Active companies with an unloaded 10-K, loaded under other rules, or never loaded."""
        c, listing = CompanyEntity, ListingEntity
        live = (
            select(func.count())
            .where(listing.company_id == c.id, listing.delisted_on.is_(None))
            .correlate(c)
            .scalar_subquery()
        )
        query = (
            select(c.id, c.cik, c.scorecard_model, c.latest_annual_accession, live.label("live"))
            .where(c.status == CompanyStatus.ACTIVE.value)
            .where(
                or_(
                    c.facts_loaded_at.is_(None),
                    c.facts_loaded_rules_version.is_distinct_from(rules_version),
                    c.facts_loaded_accession.is_distinct_from(c.latest_annual_accession),
                )
            )
            .order_by(c.cik)
        )
        async with translate_connection_errors():
            rows = (await self._session.execute(query)).all()
        return [
            FactsTarget(
                company_id=row.id,
                cik=row.cik,
                scorecard=Scorecard(row.scorecard_model),
                latest_annual_accession=row.latest_annual_accession,
                live_listings=row.live,
            )
            for row in rows
        ]

    async def set_share_class_basis(self, company_id: UUID, member: str | None) -> None:
        """The class whose splits apply to the company's share facts (003 R-212); None = primary."""
        async with translate_connection_errors():
            await self._session.execute(
                update(CompanyEntity)
                .where(CompanyEntity.id == company_id)
                .values(share_class_basis=member)
            )

    async def mark_class_facts_loaded(self, company_id: UUID) -> None:
        """Per-class counts read (R-211): the company's market measures may now be computed."""
        async with translate_connection_errors():
            await self._session.execute(
                update(CompanyEntity)
                .where(CompanyEntity.id == company_id)
                .values(class_facts_loaded_at=func.now())
            )

    async def mark_facts_loaded(
        self, company_id: UUID, accession: str | None, rules_version: str
    ) -> None:
        async with translate_connection_errors():
            await self._session.execute(
                update(CompanyEntity)
                .where(CompanyEntity.id == company_id)
                .values(
                    facts_loaded_accession=accession,
                    facts_loaded_rules_version=rules_version,
                    facts_loaded_at=func.now(),
                )
            )
