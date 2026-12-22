"""Split factors (003 research R-202, R-212): prices are stored as traded and put on one basis
on read.

factor(splits, t, D) = product of numerator/denominator over splits with t < effective_date <= D.
A price on trade date t, seen on D's basis, is price / factor; a share count reported for t is
shares x factor. The factor is an exact Fraction; only the final value is rounded.
"""

from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction

from model.domain.corporate_action import Split

# numeric(18,6) in price_bars and the measure tables.
PRICE_QUANTUM = Decimal("0.000001")


def factor(splits: Iterable[Split], t: date, d: date) -> Fraction:
    if t > d:
        raise ValueError(f"trade date {t} must be on or before basis date {d}")
    result = Fraction(1)
    for split in splits:
        if t < split.effective_date <= d:
            result *= split.ratio
    return result


def adjust_price(price: Decimal, split_factor: Fraction) -> Decimal:
    """price / factor, rounded half-even to 6 decimals."""
    exact = Fraction(price) / split_factor
    quotient = Decimal(exact.numerator) / Decimal(exact.denominator)
    return quotient.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)


def adjust_shares(shares: int, split_factor: Fraction) -> int:
    """shares x factor, rounded half-even to a whole share."""
    return round(shares * split_factor)
