"""Who is in the US universe (research R-103, R-105). Pure: no I/O, `today` passed in.

Rules in order; the first that fails is the reason:
1. listed on NYSE/Nasdaq; 2. size (admission threshold for a newcomer or an inactive company,
the retain buffer for an active one); 3. latest annual report is a 10-K filed within the limit;
4. SIC not excluded (and present, for BDCs); 5. entity type allowed.
"""

from calendar import monthrange
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from client.edgar.payloads import Frame, Submissions
from model.domain.company import CompanyStatus, InactiveReason, PublicFloat
from model.rules.universe_rules import UniverseRules

FOREIGN_ANNUAL_FORMS = frozenset({"20-F", "20-F/A", "40-F", "40-F/A"})
MONTHS_PER_YEAR = 12


@dataclass(frozen=True)
class PriorState:
    """What the `companies` row said before this run."""

    status: CompanyStatus
    public_float_as_of: date | None
    below_retain_count: int


@dataclass(frozen=True)
class Verdict:
    admitted: bool
    reason: InactiveReason | None
    size_unknown: bool
    below_retain_count: int
    latest_annual_accession: str | None


def latest_floats(newest_first: Sequence[Frame], listed: Iterable[int]) -> dict[int, PublicFloat]:
    """Each listed CIK's latest non-zero float; frames are given newest quarter first."""
    wanted = set(listed)
    floats: dict[int, PublicFloat] = {}
    for frame in newest_first:
        for row in frame.floats():
            if row.cik in wanted and row.cik not in floats:
                floats[row.cik] = PublicFloat(amount=row.val, as_of=row.end)
    return floats


def months_before(day: date, months: int) -> date:
    index = day.year * MONTHS_PER_YEAR + day.month - 1 - months
    year, month = divmod(index, MONTHS_PER_YEAR)
    return day.replace(year=year, month=month + 1, day=min(day.day, monthrange(year, month + 1)[1]))


@dataclass(frozen=True)
class _Size:
    passes: bool
    size_unknown: bool
    below_retain_count: int


def _size(
    rules: UniverseRules, public_float: PublicFloat | None, prior: PriorState | None
) -> _Size:
    if prior is None or prior.status is CompanyStatus.INACTIVE:
        passes = public_float is not None and public_float.amount >= rules.size_threshold_usd
        return _Size(passes=passes, size_unknown=False, below_retain_count=0)
    if public_float is None:
        return _Size(passes=True, size_unknown=True, below_retain_count=prior.below_retain_count)
    count = prior.below_retain_count
    if public_float.as_of != prior.public_float_as_of:  # a new annual float
        count = count + 1 if public_float.amount < rules.retain_threshold_usd else 0
    return _Size(
        passes=count < rules.retain_consecutive_reports,
        size_unknown=False,
        below_retain_count=count,
    )


def _annual_report(
    rules: UniverseRules, submissions: Submissions | None, today: date
) -> InactiveReason | None:
    if submissions is None:
        return InactiveReason.NO_RECENT_ANNUAL_REPORT
    latest = submissions.latest(set(rules.annual_report_forms) | FOREIGN_ANNUAL_FORMS)
    if latest is None:
        return InactiveReason.NO_RECENT_ANNUAL_REPORT
    if latest.form in FOREIGN_ANNUAL_FORMS:
        return InactiveReason.NOT_A_10K_FILER
    if latest.filing_date < months_before(today, rules.max_annual_report_age_months):
        return InactiveReason.NO_RECENT_ANNUAL_REPORT
    return None


def _excluded_type(rules: UniverseRules, submissions: Submissions | None) -> bool:
    if submissions is None:
        return False
    sic = submissions.sic
    if (sic is None and rules.exclude_missing_sic) or sic in rules.excluded_sic_codes:
        return True
    return submissions.entity_type not in rules.allowed_entity_types


def evaluate(
    rules: UniverseRules,
    *,
    listed: bool,
    public_float: PublicFloat | None,
    submissions: Submissions | None,
    prior: PriorState | None,
    today: date,
) -> Verdict:
    size = _size(rules, public_float, prior)
    reason: InactiveReason | None
    if not listed:
        reason = InactiveReason.NOT_LISTED
    elif not size.passes:
        reason = InactiveReason.BELOW_SIZE_THRESHOLD
    else:
        reason = _annual_report(rules, submissions, today)
        if reason is None and _excluded_type(rules, submissions):
            reason = InactiveReason.EXCLUDED_TYPE
    annual = submissions.latest(set(rules.annual_report_forms)) if submissions else None
    return Verdict(
        admitted=reason is None,
        reason=reason,
        size_unknown=size.size_unknown,
        below_retain_count=size.below_retain_count,
        latest_annual_accession=annual.accession_number if annual else None,
    )
