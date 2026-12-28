"""market-rules.yaml is validated at start; a bad file names its path and problem (003
rule-files.md, research R-221)."""

import copy
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from config.edgar import PROJECT_ROOT
from model.rules.loading import RuleFileError
from model.rules.market_rules import CheckName, MarketRules, load_market_rules

VALID: dict[str, object] = {
    "version": "1.0.0",
    "history_start": "2007-01-01",
    "reference_symbol": "SPY.US",
    "min_bulk_rows": 1000,
    "price_basis": "CLOSE",
    "drawdown_window_days": 364,
    "adtv_window_trading_days": 63,
    "adtv_min_bars": 21,
    "correction_window_days": 5,
    "bulk_catch_up_max_days": 20,
    "stale_trading_days": 3,
    "fx_stale_days": 5,
    "fx_currencies": ["USD", "CAD"],
    "checks": [
        {"name": "positive_prices"},
        {"name": "high_low_order"},
        {"name": "close_in_range", "tolerance": "0.005"},
        {"name": "volume_non_negative"},
        {"name": "max_daily_move", "limit": "0.5"},
    ],
    "class_conversions": [
        {
            "cik": 1652044,
            "member": "us-gaap:CommonClassBMember",
            "converts_to": "GOOGL",
            "ratio": "1",
            "source": "Alphabet 10-K",
        }
    ],
}


def write(tmp_path: Path, content: dict[str, object]) -> Path:
    (tmp_path / "market-rules.yaml").write_text(yaml.safe_dump(content), encoding="utf-8")
    return tmp_path


def with_change(path: str, value: object) -> dict[str, object]:
    content = copy.deepcopy(VALID)
    target: Any = content
    *parents, last = path.split(".")
    for key in parents:
        target = target[int(key)] if isinstance(target, list) else target[key]
    if isinstance(target, list):
        target[int(last)] = value
    else:
        target[last] = value
    return content


def test_the_repository_file_is_valid() -> None:
    rules = load_market_rules(PROJECT_ROOT / "rules")

    assert rules.version == "1.6.0"
    assert rules.versioned_name == "market-rules@1.6.0"
    assert rules.history_start == date(2007, 1, 1)
    assert rules.drawdown_window_days == 364
    assert rules.adtv_window_trading_days == 63
    assert {"USD", "CAD"} <= set(rules.fx_currencies)
    assert [check.name for check in rules.checks] == list(CheckName)


def test_a_valid_file_loads_with_exact_decimals(tmp_path: Path) -> None:
    rules = load_market_rules(write(tmp_path, VALID))

    assert isinstance(rules, MarketRules)
    assert rules.check(CheckName.CLOSE_IN_RANGE).tolerance == Decimal("0.005")
    assert rules.check(CheckName.MAX_DAILY_MOVE).limit == Decimal("0.5")
    assert rules.class_conversions[0].ratio == Decimal(1)
    assert rules.class_conversions[0].converts_to == "GOOGL"


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("version", "1.0", "version"),
        ("history_start", "2020-01-01", "history_start"),
        ("drawdown_window_days", 0, "drawdown_window_days"),
        ("adtv_window_trading_days", -1, "adtv_window_trading_days"),
        ("adtv_min_bars", 64, "adtv_min_bars"),
        ("correction_window_days", 0, "correction_window_days"),
        ("bulk_catch_up_max_days", 0, "bulk_catch_up_max_days"),
        ("stale_trading_days", 0, "stale_trading_days"),
        ("fx_stale_days", 0, "fx_stale_days"),
        ("min_bulk_rows", 0, "min_bulk_rows"),
        ("price_basis", "ADJUSTED_CLOSE", "price_basis"),
        ("fx_currencies", ["USD"], "fx_currencies"),
        ("fx_currencies", ["USD", "CAD", "XYZ"], "fx_currencies"),
        ("checks.0", {"name": "volume_positive"}, "checks"),
        ("checks.2", {"name": "close_in_range"}, "tolerance"),
        ("checks.4", {"name": "max_daily_move", "limit": "-0.5"}, "limit"),
        ("checks", [{"name": "positive_prices"}, {"name": "positive_prices"}], "checks"),
        ("class_conversions.0.ratio", "0", "ratio"),
        ("class_conversions.0.ratio", "4.0x", "ratio"),
        ("class_conversions.0.converts_to", "googl", "converts_to"),
        ("reference_symbol", "SPY", "reference_symbol"),
        ("unexpected", 1, "unexpected"),
    ],
)
def test_a_bad_file_names_the_problem(
    tmp_path: Path, path: str, value: object, message: str
) -> None:
    with pytest.raises(RuleFileError, match=message):
        load_market_rules(write(tmp_path, with_change(path, value)))


def test_a_missing_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(RuleFileError, match=r"market-rules\.yaml"):
        load_market_rules(tmp_path)


def test_visa_conversion_rates_follow_its_10ks() -> None:
    """T081: each rate from the 10-K that reported it, valid from its filing date."""
    rules = load_market_rules(PROJECT_ROOT / "rules")
    visa = {(c.member, c.valid_from): c.ratio for c in rules.class_conversions if c.cik == 1403161}

    assert visa[("v:CommonClassB1Member", date(2026, 11, 5))] == Decimal("1.5400")
    assert visa[("v:CommonClassB1Member", date(2025, 11, 6))] == Decimal("1.5549")
    assert visa[("v:CommonClassB2Member", date(2026, 11, 5))] == Decimal("1.4924")
    assert visa[("v:CommonClassB3Member", date(2026, 11, 5))] == Decimal("1.4773")
    assert visa[("us-gaap:CommonClassCMember", date(2019, 11, 14))] == Decimal(4)
    assert {c.converts_to for c in rules.class_conversions if c.cik == 1403161} == {"V"}


def test_the_reviewed_debt_free_companies_are_listed_once_each() -> None:
    rules = load_market_rules(PROJECT_ROOT / "rules")

    ciks = {entry.cik: entry.since_fiscal_year for entry in rules.debt_free}
    assert ciks[900075] == 2024  # Copart
    assert len(ciks) == len(rules.debt_free) == 16
