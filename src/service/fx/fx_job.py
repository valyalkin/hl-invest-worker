"""`fx-daily`: load the ECB reference rates published since the last stored date (003 R-215,
worker-cli.md "fx-daily steps").

One Frankfurter request covers every quote from the oldest "last stored date + 1" (or
`history_start`) to today. New rates are inserted; a rate already stored is never rewritten: a
differing published value logs `fx_rate_changed` and counts as rejected. Frankfurter failing is
`FxProviderUnavailable`, which fails the run (exit 1).
"""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from client.frankfurter.frankfurter_client import BASE, FrankfurterClient
from model.domain.fx_rate import FxRow
from model.domain.job_run import RunCounts
from model.rules.market_rules import MarketRules
from service.prices.prices_types import UnitOfWorkFactory

log = logging.getLogger(__name__)

JOB = "fx-daily"

type ClientFactory = Callable[[], FrankfurterClient]


def utc_now() -> datetime:
    return datetime.now(UTC)


def first_missing_date(
    latest: dict[str, date], quotes: frozenset[str], history_start: date
) -> date:
    """The earliest date some quote still needs: a quote never loaded starts at history_start."""
    return min(
        (latest[q] + timedelta(days=1)) if q in latest else history_start for q in sorted(quotes)
    )


class FxJob:
    def __init__(
        self,
        rules: MarketRules,
        client_factory: ClientFactory,
        unit_of_work: UnitOfWorkFactory,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._rules = rules
        self._client_factory = client_factory
        self._unit_of_work = unit_of_work
        self._now = now

    @property
    def rule_set_version(self) -> str:
        return self._rules.versioned_name

    async def __call__(self) -> RunCounts:
        quotes = frozenset(self._rules.fx_currencies)
        today = self._now().date()
        async with self._unit_of_work() as uow:
            start = first_missing_date(
                await uow.fx_rates.latest_dates(BASE), quotes, self._rules.history_start
            )
        if start > today:
            return RunCounts()
        client = self._client_factory()
        try:
            fetched = await client.rates(start, today, quotes)
        finally:
            await client.aclose()
        return await self._store(fetched, start, today)

    async def _store(self, fetched: list[FxRow], start: date, end: date) -> RunCounts:
        async with self._unit_of_work() as uow:
            stored = await uow.fx_rates.stored(BASE, start, end)
            new: list[FxRow] = []
            changed = 0
            for row in fetched:
                existing = stored.get((row.quote, row.rate_date))
                if existing is None:
                    new.append(row)
                elif existing != row.rate:
                    changed += 1
                    log.warning(
                        "fx_rate_changed",
                        extra={
                            "fields": {
                                "quote": row.quote,
                                "rateDate": row.rate_date.isoformat(),
                                "stored": str(existing),
                                "published": str(row.rate),
                            }
                        },
                    )
            written = await uow.fx_rates.insert(new, self._now())
            await uow.commit()
        log.info(
            "fx_daily_summary",
            extra={
                "fields": {
                    "from": start.isoformat(),
                    "to": end.isoformat(),
                    "fetched": len(fetched),
                    "written": written,
                    "changed": changed,
                }
            },
        )
        return RunCounts(fetched=len(fetched), rejected=changed, written=written)
