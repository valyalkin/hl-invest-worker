"""Record the SEC EDGAR responses the tests replay (002 research R-108, quickstart §4).

Operator-run only, never in CI. Needs `SEC_USER_AGENT` ("<app name> <contact email>") in the
shell; it is sent to the SEC and never written anywhere. Uses the worker's own client, so the
same 8 requests/second limit and retries apply.

    cd hl-invest-worker
    SEC_USER_AGENT="HL Invest you@example.com" uv run python -m scripts.record_edgar
    SEC_USER_AGENT="..." uv run python -m scripts.record_edgar --report-exclusions

Writes tests/fixtures/edgar/{tickers,frames,submissions,companyfacts}/ trimmed to the fixture
companies and to the concepts in rules/fact-rules.yaml. `--report-exclusions` writes nothing:
it prints the evidence for the BDC rule (research R-105) to stdout.
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from client.edgar.edgar_client import (
    TICKERS_URL,
    EdgarClient,
    build_edgar_client,
    companyfacts_url,
    frame_url,
    recent_frame_quarters,
    submissions_url,
)
from client.edgar.payloads import Frame, Submissions, TickerRow, TickersFile, loads
from config.edgar import PROJECT_ROOT, EdgarSettings
from model.rules.fact_rules import CONCEPT, load_fact_rules
from model.rules.universe_rules import load_universe_rules

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "edgar"
RULES = PROJECT_ROOT / "rules"

# research R-108 plus the classification checks of task T026 (ticker -> why it is here).
FIXTURE_TICKERS = {
    "AAPL": "Phase 0; September year end",
    "KO": "Phase 0",
    "JNJ": "Phase 0; operating income by fallback",
    "V": "Phase 0",
    "JPM": "Phase 0; BANK",
    "O": "REIT",
    "BRK-B": "INSURANCE",
    "GOOGL": "several tickers under one CIK",
    "ARCC": "BDC, no SIC",
    "FSK": "BDC",
    "OBDC": "BDC",
    "TSM": "20-F filer",
    "AXP": "card lender, BANK by SIC",
    "CME": "exchange, GENERAL",
    "GS": "BANK by CIK exception",
    "MS": "BANK by CIK exception",
    "SCHW": "BANK by CIK exception",
}
INVESTMENT_COMPANY_CONCEPTS = (
    "us-gaap:InvestmentOwnedAtFairValue",
    "us-gaap:InvestmentOwnedAtCost",
    "dei:EntityInvestmentCompanyType",
    "us-gaap:NetAssetValuePerShare",
)
LISTED_EXCHANGES = {"NYSE", "Nasdaq"}
BELOW_THRESHOLD_RANGE = (Decimal(300_000_000), Decimal(900_000_000))


def write(path: Path, body: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, separators=(",", ":")) + "\n", encoding="utf-8")


def fact_concepts() -> set[str]:
    rules = load_fact_rules(RULES)
    concepts = {c for rule in rules.facts.values() for c in rule.concepts}
    for rule in rules.facts.values():
        if rule.derive is not None:
            concepts.update(name for name in rule.derive.inputs if CONCEPT.match(name))
    return concepts | {"dei:EntityPublicFloat", "dei:EntityCommonStockSharesOutstanding"}


async def raw_json(client: EdgarClient, url: str, endpoint: str, cik: int | None = None) -> object:
    body = await client.fetch_raw(url, endpoint=endpoint, cik=cik)
    return None if body is None else json.loads(body)


RECENT_ROWS_KEPT = 50
ANNUAL_FORMS = {"10-K", "10-K/A", "10-KT", "10-KT/A", "20-F", "20-F/A", "40-F", "40-F/A"}
FILING_COLUMNS = ("accessionNumber", "form", "filingDate", "reportDate")


def trim_submissions(raw: dict[str, object]) -> dict[str, object]:
    """The columns the worker reads; the newest rows plus every annual report (JPMorgan files
    26,000 documents a year)."""
    filings = raw.get("filings")
    recent = filings.get("recent") if isinstance(filings, dict) else None
    if not isinstance(recent, dict):
        return raw
    forms = recent.get("form", [])
    keep = [
        i
        for i, form in enumerate(forms if isinstance(forms, list) else [])
        if i < RECENT_ROWS_KEPT or form in ANNUAL_FORMS
    ]
    trimmed = {
        column: [recent[column][i] for i in keep] for column in FILING_COLUMNS if column in recent
    }
    return raw | {"filings": {"recent": trimmed, "files": []}}


QUARTERLY_DAYS_KEPT = 400


def trim_companyfacts(raw: dict[str, object], concepts: set[str], today: date) -> dict[str, object]:
    """The rule-file concepts; every annual-form row, and 10-Q rows of the last ~13 months only
    (enough to prove the jobs ignore them)."""
    since = (today - timedelta(days=QUARTERLY_DAYS_KEPT)).isoformat()
    facts = raw.get("facts")
    kept: dict[str, dict[str, object]] = {}
    if isinstance(facts, dict):
        for name in sorted(concepts):
            taxonomy, _, concept = name.partition(":")
            found = facts.get(taxonomy, {}).get(concept)
            if not isinstance(found, dict):
                continue
            units = {
                unit: [
                    row
                    for row in rows
                    if row.get("form") in ANNUAL_FORMS or str(row.get("filed", "")) >= since
                ]
                for unit, rows in found.get("units", {}).items()
            }
            kept.setdefault(taxonomy, {})[concept] = {"units": units}
    return {"cik": raw.get("cik"), "entityName": raw.get("entityName"), "facts": kept}


async def record(client: EdgarClient, today: date) -> None:
    universe = load_universe_rules(RULES)
    tickers_raw = await raw_json(client, TICKERS_URL, "tickers")
    tickers = TickersFile.model_validate(tickers_raw)
    rows = tickers.rows()
    listed = {r.cik for r in rows if r.exchange in LISTED_EXCHANGES}
    by_ticker = {r.ticker: r.cik for r in rows}
    fixture_ciks = {by_ticker[t] for t in FIXTURE_TICKERS if t in by_ticker}
    missing = sorted(t for t in FIXTURE_TICKERS if t not in by_ticker)

    quarters = recent_frame_quarters(today, universe.public_float_lookback_quarters)
    latest: dict[int, Decimal] = {}
    frames: dict[tuple[int, int], dict[str, object]] = {}
    print("Public float frames (rows, of which NYSE/Nasdaq):")
    for year, quarter in quarters:
        raw = await raw_json(client, frame_url(year, quarter), "frames")
        if not isinstance(raw, dict):
            print(f"  CY{year}Q{quarter}I: none")
            continue
        frames[(year, quarter)] = raw
        frame = Frame.model_validate(raw)
        rows_listed = [r for r in frame.floats() if r.cik in listed]
        print(f"  CY{year}Q{quarter}I: {len(frame.data)}, {len(rows_listed)}")
        for row in rows_listed:
            latest.setdefault(row.cik, row.val)  # newest quarter first
    big = sum(1 for value in latest.values() if value >= universe.size_threshold_usd)
    print(f"Listed CIKs with a float: {len(latest)}; >= US$2B: {big} (2026-12-11 check: 1,371)")

    low, high = BELOW_THRESHOLD_RANGE
    below = min((cik for cik, value in latest.items() if low <= value <= high), default=None)
    spac = await find_spac(client, rows, listed)
    extra = {cik for cik in (below, spac) if cik is not None}
    keep = fixture_ciks | extra

    write(
        FIXTURES / "tickers" / "company_tickers_exchange.json",
        {"fields": tickers.fields, "data": [row for row in tickers.data if row[0] in keep]},
    )
    for (year, quarter), raw in frames.items():
        data = raw.get("data")
        rows_kept = (
            [row for row in data if row.get("cik") in keep] if isinstance(data, list) else []
        )
        write(FIXTURES / "frames" / f"CY{year}Q{quarter}I.json", raw | {"data": rows_kept})

    concepts = fact_concepts()
    restated: list[str] = []
    for cik in sorted(keep):
        submissions = await raw_json(client, submissions_url(cik), "submissions", cik)
        if isinstance(submissions, dict):
            write(FIXTURES / "submissions" / f"CIK{cik:010d}.json", trim_submissions(submissions))
        facts = await raw_json(client, companyfacts_url(cik), "companyfacts", cik)
        if isinstance(facts, dict):
            trimmed = trim_companyfacts(facts, concepts, today)
            write(FIXTURES / "companyfacts" / f"CIK{cik:010d}.json", trimmed)
            if has_restatement(trimmed):
                restated.append(str(trimmed.get("entityName")))

    print(f"Recorded {len(keep)} companies; below threshold CIK {below}; SPAC CIK {spac}")
    print(f"Companies with a restated value in the recording: {restated or 'none'}")
    if missing:
        print(f"Not in the tickers file: {missing}")


async def find_spac(client: EdgarClient, rows: list[TickerRow], listed: set[int]) -> int | None:
    """The first listed company named like a blank check whose SIC is 6770."""
    seen: set[int] = set()
    for row in rows:
        cik, name = row.cik, row.name
        if cik in seen or cik not in listed or "acquisition" not in name.lower():
            continue
        seen.add(cik)
        raw = await client.fetch_raw(submissions_url(cik), endpoint="submissions", cik=cik)
        if raw is not None and Submissions.model_validate(loads(raw)).sic == 6770:
            return cik
        if len(seen) >= 20:
            return None
    return None


def has_restatement(trimmed: dict[str, object]) -> bool:
    facts = trimmed.get("facts")
    if not isinstance(facts, dict):
        return False
    for concepts in facts.values():
        for concept in concepts.values():
            for rows in concept.get("units", {}).values():
                values: dict[tuple[object, object], set[object]] = {}
                for row in rows:
                    if str(row.get("form", "")).startswith("10-K"):
                        values.setdefault((row.get("start"), row.get("end")), set()).add(row["val"])
                if any(len(v) > 1 for v in values.values()):
                    return True
    return False


async def report_exclusions(client: EdgarClient, today: date) -> None:
    """Evidence for the BDC rule (research R-105): stdout only."""
    universe = load_universe_rules(RULES)
    rows = (await client.tickers()).rows()
    listed = {r.cik: r for r in rows if r.exchange in LISTED_EXCHANGES}
    latest: dict[int, Decimal] = {}
    for year, quarter in recent_frame_quarters(today, universe.public_float_lookback_quarters):
        frame = await client.public_float_frame(year, quarter)
        for row in frame.floats() if frame is not None else []:
            if row.cik in listed:
                latest.setdefault(row.cik, row.val)
    candidates = sorted(
        cik for cik, value in latest.items() if value >= universe.size_threshold_usd
    )
    print(f"Size candidates: {len(candidates)}")
    empty_sic: list[str] = []
    types: Counter[str] = Counter()
    for cik in candidates:
        submissions = await client.submissions(cik)
        if submissions is None:
            continue
        types[str(submissions.entity_type)] += 1
        if submissions.sic is None:
            empty_sic.append(f"{listed[cik].ticker} {submissions.name} ({submissions.entity_type})")
    print(f"entityType counts: {dict(types)}")
    print(f"Candidates with an empty SIC: {len(empty_sic)}")
    for line in empty_sic:
        print(f"  {line}")
    by_ticker = {r.ticker: r.cik for r in rows}
    for ticker in ("ARCC", "FSK", "OBDC"):
        found = by_ticker.get(ticker)
        if found is None:
            print(f"{ticker}: not in the tickers file")
            continue
        submissions = await client.submissions(found)
        facts = await client.companyfacts(found)
        lines = [c for c in INVESTMENT_COMPANY_CONCEPTS if facts and facts.concept(c) is not None]
        entity = submissions.entity_type if submissions else None
        sic = submissions.sic if submissions else None
        print(f"{ticker}: entityType={entity} sic={sic} investment-company lines={lines}")


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-exclusions", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = EdgarSettings(edgar_mode="live")
    except ValidationError as exc:
        # Names the variable and the rule, never the value (the user agent is a secret).
        for error in exc.errors(include_input=False, include_url=False):
            variable = "_".join(str(part) for part in error["loc"]).upper()
            print(f"error: {variable}: {error['msg']}", file=sys.stderr)
        return 2
    client = build_edgar_client(settings)
    try:
        if args.report_exclusions:
            await report_exclusions(client, date.today())  # noqa: DTZ011 - the operator's date
        else:
            await record(client, date.today())  # noqa: DTZ011
    finally:
        await client.aclose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
