"""The checks a mapped value must pass before it is stored (research R-111). Pure."""

import re
from collections.abc import Sequence
from decimal import Decimal

from model.domain.fact import Observation
from model.rules.fact_rules import CheckName, FactRule, UnitKind

MONEY_LIMIT = Decimal(10) ** 14
SHARES_LIMIT = Decimal(10) ** 13
_UNITS = {
    UnitKind.MONEY: re.compile(r"^[A-Z]{3}$"),
    UnitKind.SHARES: re.compile(r"^shares$"),
    UnitKind.PER_SHARE: re.compile(r"^[A-Z]{3}/shares$"),
}


def unit_matches(unit: str, kind: UnitKind) -> bool:
    return _UNITS[kind].match(unit) is not None


def failed_check(
    observation: Observation, rule: FactRule, total_assets: Decimal | None
) -> CheckName | None:
    """The first per-value check this value fails, in the rule's order; None when it passes.

    `SINGLE_CURRENCY` looks at a whole period, so [mixed_currencies] covers it.
    `NOT_ABOVE_TOTAL_ASSETS` passes when total assets for the period are unknown.
    """
    value = observation.value
    limit = SHARES_LIMIT if rule.unit is UnitKind.SHARES else MONEY_LIMIT
    failures = {
        CheckName.UNIT_MATCHES: not unit_matches(observation.unit, rule.unit),
        CheckName.NON_NEGATIVE: value < 0,
        CheckName.POSITIVE: value <= 0,
        CheckName.NOT_ABOVE_TOTAL_ASSETS: total_assets is not None and value > total_assets,
        CheckName.MAGNITUDE: abs(value) >= limit,
        CheckName.SINGLE_CURRENCY: False,
    }
    return next((check for check in rule.checks if failures[check]), None)


def mixed_currencies(observations: Sequence[Observation], rule: FactRule) -> bool:
    """True when one period's values come in more than one currency: none of them is kept, as
    no currency may be picked over another (R-111)."""
    if CheckName.SINGLE_CURRENCY not in rule.checks:
        return False
    currencies = {o.currency for o in observations if o.currency is not None}
    return len(currencies) > 1
