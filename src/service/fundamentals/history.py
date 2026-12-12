"""Which mapped values add information, and how each differs from the one before (R-110). Pure.

A value is stored when its period is new, or when it differs from the latest value known before
it. Comparatives repeated unchanged in later reports are not stored again, so the first filing
date of each value is what point-in-time reads see.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from fractions import Fraction

from model.domain.fact import ChangeKind, FactRow, Observation, StoredValue
from model.domain.period import Period
from model.rules.fact_rules import FactRules, UnitKind

type _Key = tuple[str, date | None, date]


def _key(fact_key: str, period: Period) -> _Key:
    # The database's uniqueness: (fact, period start, period end), whatever the kind or year.
    return (fact_key, period.start, period.end)


def split_ratio(previous: Decimal, new: Decimal, rules: FactRules) -> Fraction | None:
    """The configured split ratio `new / previous` is within tolerance of, if any."""
    if previous <= 0 or new <= 0:
        return None
    ratio = Fraction(new) / Fraction(previous)
    tolerance = Fraction(rules.split_ratio_tolerance)
    return next((r for r in rules.ratios if abs(ratio - r) <= tolerance * r), None)


def change_kind(previous: Decimal, new: Decimal, unit: UnitKind, rules: FactRules) -> ChangeKind:
    """`SPLIT` for a share or per-share value that moved by a split ratio; money facts never."""
    if unit is not UnitKind.MONEY and split_ratio(previous, new, rules) is not None:
        return ChangeKind.SPLIT
    return ChangeKind.RESTATEMENT


def new_rows(
    observations: Iterable[Observation],
    stored: Iterable[StoredValue],
    rules: FactRules,
) -> list[FactRow]:
    """The observations to insert, given what is already stored, each with its change kind."""
    known: dict[_Key, list[tuple[date, str, Decimal]]] = defaultdict(list)
    for value in stored:
        known[_key(value.fact_key, value.period)].append(
            (value.filed_on, value.accession_number, value.value)
        )
    incoming: dict[_Key, list[Observation]] = defaultdict(list)
    for observation in observations:
        incoming[_key(observation.fact_key, observation.period)].append(observation)

    rows: list[FactRow] = []
    for key, candidates in incoming.items():
        unit = rules.facts[key[0]].unit
        rows += _walk(candidates, known.get(key, []), unit, rules)
    return rows


def _walk(
    candidates: Sequence[Observation],
    known: Sequence[tuple[date, str, Decimal]],
    unit: UnitKind,
    rules: FactRules,
) -> list[FactRow]:
    """Merge stored and incoming values in filing order and keep the incoming ones that change
    the period's value."""
    stored_accessions = {accession for _, accession, _ in known}
    merged: list[tuple[date, str, Decimal, Observation | None]] = [
        (filed, accession, value, None) for filed, accession, value in known
    ]
    merged += [
        (o.filed_on, o.accession_number, o.value, o)
        for o in candidates
        if o.accession_number not in stored_accessions
    ]
    merged.sort(key=lambda item: (item[0], item[1]))
    rows: list[FactRow] = []
    previous: Decimal | None = None
    for _, _, value, observation in merged:
        if observation is not None and value != previous:
            kind = (
                ChangeKind.ORIGINAL
                if previous is None
                else change_kind(previous, value, unit, rules)
            )
            rows.append(FactRow(observation=observation, change_kind=kind))
        if observation is None or value != previous:
            previous = value
    return rows
