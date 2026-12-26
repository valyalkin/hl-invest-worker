"""The daily bulk settles a recent volume in place, and checks the day before again once the
next bar arrives (research R-206, R-207)."""

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.integration.test_price_correction import bulk_file
from tests.support.fundamentals import seed_company
from tests.support.prices import (
    EODHD_FIXTURES,
    CountingTransport,
    prices_job,
    run_prices,
    seed_listing,
)
from tests.support.synthetic_prices import content

SETTLED_DAY = date(2026, 12, 16)
SPIKE_DAY = date(2026, 12, 21)
BACK_DAY = date(2026, 12, 22)


def fixtures(tmp_path: Path) -> Path:
    series = content("correction")
    target = tmp_path / "eodhd"
    for folder in ("eod", "splits", "div", "eod-bulk-last-day"):
        (target / folder).mkdir(parents=True)
    shutil.copy(EODHD_FIXTURES / "eod" / "SPY.US.json", target / "eod" / "SPY.US.json")
    (target / "eod" / "CORR.US.json").write_text(json.dumps(series["bars"]))
    (target / "splits" / "CORR.US.json").write_text("[]")
    (target / "div" / "CORR.US.json").write_text("[]")
    original = next(b for b in series["bars"] if b["date"] == SETTLED_DAY.isoformat())
    prices = {key: original[key] for key in ("open", "high", "low", "close")}
    bulk_file(target, SETTLED_DAY, prices | {"volume": original["volume"] + 1234})
    bulk_file(
        target,
        SPIKE_DAY,
        {"open": "150", "high": "150", "low": "150", "close": "150", "volume": 1500000},
    )
    bulk_file(
        target,
        BACK_DAY,
        {"open": "74", "high": "75", "low": "73", "close": "74", "volume": 1500000},
    )
    for day in (SPIKE_DAY, BACK_DAY):
        for name in ("splits", "dividends"):
            (
                target / "eod-bulk-last-day" / f"US__date={day.isoformat()}&type={name}.json"
            ).write_text("[]")
    return target


async def bars(engine: AsyncEngine) -> dict[date, tuple[int, int, str | None]]:
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT trade_date, volume, revision, check_failed FROM price_bars"
                    " WHERE trade_date IN (:a, :b, :c)"
                ),
                {"a": SETTLED_DAY, "b": SPIKE_DAY, "c": BACK_DAY},
            )
        ).all()
    return {row.trade_date: (row.volume, row.revision, row.check_failed) for row in rows}


async def test_a_settled_volume_has_no_revision_and_a_spike_fails_once_it_reverses(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    company = await seed_company(engine, 7_000_002)
    await seed_listing(engine, company, "CORR")
    source = fixtures(tmp_path)
    original_volume = next(
        b["volume"] for b in content("correction")["bars"] if b["date"] == SETTLED_DAY.isoformat()
    )

    for now in (datetime(2026, 12, 19, 6, tzinfo=UTC), datetime(2026, 12, 22, 6, tzinfo=UTC)):
        job = prices_job(dependencies, CountingTransport(source), now=now)
        assert await run_prices(dependencies, job) is RunOutcome.SUCCEEDED

    # Through 2026-12-21: the volume settled in place, and the jump has no next bar yet.
    after_spike = await bars(engine)
    assert after_spike[SETTLED_DAY] == (original_volume + 1234, 0, None)
    assert after_spike[SPIKE_DAY] == (1500000, 0, None)

    job = prices_job(
        dependencies, CountingTransport(source), now=datetime(2026, 12, 23, 6, tzinfo=UTC)
    )
    assert await run_prices(dependencies, job) is RunOutcome.SUCCEEDED

    after_return = await bars(engine)
    assert after_return[SPIKE_DAY] == (1500000, 0, "max_daily_move")
    assert after_return[BACK_DAY] == (1500000, 0, None)
    async with engine.connect() as connection:
        revisions = (
            await connection.execute(text("SELECT count(*) FROM price_bar_revisions"))
        ).scalar_one()
    assert revisions == 0
