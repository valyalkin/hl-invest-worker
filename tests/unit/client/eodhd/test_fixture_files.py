"""The recorded EODHD fixtures (T023) are what the replay transport serves: each must parse with
the payload models the client uses, and none may carry the API key in its name or content."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

from client.eodhd.payloads import (
    BulkBar,
    BulkDividend,
    BulkSplit,
    Dividend,
    EodBar,
    Split,
    SymbolRow,
    UserInfo,
    loads,
    parse_list,
)
from config.edgar import PROJECT_ROOT

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "eodhd"
FILES = sorted(path for path in FIXTURES.rglob("*.json"))
# research R-223: the replay sample, each with its first trading day in the recorded history:
# 2007-01-03 (the configured start) or its listing day if later.
SAMPLE = {
    "AAPL": date(2007, 1, 3),
    "BRK-A": date(2007, 1, 3),
    "BRK-B": date(2007, 1, 3),
    "CMG": date(2007, 1, 3),
    "FOX": date(2019, 3, 13),
    "FOXA": date(2019, 3, 12),
    "GOOG": date(2007, 1, 3),
    "GOOGL": date(2007, 1, 3),
    "JPM": date(2007, 1, 3),
    "KO": date(2007, 1, 3),
    "NVDA": date(2007, 1, 3),
    "NWS": date(2013, 6, 19),
    "NWSA": date(2013, 6, 19),
    "TSLA": date(2010, 6, 29),
    "V": date(2008, 3, 19),
    "WMT": date(2007, 1, 3),
}


MODELS: dict[str, type[BaseModel]] = {
    "eod": EodBar,
    "splits": Split,
    "div": Dividend,
    "exchange-symbol-list": SymbolRow,
}


def model_for(path: Path) -> type[BaseModel]:
    kind = path.parent.name
    if kind == "eod-bulk-last-day":
        if "type=splits" in path.name:
            return BulkSplit
        if "type=dividends" in path.name:
            return BulkDividend
        return BulkBar
    if kind not in MODELS:
        msg = f"no model for fixture {path.relative_to(FIXTURES)}"
        raise AssertionError(msg)
    return MODELS[kind]


def test_the_fixtures_were_recorded() -> None:
    assert len(FILES) > 50


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_every_fixture_parses_with_its_payload_model(path: Path) -> None:
    body = path.read_bytes()
    if path.name == "user.json":
        UserInfo.model_validate(loads(body))
        return
    rows = parse_list(model_for(path), body)
    # A company with no splits (BRK-A, FOX, NWS) or no dividends (BRK, CMG, TSLA, REAX) gets `[]`;
    # every other file must hold rows.
    assert rows or path.parent.name in {"splits", "div"}, "an empty fixture proves nothing"


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_no_fixture_name_or_content_carries_the_api_key(path: Path) -> None:
    assert "api_token" not in str(path.relative_to(FIXTURES))
    assert b"api_token" not in path.read_bytes()


def test_the_user_fixture_holds_only_the_call_counter() -> None:
    body = (FIXTURES / "user.json").read_bytes()
    user = loads(body)
    assert isinstance(user, dict)
    assert set(user) == {"apiRequests", "dailyRateLimit"}


@pytest.mark.parametrize(("ticker", "first_day"), SAMPLE.items())
def test_each_sample_ticker_has_history_since_2007_or_listing_with_actions(
    ticker: str, first_day: date
) -> None:
    bars = parse_list(EodBar, (FIXTURES / "eod" / f"{ticker}.US.json").read_bytes())
    assert bars[0].date == first_day
    assert (FIXTURES / "splits" / f"{ticker}.US.json").exists()
    assert (FIXTURES / "div" / f"{ticker}.US.json").exists()


def test_berkshire_and_tesla_are_recorded_as_paying_no_dividends() -> None:
    for ticker in ("BRK-A", "BRK-B", "TSLA"):
        assert parse_list(Dividend, (FIXTURES / "div" / f"{ticker}.US.json").read_bytes()) == []


def test_prices_are_as_traded_across_the_aapl_split() -> None:
    bars = {b.date: b for b in parse_list(EodBar, (FIXTURES / "eod" / "AAPL.US.json").read_bytes())}
    assert bars[date(2020, 8, 28)].close == Decimal("499.23")
    assert bars[date(2020, 8, 31)].close == Decimal("129.04")


def test_the_bulk_splits_for_2020_08_31_hold_the_aapl_and_tsla_splits() -> None:
    body = (FIXTURES / "eod-bulk-last-day" / "US__date=2020-08-31&type=splits.json").read_bytes()
    splits = {s.code: (s.numerator, s.denominator) for s in parse_list(BulkSplit, body)}
    assert splits["AAPL"] == (4, 1)
    assert splits["TSLA"] == (5, 1)
    assert splits["NCRRP"] == (811, 800)  # 101.375000/100.000000, kept exact


def test_the_symbol_list_types_classes_preferreds_and_funds() -> None:
    body = (FIXTURES / "exchange-symbol-list" / "US.json").read_bytes()
    types = {row.code: row.type for row in parse_list(SymbolRow, body)}
    assert types["GOOG"] == types["GOOGL"] == types["BRK-B"] == "Common Stock"
    assert types["JPM-PC"] == "Preferred Stock"
    assert types["AMJB"] == "ETF"
