"""Load a synthetic price series (tests/fixtures/synthetic/prices, T024) as domain objects."""

import json
from datetime import date
from typing import Any
from uuid import UUID

from client.eodhd.payloads import EodBar
from client.eodhd.payloads import Split as SplitRow
from config.edgar import PROJECT_ROOT
from model.domain.corporate_action import Split
from model.domain.price_bar import PriceBar

PRICES = PROJECT_ROOT / "tests" / "fixtures" / "synthetic" / "prices"
LISTING_ID = UUID("00000000-0000-0000-0000-0000000000a1")


def content(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((PRICES / f"{name}.json").read_text(encoding="utf-8"))
    return loaded


def to_bar(row: EodBar, listing_id: UUID = LISTING_ID, check_failed: str | None = None) -> PriceBar:
    return PriceBar(
        listing_id=listing_id,
        trade_date=row.date,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        currency="USD",
        check_failed=check_failed,
    )


def series(name: str, listing_id: UUID = LISTING_ID) -> tuple[list[PriceBar], list[Split]]:
    """The file's bars (with `failed_dates` marked as failing `max_daily_move`) and splits."""
    data = content(name)
    failed = {date.fromisoformat(day) for day in data.get("failed_dates", [])}
    bars = [
        to_bar(row, listing_id, "max_daily_move" if row.date in failed else None)
        for row in (EodBar.model_validate(raw) for raw in data["bars"])
    ]
    splits = [
        Split(
            listing_id=listing_id,
            effective_date=row.date,
            numerator=row.numerator,
            denominator=row.denominator,
        )
        for row in (SplitRow.model_validate(raw) for raw in data["splits"])
    ]
    return bars, splits
