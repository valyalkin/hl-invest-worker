"""Record the EODHD responses the tests replay (003 task T022, quickstart §4).

Operator-run only, never in CI. Needs `EODHD_API_TOKEN` exported in the shell (never in a file);
it is sent to EODHD and never written anywhere: fixture names come from
[client.eodhd.replay_transport.fixture_name], which drops `api_token`, and `/api/user` is reduced
to its call counter (the account's name and email are not stored). Uses the worker's own client,
so the same budget, throttle and retries apply.

    cd hl-invest-worker
    read -rs EODHD_API_TOKEN && export EODHD_API_TOKEN
    make record-eodhd        # or: make record-eodhd ARGS="--latest 2026-12-18"
    unset EODHD_API_TOKEN

Writes tests/fixtures/eodhd/. Costs about 960 calls: 9 bulk calls at 100 each (3 dates x day,
splits, dividends) and about 60 single calls.
"""

import argparse
import asyncio
import json
import statistics
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from client.eodhd.call_budget import CallBudget, allowed_from
from client.eodhd.eodhd_client import BASE_URL, EXCHANGE, EodhdClient, build_eodhd_client
from client.eodhd.payloads import EodBar, parse_list
from client.eodhd.replay_transport import fixture_name
from config.edgar import PROJECT_ROOT
from config.eodhd import EodhdSettings

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "eodhd"
HISTORY_START = date(2007, 1, 1)
# research R-223 (ticker -> why it is here).
SAMPLE = {
    "AAPL": "4:1 split 2020-08-31",
    "GOOGL": "multi-class, primary",
    "GOOG": "multi-class, second listed class",
    "BRK-A": "multi-class, A",
    "BRK-B": "multi-class, B",
    "V": "unlisted B and C classes",
    "NVDA": "10:1 split 2024-06-10",
    "TSLA": "5:1 split 2020-08-31",
    "WMT": "3:1 split 2024-02-26",
    "CMG": "50:1 split 2024-06-26",
    "FOX": "multi-class",
    "FOXA": "multi-class",
    "NWS": "multi-class",
    "NWSA": "multi-class",
    "JPM": "bank: EV not meaningful",
    "KO": "plain, long history",
}
EXTRA_SYMBOLS = ("JPM-PC", "AMJB")  # preferred stock and an ETF, both filtered out (R-205)
REFERENCE_SYMBOL = "SPY"
# Three bulk dates: two known split days and the latest trading day.
FIXED_BULK_DATES = (date(2020, 8, 31), date(2024, 6, 10))
# Bulk files are trimmed to the sample plus this many other rows: enough to pass
# `min_bulk_rows` (1,000), small enough to keep in git.
BULK_EXTRA_ROWS = 1_200
THIN_LIMIT = Decimal(10_000_000)
THIN_CANDIDATES = 8
ADTV_WINDOW = 63
COMMON = "Common Stock"
LISTED_EXCHANGES = {"NYSE", "NASDAQ"}


def us(ticker: str) -> str:
    return f"{ticker}.{EXCHANGE}"


def write(path: Path, body: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, separators=(",", ":")) + "\n", encoding="utf-8")


def name_for(path: str, params: dict[str, str]) -> str:
    name = fixture_name(httpx.URL(BASE_URL + path, params=params))
    if name is None or "api_token" in name:
        raise RuntimeError(f"no safe fixture name for {path}")
    return name


async def record(client: EodhdClient, path: str, params: dict[str, str], cost: int) -> object:
    body = await client.fetch_raw(path, params, cost=cost, endpoint="record")
    if body is None:
        print(f"  missing: {path} {params}")
        return []
    raw: object = json.loads(body)
    write(FIXTURES / name_for(path, params), raw)
    return raw


def last_trading_day(today: date) -> date:
    day = today - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def keep_rows(rows: object, codes: set[str]) -> Sequence[object]:
    if not isinstance(rows, list):
        return []
    sample = [row for row in rows if isinstance(row, dict) and row.get("code") in codes]
    others = sorted(
        (row for row in rows if isinstance(row, dict) and row.get("code") not in codes),
        key=lambda row: str(row.get("code")),
    )
    return sample + others[:BULK_EXTRA_ROWS]


async def find_thin(client: EodhdClient, bulk: object, symbols: object, latest: date) -> str | None:
    """A listed common stock whose 63-day median traded value is below US$10M."""
    common = {
        str(row["Code"])
        for row in (symbols if isinstance(symbols, list) else [])
        if isinstance(row, dict)
        and row.get("Type") == COMMON
        and str(row.get("Exchange", "")).upper() in LISTED_EXCHANGES
    }
    candidates = sorted(
        (
            row
            for row in (bulk if isinstance(bulk, list) else [])
            if isinstance(row, dict) and row.get("code") in common
        ),
        key=lambda row: -Decimal(str(row["close"])) * Decimal(str(row["volume"])),
    )
    candidates = [
        row
        for row in candidates
        if Decimal(2_000_000)
        < Decimal(str(row["close"])) * Decimal(str(row["volume"]))
        < THIN_LIMIT
    ][:THIN_CANDIDATES]
    for row in candidates:
        symbol = us(str(row["code"]))
        body = await client.fetch_raw(
            f"/api/eod/{symbol}",
            {"from": (latest - timedelta(days=100)).isoformat(), "to": latest.isoformat()},
            cost=1,
            endpoint="record",
        )
        bars = [] if body is None else parse_list(EodBar, body)[-ADTV_WINDOW:]
        if len(bars) == ADTV_WINDOW:
            median = statistics.median(bar.close * bar.volume for bar in bars)
            if median < THIN_LIMIT:
                print(f"  thin stock: {symbol} (63-day median {median:,.0f} USD)")
                return str(row["code"])
    return None


async def main(latest: date) -> int:
    settings = EodhdSettings()
    if settings.eodhd_mode != "live" or settings.eodhd_api_token is None:
        print("Set EODHD_MODE=live and export EODHD_API_TOKEN first.", file=sys.stderr)
        return 2
    client = build_eodhd_client(settings, CallBudget(0))
    try:
        user = await client.user()
        allowed = allowed_from(user, settings.eodhd_call_reserve, settings.eodhd_daily_call_budget)
        client.use_budget(CallBudget(allowed))
        print(f"calls used today: {user.api_requests}; this run may spend {allowed}")
        write(
            FIXTURES / name_for("/api/user", {}),
            {"apiRequests": user.api_requests, "dailyRateLimit": user.daily_rate_limit},
        )

        symbols = await client.fetch_raw(
            f"/api/exchange-symbol-list/{EXCHANGE}", {}, cost=1, endpoint="record"
        )
        symbol_rows: object = [] if symbols is None else json.loads(symbols)
        bulk_latest = await client.fetch_raw(
            f"/api/eod-bulk-last-day/{EXCHANGE}",
            {"date": latest.isoformat()},
            cost=100,
            endpoint="record",
        )
        bulk_latest_rows: object = [] if bulk_latest is None else json.loads(bulk_latest)
        thin = await find_thin(client, bulk_latest_rows, symbol_rows, latest)
        tickers = [*SAMPLE, *([thin] if thin else [])]
        codes = set(tickers) | set(EXTRA_SYMBOLS)

        keep = [
            row
            for row in (symbol_rows if isinstance(symbol_rows, list) else [])
            if isinstance(row, dict) and row.get("Code") in codes
        ]
        write(FIXTURES / name_for(f"/api/exchange-symbol-list/{EXCHANGE}", {}), keep)
        write(
            FIXTURES / name_for(f"/api/eod-bulk-last-day/{EXCHANGE}", {"date": latest.isoformat()}),
            keep_rows(bulk_latest_rows, codes),
        )

        span = {"from": HISTORY_START.isoformat(), "to": latest.isoformat()}
        for ticker in [*tickers, REFERENCE_SYMBOL]:
            await record(client, f"/api/eod/{us(ticker)}", span, 1)
        for ticker in tickers:
            await record(client, f"/api/splits/{us(ticker)}", {}, 1)
            await record(client, f"/api/div/{us(ticker)}", {}, 1)

        for day in (*FIXED_BULK_DATES, latest):
            for kind in (None, "splits", "dividends"):
                if day == latest and kind is None:
                    continue  # recorded above
                params = {"date": day.isoformat()} | ({"type": kind} if kind else {})
                path = f"/api/eod-bulk-last-day/{EXCHANGE}"
                body = await client.fetch_raw(path, params, cost=100, endpoint="record")
                rows: object = [] if body is None else json.loads(body)
                # A day's splits and dividends are small: kept whole. Prices are trimmed.
                write(
                    FIXTURES / name_for(path, params),
                    keep_rows(rows, codes) if kind is None else rows,
                )
        print(f"calls spent: {client.budget.spent}")
    finally:
        await client.aclose()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--latest", type=date.fromisoformat, default=last_trading_day(datetime.now(UTC).date())
    )
    sys.exit(asyncio.run(main(parser.parse_args().latest)))
