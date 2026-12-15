"""Coverage of one company, from its mapping and gaps (research R-114, R-115, FR-021a). Pure.

"Has 10+ years" is decided on the scorecard's core facts only, so a bank is never measured on
lines only general companies report. Fallback and derived values count, as they are values.
"""

import calendar
from collections import Counter
from collections.abc import Sequence
from datetime import date

from model.domain.coverage import Coverage
from model.domain.gap import Gap, GapReason
from model.domain.period import PeriodKind
from model.rules.fact_rules import FactRules
from model.rules.universe_rules import Scorecard
from service.fundamentals.fact_mapper import Mapping


def add_months(day: date, months: int) -> date:
    """`day` moved `months` later, clamped to the last day of a shorter month."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def compute_coverage(
    mapping: Mapping, gaps: Sequence[Gap], rules: FactRules, scorecard: Scorecard
) -> Coverage:
    core_years = {
        key: len(
            {
                o.period.fiscal_year
                for o in mapping.series.get(key, [])
                if o.period.kind is PeriodKind.ANNUAL
            }
        )
        for key in rules.core_facts[scorecard]
    }
    # The report period of the annual filings, not instants: cover-page facts are dated later.
    annual_forms = set(rules.annual_forms)
    annual = [f for f in mapping.filings.values() if f.form in annual_forms]
    last_end = max((f.period_end for f in annual if f.period_end is not None), default=None)
    filed = [f.filed_on for f in annual]
    reasons = Counter(gap.reason for gap in gaps)
    years = mapping.annual_years
    return Coverage(
        core_years=core_years,
        min_core_years=min(core_years.values(), default=0),
        gaps_not_reported=reasons[GapReason.NOT_REPORTED],
        gaps_no_mapped_line=reasons[GapReason.NO_MAPPED_LINE],
        gaps_failed_check=reasons[GapReason.FAILED_CHECK],
        first_fiscal_year=years[0] if years else None,
        last_fiscal_year=years[-1] if years else None,
        last_fiscal_year_end=last_end,
        last_annual_filed_on=max(filed, default=None),
        fundamentals_stale_after=(
            add_months(last_end, rules.stale_after_months) if last_end is not None else None
        ),
    )
