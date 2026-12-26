"""Writes checked bars: insert the new ones, correct the changed ones with a revision (research
R-206), leave the unchanged ones alone (idempotent, SC-008). With `settle_volume` (the daily
bulk, which re-reads only the last few trading days), a bar whose volume alone changed is
updated in place: the provider is still settling that day's volume, which is no correction."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from model.domain.price_bar import PriceBar
from repository.database.unit_of_work import UnitOfWork
from service.prices.corrections import BarChange, compare

log = logging.getLogger(__name__)


@dataclass
class WriteResult:
    received: int = 0
    rejected: int = 0
    inserted: int = 0
    corrected: int = 0
    volume_settled: int = 0
    # Listings whose stored check results changed when checked again.
    rechecked: int = 0
    # Listings with a bar inserted or corrected: their measures are due.
    listings: set[UUID] = field(default_factory=set)

    def add(self, other: WriteResult) -> None:
        self.received += other.received
        self.rejected += other.rejected
        self.inserted += other.inserted
        self.corrected += other.corrected
        self.volume_settled += other.volume_settled
        self.rechecked += other.rechecked
        self.listings |= other.listings

    @property
    def written(self) -> int:
        return self.inserted + self.corrected


async def write_bars(
    uow: UnitOfWork,
    checked: Sequence[PriceBar],
    stored: Mapping[tuple[UUID, date], PriceBar],
    received_at: datetime,
    *,
    settle_volume: bool = False,
) -> WriteResult:
    result = WriteResult(received=len(checked))
    new: list[PriceBar] = []
    for bar in checked:
        if bar.check_failed is not None:
            result.rejected += 1
            log.info(
                "price_bar_failed_check",
                extra={
                    "fields": {
                        "listingId": str(bar.listing_id),
                        "date": bar.trade_date.isoformat(),
                        "check": bar.check_failed,
                    }
                },
            )
        previous = stored.get((bar.listing_id, bar.trade_date))
        change = compare(previous, bar)
        if change is BarChange.NEW:
            new.append(bar)
        elif change is BarChange.VOLUME_ONLY and settle_volume and previous is not None:
            await uow.price_bars.settle_volume(previous, bar.volume, received_at)
            result.volume_settled += 1
            result.listings.add(bar.listing_id)
        elif change in (BarChange.CORRECTED, BarChange.VOLUME_ONLY) and previous is not None:
            await uow.price_bars.replace_with_revision(previous, bar, received_at)
            result.corrected += 1
            result.listings.add(bar.listing_id)
            log.info(
                "price_bar_corrected",
                extra={
                    "fields": {
                        "listingId": str(bar.listing_id),
                        "date": bar.trade_date.isoformat(),
                        "revision": previous.revision + 1,
                    }
                },
            )
    inserted = await uow.price_bars.insert_new(new, received_at)
    result.inserted = len(inserted)
    result.listings.update(inserted)
    return result
