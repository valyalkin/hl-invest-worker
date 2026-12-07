"""The exception tree and the fixed failure reasons."""

from error import codes
from error.exceptions import BusinessException, NotFoundException, SystemException


def test_the_safe_message_defaults_to_the_message() -> None:
    exc = NotFoundException("Job prices was not found", {"job": "prices"})

    assert isinstance(exc, BusinessException)
    assert exc.message == "Job prices was not found"
    assert exc.safe_message == "Job prices was not found"
    assert exc.details == {"job": "prices"}


def test_a_system_exception_can_hide_its_message() -> None:
    exc = SystemException(
        "connect to db.internal:5432 refused",
        safe_message="Heartbeat failed: database query failed",
    )

    assert exc.safe_message == "Heartbeat failed: database query failed"
    assert exc.details == {}
    assert str(exc) == "connect to db.internal:5432 refused"


def test_reasons_are_truncated_to_the_column_size() -> None:
    assert codes.truncate("short") == "short"
    long = codes.truncate("x" * 600)
    assert len(long) == codes.MAX_REASON_LENGTH
    assert long.endswith("…")


def test_the_unexpected_reason_names_only_the_job() -> None:
    assert codes.unexpected("Heartbeat") == "Heartbeat failed: unexpected error"
