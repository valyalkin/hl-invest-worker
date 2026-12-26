"""Is an incoming bar new, unchanged, a settling volume or a correction? (research R-206,
FR-006). Pure."""

from enum import StrEnum

from model.domain.price_bar import PriceBar


class BarChange(StrEnum):
    NEW = "NEW"
    UNCHANGED = "UNCHANGED"
    # Only the volume differs: the provider settles a recent day's volume for a few days after
    # the close. The daily bulk updates it in place; anywhere else it is a correction.
    VOLUME_ONLY = "VOLUME_ONLY"
    CORRECTED = "CORRECTED"


PRICE_FIELDS = ("open", "high", "low", "close", "currency")
FIELDS = (*PRICE_FIELDS, "volume")


def compare(stored: PriceBar | None, incoming: PriceBar) -> BarChange:
    """Prices compare by value (100.5 equals 100.500000 from numeric(18,6)); the check result is
    not part of the comparison, since it is derived from the values."""
    if stored is None:
        return BarChange.NEW
    if any(getattr(stored, name) != getattr(incoming, name) for name in PRICE_FIELDS):
        return BarChange.CORRECTED
    if stored.volume != incoming.volume:
        return BarChange.VOLUME_ONLY
    return BarChange.UNCHANGED
