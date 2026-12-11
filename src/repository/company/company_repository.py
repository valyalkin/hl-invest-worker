"""Reads and writes `companies` for the universe job. Rows are never deleted (FR-006).

Times come from the database clock; the service commits.
"""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from model.domain.company import Company, CompanyStatus, InactiveReason, PublicFloat
from model.rules.universe_rules import Scorecard
from repository.company.company_entity import CompanyEntity
from repository.database.errors import translate_connection_errors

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
