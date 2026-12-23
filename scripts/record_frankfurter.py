"""Record the Frankfurter time series the FX tests replay (003 task T098).

No key and no personal data: one public GET with a generic User-Agent. Writes
tests/fixtures/frankfurter/timeseries.json with every ECB date from `history_start` in
rules/market-rules.yaml to [--to] (default: yesterday, UTC) for the rules' `fx_currencies`.

    cd hl-invest-worker
    make record-frankfurter          # or: make record-frankfurter ARGS="--to 2026-12-18"
"""

import argparse
import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import httpx

from client.frankfurter.frankfurter_client import BASE, BASE_URL, USER_AGENT
from config.edgar import PROJECT_ROOT
from model.rules.market_rules import load_market_rules

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "frankfurter"


async def record(to: date) -> None:
    rules = load_market_rules(PROJECT_ROOT / "rules")
    path = f"/v1/{rules.history_start.isoformat()}..{to.isoformat()}"
    params = {"base": BASE, "symbols": ",".join(sorted(rules.fx_currencies))}
    async with httpx.AsyncClient(
        base_url=BASE_URL, timeout=60.0, headers={"User-Agent": USER_AGENT}
    ) as http:
        response = await http.get(path, params=params)
    response.raise_for_status()
    body = response.json()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    (FIXTURES / "timeseries.json").write_text(
        json.dumps(body, indent=None, sort_keys=True) + "\n", encoding="utf-8"
    )
    dates = sorted(body["rates"])
    print(f"Recorded {len(dates)} ECB dates, {dates[0]} .. {dates[-1]}, quotes {params['symbols']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to", type=date.fromisoformat)
    args = parser.parse_args()
    asyncio.run(record(args.to or datetime.now(UTC).date() - timedelta(days=1)))


if __name__ == "__main__":
    main()
