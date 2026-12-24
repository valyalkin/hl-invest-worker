"""Provider rows -> domain objects for one listing (003 research R-202). Pure."""

from uuid import UUID

from client.eodhd.payloads import BulkDividend, BulkSplit, Dividend, EodBar
from client.eodhd.payloads import Split as SplitRow
from model.domain.corporate_action import CashDividend, Split
from model.domain.price_bar import PriceBar

CURRENCY = "USD"
EXCHANGE_SUFFIX = ".US"


def provider_code(provider_symbol: str) -> str:
    """`BRK-B.US` -> `BRK-B`, the `code` of a bulk row."""
    return provider_symbol.removesuffix(EXCHANGE_SUFFIX)


def to_price_bar(row: EodBar, listing_id: UUID) -> PriceBar:
    return PriceBar(
        listing_id=listing_id,
        trade_date=row.date,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        currency=CURRENCY,
    )


def to_split(row: SplitRow | BulkSplit, listing_id: UUID) -> Split:
    return Split(
        listing_id=listing_id,
        effective_date=row.date,
        numerator=row.numerator,
        denominator=row.denominator,
    )


def to_dividend(row: Dividend | BulkDividend, listing_id: UUID) -> CashDividend:
    return CashDividend(
        listing_id=listing_id, ex_date=row.ex_date, amount=row.amount, currency=row.currency
    )
