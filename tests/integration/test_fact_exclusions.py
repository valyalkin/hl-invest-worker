"""A version wrong in scale is recorded once and read back as excluded (003 T117)."""

from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.fact import ExclusionReason, FactExclusion
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import seed_facts

BERKSHIRE = 1067983


async def test_an_exclusion_is_stored_once_and_read_back(
    dependencies: Dependencies, engine: AsyncEngine
) -> None:
    company = await seed_company(engine, BERKSHIRE)
    await seed_facts(
        engine,
        company,
        [("shares_outstanding", "1551174", date(2009, 12, 31), 2009)],
        filed=date(2010, 3, 1),
        accession="0001067983-10-000001",
    )
    await seed_facts(
        engine,
        company,
        [("shares_outstanding", "1551174000000", date(2009, 12, 31), 2009)],
        filed=date(2012, 2, 24),
        accession="0001067983-12-000001",
    )
    async with dependencies.database.unit_of_work() as uow:
        stored = await uow.facts.stored_values(company)
        wrong = next(v for v in stored if v.value > 10**9)
        assert wrong.fact_id is not None
        exclusion = FactExclusion(
            fact_id=wrong.fact_id, reason=ExclusionReason.SCALE, detail="x1,000,000"
        )
        assert await uow.facts.insert_exclusions([exclusion], "fact-rules@1.4.0") == 1
        assert await uow.facts.insert_exclusions([exclusion], "fact-rules@1.4.0") == 0
        await uow.commit()

    async with dependencies.database.unit_of_work() as uow:
        stored = await uow.facts.stored_values(company)

    assert {(v.value, v.excluded) for v in stored} == {
        (Decimal(1551174), False),
        (Decimal(1551174000000), True),
    }
