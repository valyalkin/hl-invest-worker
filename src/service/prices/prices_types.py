"""Types the prices-daily modules share."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from repository.database.unit_of_work import UnitOfWork


class UnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[UnitOfWork]: ...
