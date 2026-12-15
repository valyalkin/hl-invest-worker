"""Batched inserts must not leave a cached plan per batch size on the server.

asyncpg's default statement cache keeps up to 100 prepared statements per connection. Every fact
insert batch with a different row count is a different statement, and a plan for a 1,000-row
VALUES list with 19,000 parameters is several megabytes. The first live fundamentals-refresh grew
two backends past the homelab Postgres's 512Mi limit and it was OOM-killed (2026-12-15).
"""

import uuid

from sqlalchemy import Column, MetaData, String, Table, text
from sqlalchemy.dialects.postgresql import UUID, insert

from repository.database.engine import Database

PROBE = Table(
    "statement_cache_probe",
    MetaData(),
    Column("id", UUID, primary_key=True),
    *[Column(f"c{i}", String) for i in range(18)],
    prefixes=["TEMPORARY"],
)


async def test_differently_sized_batches_leave_no_cached_plans(database: Database) -> None:
    async with database.engine.connect() as connection:
        await connection.run_sync(PROBE.create)
        for rows in range(400, 1001, 50):
            batch = [{"id": uuid.uuid4(), **{f"c{i}": "x" for i in range(18)}} for _ in range(rows)]
            await connection.execute(insert(PROBE).values(batch).returning(PROBE.c.id))

        cached = (
            await connection.execute(text("select count(*) from pg_prepared_statements"))
        ).scalar_one()
        memory = (
            await connection.execute(
                text("select sum(total_bytes) from pg_backend_memory_contexts")
            )
        ).scalar_one()
        await connection.rollback()

    assert cached <= 2
    assert memory < 32 * 1024 * 1024
