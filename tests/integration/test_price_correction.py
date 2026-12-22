"""A provider correction keeps the original and leaves stored measures alone (T033, FR-006,
research R-206)."""

import json
import shutil
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from model.domain.job_run import RunOutcome
from runner.dependencies import Dependencies
from tests.support.fundamentals import seed_company
from tests.support.prices import (
    EODHD_FIXTURES,
    CountingTransport,
    prices_job,
    run_prices,
    seed_listing,
)
from tests.support.synthetic_prices import content

CORRECTED_DAY = date(2026, 12, 16)
NEW_DAY = date(2026, 12, 21)
# The corrected bar is the series' new high, so a measure that reads it shows it.
CORRECTED = {"open": "74.00", "high": "90.00", "low": "73.50", "close": "90.00", "volume": 1650000}


def bulk_file(target: Path, day: date, corr_row: dict[str, Any]) -> None:
    """A full-size bulk day (the recorded 2026-12-21 rows, re-dated) holding the CORR.US row."""
    rows = json.loads(
        (EODHD_FIXTURES / "eod-bulk-last-day" / "US__date=2026-12-21.json").read_text()
    )
    rows = [row | {"date": day.isoformat()} for row in rows]
    rows.append({"code": "CORR", "exchange_short_name": "US", "date": day.isoformat()} | corr_row)
    (target / "eod-bulk-last-day" / f"US__date={day.isoformat()}.json").write_text(json.dumps(rows))


def fixtures(tmp_path: Path) -> Path:
    series = content("correction")
    target = tmp_path / "eodhd"
    for folder in ("eod", "splits", "div", "eod-bulk-last-day"):
        (target / folder).mkdir(parents=True)
    shutil.copy(EODHD_FIXTURES / "eod" / "SPY.US.json", target / "eod" / "SPY.US.json")
    (target / "eod" / "CORR.US.json").write_text(json.dumps(series["bars"]))
    (target / "splits" / "CORR.US.json").write_text("[]")
    (target / "div" / "CORR.US.json").write_text("[]")
    bulk_file(target, CORRECTED_DAY, CORRECTED)
    bulk_file(
        target, NEW_DAY, {"open": "74", "high": "75", "low": "73", "close": "74", "volume": 1500000}
    )
    for name in ("splits", "dividends"):
        (
            target / "eod-bulk-last-day" / f"US__date={NEW_DAY.isoformat()}&type={name}.json"
        ).write_text("[]")
    return target


async def test_a_corrected_bar_keeps_its_original_and_only_later_measures_read_it(
    dependencies: Dependencies, engine: AsyncEngine, tmp_path: Path
) -> None:
    company = await seed_company(engine, 7_000_001)
    await seed_listing(engine, company, "CORR")
    source = fixtures(tmp_path)

    # Friday's load: the series to 2026-12-18 as first sent.
    friday = prices_job(
        dependencies, CountingTransport(source), now=datetime(2026, 12, 19, 6, tzinfo=UTC)
    )
    assert await run_prices(dependencies, friday) is RunOutcome.SUCCEEDED
    async with engine.connect() as connection:
        before = (
            await connection.execute(
                text(
                    "SELECT close, high_52w, drawdown, computed_at FROM listing_market_measures"
                    " WHERE trade_date = :d"
                ),
                {"d": CORRECTED_DAY},
            )
        ).one()

    # Monday's run re-reads the trailing days and gets the corrected 2026-12-16 bar.
    monday = prices_job(dependencies, CountingTransport(source))
    assert await run_prices(dependencies, monday) is RunOutcome.SUCCEEDED

    async with engine.connect() as connection:
        bar = (
            await connection.execute(
                text("SELECT close, high, revision FROM price_bars WHERE trade_date = :d"),
                {"d": CORRECTED_DAY},
            )
        ).one()
        original = (
            await connection.execute(
                text(
                    "SELECT close, revision, received_at < replaced_at FROM price_bar_revisions"
                    " WHERE trade_date = :d"
                ),
                {"d": CORRECTED_DAY},
            )
        ).all()
        stored = (
            await connection.execute(
                text(
                    "SELECT close, high_52w, drawdown, computed_at FROM listing_market_measures"
                    " WHERE trade_date = :d"
                ),
                {"d": CORRECTED_DAY},
            )
        ).one()
        new_day = (
            await connection.execute(
                text(
                    "SELECT high_52w, high_52w_date FROM listing_market_measures"
                    " WHERE trade_date = :d"
                ),
                {"d": NEW_DAY},
            )
        ).one()

    assert (bar.close, bar.high, bar.revision) == (Decimal("90.000000"), Decimal("90.000000"), 1)
    assert original == [(Decimal("73.880000"), 0, True)]
    assert tuple(stored) == tuple(before)  # the 2026-12-16 measure is never recomputed
    assert (new_day.high_52w, new_day.high_52w_date) == (Decimal("90.000000"), CORRECTED_DAY)
