"""asyncpg allows 32,767 bind parameters per statement: multi-row inserts go in batches."""

from collections.abc import Iterator, Sequence

MAX_PARAMETERS = 32_767


def batches[T](rows: Sequence[T], columns: int) -> Iterator[Sequence[T]]:
    size = max(1, MAX_PARAMETERS // max(columns, 1) - 1)
    for start in range(0, len(rows), size):
        yield rows[start : start + size]
