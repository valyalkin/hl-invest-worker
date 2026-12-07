"""Connection failures become DatabaseUnavailableError with a safe reason; other errors pass."""

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from repository.database.errors import DatabaseUnavailableError, translate_connection_errors


class _DriverError(Exception):
    pass


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("SELECT 1", {}, _DriverError("connect to db.internal:5432 refused")),
        ConnectionRefusedError("db.internal:5432"),
        TimeoutError(),
        DBAPIError("SELECT 1", {}, _DriverError("server closed"), connection_invalidated=True),
    ],
)
async def test_connection_failures_are_translated(error: Exception) -> None:
    with pytest.raises(DatabaseUnavailableError) as raised:
        async with translate_connection_errors():
            raise error

    assert raised.value.safe_message == "database unavailable"
    assert "db.internal" not in raised.value.message
    assert raised.value.__cause__ is error


async def test_other_database_errors_pass_through() -> None:
    error = IntegrityError("INSERT", {}, _DriverError("duplicate key"))

    with pytest.raises(IntegrityError):
        async with translate_connection_errors():
            raise error
