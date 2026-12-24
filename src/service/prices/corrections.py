"""Is an incoming bar new, unchanged, or a provider correction? (research R-206, FR-006). Pure."""

from enum import StrEnum

from model.domain.price_bar import PriceBar


class BarChange(StrEnum):
    NEW = "NEW"
    UNCHANGED = "UNCHANGED"
    CORRECTED = "CORRECTED"


FIELDS = ("open", "high", "low", "close", "volume", "currency")


def compare(stored: PriceBar | None, incoming: PriceBar) -> BarChange:
    """Prices compare by value (100.5 equals 100.500000 from numeric(18,6)); the check result is
    not part of the comparison, since it is derived from the values."""
    if stored is None:
        return BarChange.NEW
    if all(getattr(stored, name) == getattr(incoming, name) for name in FIELDS):
        return BarChange.UNCHANGED
    return BarChange.CORRECTED
