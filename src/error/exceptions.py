"""The two exception families every failure in this worker is expressed with.

A `BusinessException` is a problem with what was asked (an unknown job, say); a `SystemException`
is this worker's or a dependency's failure (the database is down). Each takes **a message and an
optional details mapping**, nothing else. The message is for the log.

What a run records as its `failure_reason` is [safe_message]: short, non-technical, and never a
stack trace, host name, SQL or secret (contracts/worker-cli.md "Run lifecycle"). It defaults to
the message, so write messages that are safe to show; pass `safe_message` when they are not.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

type Scalar = str | int | float | bool | Decimal | UUID | datetime | date | Enum
type DetailValue = Scalar | Sequence[Scalar]
type Details = Mapping[str, DetailValue]


class WorkerException(Exception):  # noqa: N818 - the names are the contract shared with the skill
    def __init__(
        self,
        message: str,
        details: Details | None = None,
        safe_message: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details: Details = details or {}
        self.safe_message = safe_message or message


class BusinessException(WorkerException):
    """What was asked cannot be done as asked: the operator or the configuration can fix it."""


class NotFoundException(BusinessException):
    """The addressed thing does not exist (a job name with no `jobs` row)."""


class SystemException(WorkerException):
    """This worker or a dependency failed. Chain the cause with `raise ... from exc`."""
