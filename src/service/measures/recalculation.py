"""`recalculate-company-measures`: write a company's market measures again, from its first day,
after a rules fix (contracts/worker-cli.md "Recalculating company measures").

Daily jobs never rewrite a stored measure (R-206). When a rules fix changes how a company's
market cap is worked out, its stored days stay on the old rule unless they are recalculated;
this is the one reviewed way to do that. Per company: delete its daily measures and latest row
(one committed transaction), then run the same `MeasureRunner` the daily job uses. If the
process stops between the two, the company has no latest row, and the next `prices-daily` run
writes its measures from the first day anyway (`companies_without_latest`).

Listing measures (close, drawdown, 52-week high, traded value) depend on prices only and are
kept. The caller holds the `prices-daily` lock, so this never overlaps a daily run.
"""

from collections.abc import Callable, Sequence
from datetime import datetime

from model.domain.recalculation import CompanyRecalculated
from model.rules.market_rules import MarketRules
from service.measures.measure_runner import MeasureRunner
from service.prices.prices_types import UnitOfWorkFactory


class UnknownCompaniesError(Exception):
    """CIKs that name no company; nothing is changed."""

    def __init__(self, ciks: Sequence[int]) -> None:
        super().__init__(f"No company with CIK {', '.join(str(cik) for cik in ciks)}")
        self.ciks = list(ciks)


class CompanyRecalculation:
    def __init__(
        self,
        rules: MarketRules,
        unit_of_work: UnitOfWorkFactory,
        now: Callable[[], datetime],
    ) -> None:
        self._rules = rules
        self._unit_of_work = unit_of_work
        self._now = now

    @property
    def rule_set_version(self) -> str:
        return self._rules.versioned_name

    async def run(self, ciks: Sequence[int], *, dry_run: bool) -> list[CompanyRecalculated]:
        """One result per CIK, in CIK order. A dry run reports the current values only."""
        wanted = sorted(set(ciks))
        async with self._unit_of_work() as uow:
            by_cik = await uow.companies.all_by_cik()
            ids = {cik: by_cik[cik].id for cik in wanted if cik in by_cik}
            missing = [cik for cik in wanted if ids.get(cik) is None]
            if missing:
                raise UnknownCompaniesError(missing)
            company_ids = {cik: company_id for cik, company_id in ids.items() if company_id}
            before = await uow.measures.latest_caps(company_ids.values())
            calendar = await uow.trading_days.all_days()
        if dry_run:
            return [
                CompanyRecalculated(cik=cik, before=before.get(company_id), after=None)
                for cik, company_id in company_ids.items()
            ]

        runner = MeasureRunner(self._rules, self._unit_of_work, self._now)
        counts: dict[int, tuple[int, int, bool]] = {}
        for cik, company_id in company_ids.items():
            async with self._unit_of_work() as uow:
                deleted = await uow.measures.delete_company(company_id)
                await uow.commit()
            result = await runner.run(set(), {company_id}, calendar)
            counts[cik] = (deleted, result.company_rows, result.companies_waiting > 0)

        async with self._unit_of_work() as uow:
            after = await uow.measures.latest_caps(company_ids.values())
        return [
            CompanyRecalculated(
                cik=cik,
                before=before.get(company_id),
                after=after.get(company_id),
                deleted=counts[cik][0],
                written=counts[cik][1],
                waiting=counts[cik][2],
            )
            for cik, company_id in company_ids.items()
        ]
