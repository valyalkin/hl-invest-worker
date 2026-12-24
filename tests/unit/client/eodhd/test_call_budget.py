"""The daily call budget (T019, research R-204, FR-027): a request that would cross it is never
sent, and the budget a run may spend comes from what the account has left today."""

import pytest

from client.eodhd.call_budget import BudgetReached, CallBudget, allowed_from
from client.eodhd.payloads import UserInfo
from config.eodhd import EODHD_PLAN_DAILY_LIMIT


def user(used: int, limit: int = 10_000) -> UserInfo:
    return UserInfo.model_validate({"apiRequests": used, "dailyRateLimit": limit})


def test_spending_within_the_budget_is_counted() -> None:
    budget = CallBudget(allowed=250)

    budget.spend(100)
    budget.spend(100)
    budget.spend(1)

    assert budget.spent == 201
    assert budget.remaining == 49


def test_a_request_that_would_cross_the_budget_raises_before_it_is_counted() -> None:
    budget = CallBudget(allowed=450)
    for _ in range(4):
        budget.spend(100)

    with pytest.raises(BudgetReached):
        budget.spend(100)

    assert budget.spent == 400
    budget.spend(50)
    assert budget.spent == 450


def test_a_zero_budget_refuses_the_first_call() -> None:
    with pytest.raises(BudgetReached):
        CallBudget(allowed=0).spend(1)


@pytest.mark.parametrize("cost", [0, -1])
def test_a_cost_must_be_positive(cost: int) -> None:
    with pytest.raises(ValueError, match="cost"):
        CallBudget(allowed=10).spend(cost)


def test_a_negative_budget_is_refused() -> None:
    with pytest.raises(ValueError, match="allowed"):
        CallBudget(allowed=-1)


def test_the_allowance_is_what_is_left_today_minus_the_reserve() -> None:
    # 450 left today, 300 kept for the weekly universe run -> 150 for this run.
    assert allowed_from(user(used=9_550), reserve=300, configured=9_000) == 150


def test_the_configured_budget_caps_the_allowance() -> None:
    assert allowed_from(user(used=0), reserve=300, configured=9_000) == 9_000


def test_the_allowance_is_never_negative() -> None:
    assert allowed_from(user(used=9_900), reserve=300, configured=9_000) == 0
    assert allowed_from(user(used=12_000), reserve=0, configured=9_000) == 0


def test_a_configured_budget_above_the_plan_limit_is_refused() -> None:
    with pytest.raises(ValueError, match="configured"):
        allowed_from(user(used=0), reserve=0, configured=EODHD_PLAN_DAILY_LIMIT + 1)
