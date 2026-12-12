"""The gaps of one company: applicable facts with no usable value for a fiscal year (R-111,
R-114). Pure; derived from the mapping, so the stored set can be replaced on every load."""

from collections.abc import Sequence

from model.domain.gap import Gap, GapReason
from model.domain.period import PeriodKind
from model.rules.fact_rules import FactRules
from model.rules.universe_rules import Scorecard
from service.fundamentals.fact_mapper import Failure, Mapping


def _latest_failures(failures: Sequence[Failure], fact_key: str) -> dict[int, Failure]:
    latest: dict[int, Failure] = {}
    for failure in sorted(
        failures, key=lambda f: (f.observation.filed_on, f.observation.accession_number)
    ):
        observation = failure.observation
        if observation.fact_key == fact_key and observation.period.kind is PeriodKind.ANNUAL:
            latest[observation.period.fiscal_year] = failure
    return latest


def find_gaps(mapping: Mapping, rules: FactRules, scorecard: Scorecard) -> list[Gap]:
    """Every applicable fact x fiscal year (first to latest annual year) without a value.

    - `NOT_REPORTED`: the fact has no value in any year (the line is absent).
    - `NO_MAPPED_LINE`: it has values in other years, not this one.
    - `FAILED_CHECK`: a value was reported but failed a check (raw value kept).
    Optional facts only ever produce `FAILED_CHECK` gaps.
    """
    if not mapping.annual_years:
        return []
    years = range(mapping.annual_years[0], mapping.annual_years[-1] + 1)
    optional = set(rules.optional_facts)
    gaps: list[Gap] = []
    for key in rules.applicable(scorecard):
        valued = {
            o.period.fiscal_year
            for o in mapping.series.get(key, [])
            if o.period.kind is PeriodKind.ANNUAL
        }
        failed = _latest_failures(mapping.failures, key)
        absent = GapReason.NO_MAPPED_LINE if valued else GapReason.NOT_REPORTED
        for year in years:
            if year in valued:
                continue
            failure = failed.get(year)
            if failure is not None:
                o = failure.observation
                gaps.append(
                    Gap(
                        fact_key=key,
                        fiscal_year=year,
                        reason=GapReason.FAILED_CHECK,
                        check_name=failure.check,
                        raw_value=o.value,
                        raw_unit=o.unit,
                        accession_number=o.accession_number,
                    )
                )
            elif key not in optional:
                gaps.append(Gap(fact_key=key, fiscal_year=year, reason=absent))
    return gaps
