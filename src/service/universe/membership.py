"""Who is in the US universe (research R-103, R-105; 003 R-214). Pure: no I/O, `today` passed in.

Rules in order; the first that fails is the reason:
1. listed on NYSE/Nasdaq; 2. size (admission threshold for a newcomer or an inactive company,
the retain buffer for an active one): on market cap when the job has a recent one, else on the
public float; 3. liquidity, when the job measured it (2.0.0); 4. latest annual report is a 10-K
filed within the limit; 5. SIC not excluded (and present, for BDCs); 6. entity type allowed.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from client.edgar.payloads import Frame, Submissions
from model.domain.company import CompanyStatus, InactiveReason, PublicFloat
from model.rules.universe_rules import SizeMeasure, UniverseRules
from service.universe.calendar import months_before
from service.universe.liquidity import Liquidity
from service.universe.market_size import MarketCapSize

FOREIGN_ANNUAL_FORMS = frozenset({"20-F", "20-F/A", "40-F", "40-F/A"})


@dataclass(frozen=True)
class PriorState:
    """What the `companies` row said before this run."""

    status: CompanyStatus
    public_float_as_of: date | None
    below_retain_count: int
    size_below_since: date | None = None
    liquidity_below_since: date | None = None


@dataclass(frozen=True)
class MarketChecks:
    """What universe-rules 2.0.0 measured for the company (R-214). `size` None: judged on the
    public float as in 002. `liquidity` None: not measured."""

    size: MarketCapSize | None = None
    liquidity: Liquidity | None = None


@dataclass(frozen=True)
class Verdict:
    admitted: bool
    reason: InactiveReason | None
    size_unknown: bool
    below_retain_count: int
    latest_annual_accession: str | None
    size_measure: SizeMeasure = SizeMeasure.PUBLIC_FLOAT
    size_below_since: date | None = None
    liquidity_below_since: date | None = None
    # The first failing rule other than size and liquidity: a newcomer is "not admitted" for
    # size or liquidity only when it passes every other rule.
    other_reason: InactiveReason | None = None


def latest_floats(newest_first: Sequence[Frame], listed: Iterable[int]) -> dict[int, PublicFloat]:
    """Each listed CIK's latest non-zero float; frames are given newest quarter first."""
    wanted = set(listed)
    floats: dict[int, PublicFloat] = {}
    for frame in newest_first:
        for row in frame.floats():
            if row.cik in wanted and row.cik not in floats:
                floats[row.cik] = PublicFloat(amount=row.val, as_of=row.end)
    return floats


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
    market: MarketChecks | None = None,
) -> Verdict:
    market = market or MarketChecks()
    by_float = _size(rules, public_float, prior)
    size_passes = market.size.passes if market.size is not None else by_float.passes
    liquidity_passes = market.liquidity is None or market.liquidity.passes
    other = _annual_report(rules, submissions, today)
    if other is None and _excluded_type(rules, submissions):
        other = InactiveReason.EXCLUDED_TYPE
    reason: InactiveReason | None
    if not listed:
        reason = InactiveReason.NOT_LISTED
    elif not size_passes:
        reason = InactiveReason.BELOW_SIZE_THRESHOLD
    elif not liquidity_passes:
        reason = InactiveReason.BELOW_LIQUIDITY_THRESHOLD
    else:
        reason = other
    annual = submissions.latest(set(rules.annual_report_forms)) if submissions else None
    carried_size = prior.size_below_since if prior else None
    return Verdict(
        admitted=reason is None,
        reason=reason,
        size_unknown=by_float.size_unknown if market.size is None else False,
        below_retain_count=by_float.below_retain_count,
        latest_annual_accession=annual.accession_number if annual else None,
        size_measure=SizeMeasure.PUBLIC_FLOAT if market.size is None else SizeMeasure.MARKET_CAP,
        size_below_since=carried_size if market.size is None else market.size.below_since,
        liquidity_below_since=(
            market.liquidity.below_since
            if market.liquidity is not None
            else (prior.liquidity_below_since if prior else None)
        ),
        other_reason=other if listed else InactiveReason.NOT_LISTED,
    )
