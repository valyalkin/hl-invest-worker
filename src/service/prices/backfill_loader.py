"""First load of a listing's history (worker-cli.md step 5, research R-203, R-204): `eod` from
`history_start`, `splits` and `div` (3 calls), then one transaction for the listing, which ends
by setting `history_loaded_at`. A listing reloaded after a long outage is compared bar by bar,
so a changed past bar becomes a correction, never an overwrite."""

from collections.abc import Callable
from datetime import date, datetime

from client.eodhd.eodhd_client import EodhdClient
from model.domain.market_target import PriceListing
from model.rules.market_rules import MarketRules
from service.prices.bar_checks import check_series
from service.prices.bar_writer import WriteResult, write_bars
from service.prices.conversions import to_dividend, to_price_bar, to_split
from service.prices.prices_types import UnitOfWorkFactory


class BackfillLoader:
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

    async def load_calendar(self, through: date) -> list[date]:
        """The reference symbol's trading days from `history_start` (1 call, research R-208)."""
        rows = await self._client.eod(
            self._rules.reference_symbol, self._rules.history_start, through
        )
        days = sorted({row.date for row in rows})
        async with self._unit_of_work() as uow:
            await uow.trading_days.add(days, self._now())
            await uow.commit()
        return days

    async def load_listing(self, listing: PriceListing, through: date) -> WriteResult:
        symbol = listing.provider_symbol
        rows = await self._client.eod(symbol, self._rules.history_start, through)
        split_rows = await self._client.splits(symbol)
        dividend_rows = await self._client.dividends(symbol)
        received_at = self._now()
        splits = [to_split(row, listing.listing_id) for row in split_rows]
        checked = check_series(
            [to_price_bar(row, listing.listing_id) for row in rows], splits, self._rules
        )
        async with self._unit_of_work() as uow:
            await uow.corporate_actions.insert_splits(splits, received_at)
            await uow.corporate_actions.insert_dividends(
                [to_dividend(row, listing.listing_id) for row in dividend_rows], received_at
            )
            stored = {
                (bar.listing_id, bar.trade_date): bar
                for bar in await uow.price_bars.history(listing.listing_id)
            }
            result = await write_bars(uow, checked, stored, received_at)
            await uow.market_targets.mark_history_loaded(listing.listing_id, received_at)
            await uow.commit()
        return result
