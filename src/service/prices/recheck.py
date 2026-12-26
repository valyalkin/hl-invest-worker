"""Re-runs the bar checks over stored bars (research R-207).

The move check looks one bar ahead, so a bar's result can change when the next bar arrives: the
daily bulk rechecks the last few days of each listing it wrote. Run over whole histories, it
also repairs results stored under an earlier version of the checks. Only `check_failed` changes.
"""

from collections.abc import Collection
from datetime import date
from uuid import UUID

from model.rules.market_rules import MarketRules
from repository.database.unit_of_work import UnitOfWork
from service.prices.bar_checks import check_series


async def recheck_bars(
    uow: UnitOfWork, listing_ids: Collection[UUID], rules: MarketRules, start: date | None
) -> dict[UUID, date]:
    """Rechecks each listing's bars from `start` (all when None) against the last valid bar
    before it, and stores the results that changed. Returns, per changed listing, its earliest
    changed day. The caller commits."""
    if not listing_ids:
        return {}
    histories = await uow.price_bars.histories(listing_ids, start)
    previous = {} if start is None else await uow.price_bars.last_valid_before(listing_ids, start)
    splits = await uow.corporate_actions.splits(listing_ids)
    changed: dict[UUID, date] = {}
    for listing_id, bars in histories.items():
        checked = check_series(bars, splits.get(listing_id, []), rules, previous.get(listing_id))
        updates = [
            new
            for old, new in zip(bars, checked, strict=True)
            if old.check_failed != new.check_failed
        ]
        if updates:
            await uow.price_bars.set_checks(updates)
            changed[listing_id] = min(bar.trade_date for bar in updates)
    return changed
