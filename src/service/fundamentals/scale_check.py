"""Stored versions wrong in scale (003 T117): a filing that tagged a value x1,000 or x1,000,000,
such as Berkshire's 2011 10-K giving FY2008-2009 diluted shares as 1.55 trillion.

Only a period with two or more versions is looked at, so steady growth or a crash is never taken
for an error. When two versions of one period differ by `scale_ratio` or more, the version
nearest the company's other years (the median of their latest values, within
`scale_neighbour_years`) stands, and every version that far from it is excluded. Without
neighbours nothing is decided. Pure: the job reads the stored rows and writes the result.
"""

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from statistics import median

from model.domain.fact import ExclusionReason, FactExclusion, StoredValue
from model.domain.period import PeriodKind

type _Key = tuple[str, PeriodKind, object]


def _ratio(a: Decimal, b: Decimal) -> Decimal:
    high, low = max(a, b), min(a, b)
    return high / low


def _neighbour_median(
    latest: dict[_Key, StoredValue], key: _Key, year: int, years: int
) -> Decimal | None:
    fact, kind, _ = key
    values = [
        abs(v.value)
        for k, v in latest.items()
        if k != key
        and k[0] == fact
        and k[1] == kind
        and v.value != 0
        and abs(v.period.fiscal_year - year) <= years
    ]
    return Decimal(median(values)) if values else None


def scale_exclusions(
    stored: Sequence[StoredValue], *, ratio: Decimal, neighbour_years: int
) -> list[FactExclusion]:
    """The versions to exclude that `fact_exclusions` does not hold yet."""
    usable = [v for v in stored if not v.excluded and v.fact_id is not None]
    groups: dict[_Key, list[StoredValue]] = defaultdict(list)
    for value in usable:
        groups[(value.fact_key, value.period.kind, value.period.end)].append(value)
    latest = {
        key: max(versions, key=lambda v: (v.filed_on, v.accession_number))
        for key, versions in groups.items()
    }
    found: list[FactExclusion] = []
    for key, versions in groups.items():
        nonzero = [v for v in versions if v.value != 0]
        if len(nonzero) < 2:
            continue
        sizes = [abs(v.value) for v in nonzero]
        if max(sizes) / min(sizes) < ratio:
            continue
        reference = _neighbour_median(latest, key, nonzero[0].period.fiscal_year, neighbour_years)
        if reference is None:
            continue
        standing = min(nonzero, key=lambda v: _ratio(abs(v.value), reference))
        for version in nonzero:
            off = _ratio(abs(version.value), abs(standing.value))
            if version is not standing and off >= ratio and version.fact_id is not None:
                found.append(
                    FactExclusion(
                        fact_id=version.fact_id,
                        reason=ExclusionReason.SCALE,
                        detail=(
                            f"{version.value.normalize():f} is {off:.0f}x the version filed "
                            f"{standing.filed_on} ({standing.accession_number}); "
                            f"other years' median {reference:.0f}"
                        )[:200],
                    )
                )
    return found
