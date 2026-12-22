"""Universe membership (research R-103, R-105): rules in order, the first failure is the reason,
and the retain buffer keeps admitted companies through a crash."""

from datetime import date

import pytest

from client.edgar.payloads import Submissions
from model.domain.company import CompanyStatus, InactiveReason, PublicFloat
from service.universe.calendar import months_before
from service.universe.membership import PriorState, evaluate, latest_floats
from tests.unit.service.universe.support import RULES, TODAY, float_of, frame, submissions


def judge(
    *,
    listed: bool = True,
    public_float: PublicFloat | None = None,
    filed: Submissions | None = None,
    prior: PriorState | None = None,
) -> tuple[bool, InactiveReason | None]:
    verdict = evaluate(
        RULES,
        listed=listed,
        public_float=float_of("2.5") if public_float is None and prior is None else public_float,
        submissions=filed if filed is not None else submissions(),
        prior=prior,
        today=TODAY,
    )
    return verdict.admitted, verdict.reason


def active(as_of: date = date(2025, 6, 30), count: int = 0) -> PriorState:
    return PriorState(
        status=CompanyStatus.ACTIVE, public_float_as_of=as_of, below_retain_count=count
    )


def test_a_listed_large_10k_operating_company_is_admitted() -> None:
    assert judge() == (True, None)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ({"listed": False, "public_float": float_of("0.1")}, InactiveReason.NOT_LISTED),
        (
            {"public_float": float_of("0.5"), "filed": submissions(sic="6770")},
            InactiveReason.BELOW_SIZE_THRESHOLD,
        ),
        (
            {
                "filed": submissions(
                    sic="", entity_type="other", filings=(("a", "20-F", "2026-04-16"),)
                )
            },
            InactiveReason.NOT_A_10K_FILER,
        ),
        (
            {
                "filed": submissions(
                    filings=(("a", "40-F", "2026-03-01"), ("b", "10-K", "2024-03-01"))
                )
            },
            InactiveReason.NOT_A_10K_FILER,
        ),
        (
            {"filed": submissions(filings=(("a", "10-K", "2025-06-10"),))},
            InactiveReason.NO_RECENT_ANNUAL_REPORT,
        ),
        (
            {"filed": submissions(filings=(("a", "10-Q", "2026-11-01"),))},
            InactiveReason.NO_RECENT_ANNUAL_REPORT,
        ),
        ({"filed": submissions(sic="6770")}, InactiveReason.EXCLUDED_TYPE),
        ({"filed": submissions(sic="6722")}, InactiveReason.EXCLUDED_TYPE),
        ({"filed": submissions(sic="6726")}, InactiveReason.EXCLUDED_TYPE),
        ({"filed": submissions(sic="6221")}, InactiveReason.EXCLUDED_TYPE),
        ({"filed": submissions(entity_type="other")}, InactiveReason.EXCLUDED_TYPE),
    ],
)
def test_the_first_failing_rule_is_the_reason(
    case: dict[str, object], expected: InactiveReason
) -> None:
    assert judge(**case) == (False, expected)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("ticker", "cik"), [("ARCC", 1287750), ("FSK", 1422183), ("OBDC", 1655888)]
)
def test_bdcs_without_a_sic_are_excluded(ticker: str, cik: int) -> None:
    bdc = submissions(cik=cik, sic="")

    assert bdc.sic is None
    assert judge(filed=bdc) == (False, InactiveReason.EXCLUDED_TYPE), ticker


def test_a_10k_amendment_counts_as_the_annual_report_and_sets_the_accession() -> None:
    filed = submissions(
        filings=(
            ("q", "10-Q", "2026-05-01"),
            ("amend", "10-K/A", "2026-03-23"),
            ("orig", "10-K", "2026-02-11"),
        )
    )

    verdict = evaluate(
        RULES, listed=True, public_float=float_of("3"), submissions=filed, prior=None, today=TODAY
    )

    assert verdict.admitted
    assert verdict.latest_annual_accession == "amend"


def test_no_submissions_means_no_recent_annual_report() -> None:
    verdict = evaluate(
        RULES, listed=True, public_float=float_of("3"), submissions=None, prior=None, today=TODAY
    )

    assert (verdict.admitted, verdict.reason) == (False, InactiveReason.NO_RECENT_ANNUAL_REPORT)


def test_a_new_company_needs_the_admission_threshold() -> None:
    assert judge(public_float=float_of("2.0"))[0]
    assert judge(public_float=float_of("1.5")) == (False, InactiveReason.BELOW_SIZE_THRESHOLD)


def test_a_new_company_without_a_float_is_not_admitted() -> None:
    verdict = evaluate(
        RULES, listed=True, public_float=None, submissions=submissions(), prior=None, today=TODAY
    )

    assert (verdict.admitted, verdict.reason) == (False, InactiveReason.BELOW_SIZE_THRESHOLD)


def test_an_active_company_without_a_float_stays_active_with_size_unknown() -> None:
    verdict = evaluate(
        RULES,
        listed=True,
        public_float=None,
        submissions=submissions(),
        prior=active(count=1),
        today=TODAY,
    )

    assert verdict.admitted
    assert verdict.size_unknown
    assert verdict.below_retain_count == 1


def test_the_retain_buffer_keeps_a_crashed_company_for_two_annual_floats() -> None:
    """Admitted at 2.5B; 1.4B; 0.8B; the same 0.8B again; 0.8B a year later; back to 2.1B."""
    steps = [
        (float_of("1.4", date(2024, 6, 30)), True, 0),
        (float_of("0.8", date(2025, 6, 30)), True, 1),
        (float_of("0.8", date(2025, 6, 30)), True, 1),  # same float seen again: no change
        (float_of("0.8", date(2026, 6, 30)), False, 2),
    ]
    prior = active(as_of=date(2023, 6, 30))
    for public_float, admitted, count in steps:
        verdict = evaluate(
            RULES,
            listed=True,
            public_float=public_float,
            submissions=submissions(),
            prior=prior,
            today=TODAY,
        )
        assert (verdict.admitted, verdict.below_retain_count) == (admitted, count), public_float
        assert verdict.size_unknown is False
        prior = PriorState(
            status=CompanyStatus.ACTIVE if admitted else CompanyStatus.INACTIVE,
            public_float_as_of=public_float.as_of,
            below_retain_count=count,
        )
    assert verdict.reason is InactiveReason.BELOW_SIZE_THRESHOLD

    back = evaluate(
        RULES,
        listed=True,
        public_float=float_of("2.1", date(2027, 6, 30)),
        submissions=submissions(),
        prior=prior,
        today=TODAY,
    )
    assert (back.admitted, back.below_retain_count) == (True, 0)


def test_an_inactive_company_needs_the_admission_threshold_to_return() -> None:
    prior = PriorState(
        status=CompanyStatus.INACTIVE, public_float_as_of=date(2025, 6, 30), below_retain_count=2
    )

    verdict = evaluate(
        RULES,
        listed=True,
        public_float=float_of("1.5", date(2026, 6, 30)),
        submissions=submissions(),
        prior=prior,
        today=TODAY,
    )

    assert (verdict.admitted, verdict.reason) == (False, InactiveReason.BELOW_SIZE_THRESHOLD)


def test_a_float_back_above_the_retain_level_resets_the_count() -> None:
    verdict = evaluate(
        RULES,
        listed=True,
        public_float=float_of("1.2", date(2026, 6, 30)),
        submissions=submissions(),
        prior=active(count=1),
        today=TODAY,
    )

    assert (verdict.admitted, verdict.below_retain_count) == (True, 0)


def test_the_latest_float_across_frames_wins_and_zero_floats_are_ignored() -> None:
    newest_first = [
        frame((1, "0", date(2026, 9, 30))),
        frame((1, "3000000000", date(2026, 3, 31)), (2, "5000000000", date(2026, 3, 31))),
        frame((1, "1000000000", date(2025, 3, 31)), (3, "7000000000", date(2025, 3, 31))),
    ]

    floats = latest_floats(newest_first, listed={1, 2})

    assert set(floats) == {1, 2}
    assert floats[1].amount == 3_000_000_000
    assert floats[1].as_of == date(2026, 3, 31)


def test_months_before_clamps_to_the_end_of_a_short_month() -> None:
    assert months_before(date(2026, 8, 31), 18) == date(2025, 2, 28)
    assert months_before(date(2026, 12, 11), 18) == date(2025, 6, 11)
