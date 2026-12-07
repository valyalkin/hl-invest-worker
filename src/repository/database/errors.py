"""Persistence failures in this package's own words, so no caller imports SQLAlchemy."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from error import codes
from error.exceptions import SystemException


class DatabaseUnavailableError(SystemException):
    """Postgres could not be reached, or dropped the connection. The run cannot be recorded."""

    def __init__(self, message: str) -> None:
        super().__init__(message, safe_message=codes.DATABASE_UNAVAILABLE)


@asynccontextmanager
async def translate_connection_errors() -> AsyncIterator[None]:
    """Turn a connection failure into [DatabaseUnavailableError]; let other errors through.

    The message names the exception type only: a driver message can carry a host or a user name.
    """
    try:
        yield
    except (OperationalError, InterfaceError) as exc:
        raise DatabaseUnavailableError(f"database unavailable ({type(exc.orig).__name__})") from exc
    except DBAPIError as exc:
        if exc.connection_invalidated:
            raise DatabaseUnavailableError("database connection lost") from exc
        raise
    except (OSError, TimeoutError) as exc:
        raise DatabaseUnavailableError(f"database unavailable ({type(exc).__name__})") from exc
