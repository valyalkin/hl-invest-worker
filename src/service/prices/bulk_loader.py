"""Daily bulk download (worker-cli.md step 4, research R-204, R-206): one transaction per date.

Per date: the bulk day (100 calls) -> a trading day only with at least `min_bulk_rows` rows ->
for a new date, its bulk splits and dividends (100 each) -> bars of listings whose history is
loaded, matched by provider symbol, checked, inserted or corrected (a volume-only change
settles in place) -> the last `RECHECK_DAYS` of those listings checked again, since the move
check looks one bar ahead (R-207) -> the trading day.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from uuid import UUID

from client.eodhd.eodhd_client import EodhdClient
from model.domain.market_target import PriceListing
from model.rules.market_rules import MarketRules
from service.prices.bar_checks import check_series
from service.prices.bar_writer import WriteResult, write_bars
from service.prices.calendar import is_trading_day
from service.prices.conversions import provider_code, to_dividend, to_price_bar, to_split
from service.prices.prices_types import UnitOfWorkFactory
from service.prices.recheck import recheck_bars

# Calendar days before a bulk day whose bars are checked again: covers the previous trading day
# across a long weekend.
RECHECK_DAYS = timedelta(days=10)


@dataclass
class DayResult:
    trading_day: bool
    bars: WriteResult = field(default_factory=WriteResult)
    rows: int = 0


class BulkLoader:
    def __init__(
        self,
        client: EodhdClient,
        rules: MarketRules,
        unit_of_work: UnitOfWorkFactory,
        now: Callable[[], datetime],
    ) -> None:
        self._client = client
        self._rules = rules
        self._unit_of_work = unit_of_work
        self._now = now

    async def load_day(
        self, day: date, *, new: bool, listings: Sequence[PriceListing]
    ) -> DayResult:
        rows = await self._client.bulk_day(day)
        if not is_trading_day(len(rows), self._rules):
            return DayResult(trading_day=False, rows=len(rows))
        by_code = {provider_code(item.provider_symbol): item.listing_id for item in listings}
        splits_rows = await self._client.bulk_splits(day) if new else []
        dividend_rows = await self._client.bulk_dividends(day) if new else []
        received_at = self._now()
        result = DayResult(trading_day=True, rows=len(rows))

        async with self._unit_of_work() as uow:
            if splits_rows:
                await uow.corporate_actions.insert_splits(
                    [to_split(r, by_code[r.code]) for r in splits_rows if r.code in by_code],
                    received_at,
                )
            if dividend_rows:
                await uow.corporate_actions.insert_dividends(
                    [to_dividend(r, by_code[r.code]) for r in dividend_rows if r.code in by_code],
                    received_at,
                )
            bars = [to_price_bar(r, by_code[r.code]) for r in rows if r.code in by_code]
            ids: set[UUID] = {bar.listing_id for bar in bars}
            stored = await uow.price_bars.on_date(ids, day)
            previous = await uow.price_bars.last_valid_before(ids, day)
            splits = await uow.corporate_actions.splits(ids)
            checked = [
                check
                for bar in bars
                for check in check_series(
                    [bar], splits.get(bar.listing_id, []), self._rules, previous.get(bar.listing_id)
                )
            ]
            result.bars = await write_bars(
                uow,
                checked,
                {(listing_id, day): bar for listing_id, bar in stored.items()},
                received_at,
                settle_volume=True,
            )
            rechecked = await recheck_bars(uow, ids, self._rules, day - RECHECK_DAYS)
            result.bars.rechecked = len(rechecked)
            await uow.trading_days.add([day], received_at)
            await uow.commit()
        return result
