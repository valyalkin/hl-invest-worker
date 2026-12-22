"""The daily EODHD call budget (003 research R-204, FR-027, SC-012).

Every request is charged before it is sent. A request that would take the run past its allowance
raises [BudgetReached] instead, so the run can commit what it has and end `SUCCEEDED` with
`BUDGET_REACHED`; the next run continues where it stopped.
"""

from client.eodhd.payloads import UserInfo
from config.eodhd import EODHD_PLAN_DAILY_LIMIT
from error.exceptions import WorkerException


class BudgetReached(WorkerException):
    """The next request would exceed today's allowance. Not a failure: the job stops cleanly."""

    def __init__(self, spent: int, allowed: int, cost: int) -> None:
        super().__init__(
            f"EODHD call budget reached: {spent} of {allowed} spent, next request costs {cost}",
            {"spent": spent, "allowed": allowed, "cost": cost},
            "Daily price call budget reached",
        )


class CallBudget:
    """How many provider calls this run may still spend."""

    def __init__(self, allowed: int) -> None:
        if allowed < 0:
            raise ValueError("allowed must not be negative")
        self._allowed = allowed
        self._spent = 0

    @property
    def allowed(self) -> int:
        return self._allowed

    @property
    def spent(self) -> int:
        return self._spent

    @property
    def remaining(self) -> int:
        return self._allowed - self._spent

    def spend(self, cost: int) -> None:
        """Charge [cost] calls, or raise [BudgetReached] without charging anything."""
        if cost <= 0:
            raise ValueError("cost must be positive")
        if self._spent + cost > self._allowed:
            raise BudgetReached(self._spent, self._allowed, cost)
        self._spent += cost


def allowed_from(user: UserInfo, reserve: int, configured: int) -> int:
    """What a run may spend: today's remaining calls less the [reserve] kept for other jobs,
    capped at the [configured] budget, and never below zero."""
    if not 0 < configured <= EODHD_PLAN_DAILY_LIMIT:
        raise ValueError(f"configured budget must be between 1 and {EODHD_PLAN_DAILY_LIMIT}")
    remaining_today = user.daily_rate_limit - user.api_requests
    return max(0, min(remaining_today - reserve, configured))
