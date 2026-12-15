"""Which reported periods are fiscal years, and which fiscal year each belongs to (research R-110).

Pure: built from one company's `companyfacts` and the fact rules, no I/O.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from client.edgar.payloads import CompanyFacts
from model.domain.period import Period, PeriodKind
from model.rules.fact_rules import FactRules

TRANSITION_MIN_DAYS = 30
# A period starts the day after the previous one ends; 52/53-week years drift by a few days.
ADJACENT_DAYS = 3
FIRST_HALF_LAST_MONTH = 5


def fiscal_year(end: date) -> int:
    """`year(end)` for June-December ends, else the year before (Compustat convention, R-110).

    A fiscal year is labelled by the calendar year holding most of its months, so Walmart's year
    ending 31 January 2025 and a 53-week year ending 2 January 2025 are both 2024.
    """
    return end.year if end.month > FIRST_HALF_LAST_MONTH else end.year - 1


def _days(start: date, end: date) -> int:
    return (end - start).days


@dataclass(frozen=True)
class _Duration:
    start: date
    end: date
    form: str
    accession: str


class Calendar:
    """A company's fiscal periods, read from the durations its annual filings report."""

    def __init__(self, durations: Iterable[_Duration], rules: FactRules) -> None:
        low, high = rules.annual_duration_days
        self._tolerance = timedelta(days=rules.instant_fye_tolerance_days)
        found = list(durations)
        self._annual = sorted(
            {(d.start, d.end) for d in found if low <= _days(d.start, d.end) <= high}
        )
        short = {
            (d.start, d.end, d.form)
            for d in found
            if TRANSITION_MIN_DAYS <= _days(d.start, d.end) < low
        }
        self._transition = sorted(
            {(start, end) for start, end, form in short if self._is_transition(start, end, form)}
        )
        ends: dict[str, date] = {}
        for d in found:
            if (d.start, d.end) in self._annual or (d.start, d.end) in self._transition:
                ends[d.accession] = max(ends.get(d.accession, d.end), d.end)
        self._accession_end = ends

    @classmethod
    def of(cls, facts: CompanyFacts, rules: FactRules) -> Calendar:
        forms = set(rules.annual_forms)
        durations = (
            _Duration(row.start, row.end, row.form, row.accn)
            for concepts in facts.facts.values()
            for concept in concepts.values()
            for rows in concept.units.values()
            for row in rows
            if row.start is not None and row.form in forms
        )
        return cls(durations, rules)

    def _is_transition(self, start: date, end: date, form: str) -> bool:
        """A 10-KT period, or a short period sitting exactly between two fiscal years: the
        months a company reports when it moves its year end (spec edge case)."""
        if form.startswith("10-KT"):
            return True
        slack = timedelta(days=ADJACENT_DAYS)
        after_a_year = any(abs(start - (e + timedelta(days=1))) <= slack for _, e in self._annual)
        before_a_year = any(abs((s - timedelta(days=1)) - end) <= slack for s, _ in self._annual)
        return after_a_year and before_a_year

    @property
    def annual_years(self) -> list[int]:
        """Fiscal years with an annual duration, oldest first."""
        return sorted({fiscal_year(end) for _, end in self._annual})

    def duration(self, start: date, end: date) -> Period | None:
        if (start, end) in self._annual:
            return Period(
                kind=PeriodKind.ANNUAL, start=start, end=end, fiscal_year=fiscal_year(end)
            )
        if (start, end) in self._transition:
            return Period(
                kind=PeriodKind.TRANSITION, start=start, end=end, fiscal_year=fiscal_year(end)
            )
        return None

    def instant(self, end: date) -> Period | None:
        """A balance-sheet date kept only on (± tolerance) a fiscal-year or transition end."""
        # The day before the first fiscal year starts is a year end too: the opening balance
        # sheet in a company's earliest annual report (Apple's 2006-09-30 equity and cash).
        annual_ends = [e for _, e in self._annual] + [
            s - timedelta(days=1) for s, _ in self._annual
        ]
        for kind, ends in (
            (PeriodKind.ANNUAL, annual_ends),
            (PeriodKind.TRANSITION, [e for _, e in self._transition]),
        ):
            near = [e for e in ends if abs(e - end) <= self._tolerance]
            if near:
                year_end = min(near, key=lambda e: abs(e - end))
                return Period(kind=kind, start=None, end=end, fiscal_year=fiscal_year(year_end))
        return None

    def cover(self, accession: str, end: date) -> Period | None:
        """A cover-page value (public float, shares outstanding) belongs to the fiscal year of the
        report that contains it, and keeps its own date (R-110)."""
        report_end = self._accession_end.get(accession)
        if report_end is None:
            return None
        kind = (
            PeriodKind.TRANSITION
            if any(e == report_end for _, e in self._transition)
            and not any(e == report_end for _, e in self._annual)
            else PeriodKind.ANNUAL
        )
        return Period(kind=kind, start=None, end=end, fiscal_year=fiscal_year(report_end))

    def report_end(self, accession: str) -> date | None:
        """The end of the period an annual filing reports on, when it reports one."""
        return self._accession_end.get(accession)
