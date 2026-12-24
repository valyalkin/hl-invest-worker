"""The synthetic price series (T024) have the properties their README promises."""

import json
import statistics
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from client.eodhd.payloads import EodBar, Split
from config.edgar import PROJECT_ROOT

PRICES = PROJECT_ROOT / "tests" / "fixtures" / "synthetic" / "prices"
END = date(2026, 12, 18)
ADTV_WINDOW = 63


def load(name: str) -> dict[str, Any]:
    content: dict[str, Any] = json.loads((PRICES / f"{name}.json").read_text(encoding="utf-8"))
    return content


def bars(rows: list[dict[str, Any]]) -> list[EodBar]:
    return [EodBar.model_validate(row) for row in rows]


def median_traded_value(series: list[EodBar]) -> Decimal:
    return statistics.median(bar.close * bar.volume for bar in series[-ADTV_WINDOW:])


@pytest.mark.parametrize("path", sorted(PRICES.glob("*.json")), ids=lambda path: path.stem)
def test_every_file_parses_and_is_documented(path: Path) -> None:
    content = load(path.stem)
    series = content.get("listings", {content.get("symbol"): content.get("bars")})

    for rows in series.values():
        parsed = bars(rows)
        assert parsed, path.name
        assert [bar.date for bar in parsed] == sorted(bar.date for bar in parsed)
        assert all(bar.date.weekday() < 5 and bar.date <= END for bar in parsed)
    for split in content["splits"]:
        Split.model_validate(split)
    assert content["description"]
    assert f"`{path.name}`" in (PRICES / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "numerator", "denominator"), [("split_4_1", 4, 1), ("reverse_1_10", 1, 10)]
)
def test_a_split_series_is_continuous_once_adjusted(
    name: str, numerator: int, denominator: int
) -> None:
    content = load(name)
    series = bars(content["bars"])
    split = Split.model_validate(content["splits"][0])
    before = next(bar for bar in reversed(series) if bar.date < split.date)
    after = next(bar for bar in series if bar.date == split.date)

    assert (split.numerator, split.denominator) == (numerator, denominator)
    ratio = Decimal(numerator) / Decimal(denominator)
    assert abs(after.close * ratio / before.close - 1) < Decimal("0.05")


def test_the_crash_falls_exactly_35_percent_from_a_flat_high() -> None:
    series = bars(load("crash_35")["bars"])
    trough = min(series, key=lambda bar: bar.close)

    assert max(bar.close for bar in series) == Decimal(100)
    assert trough.close == Decimal(65)
    assert series[-1].close == Decimal(90)


def test_the_halt_has_ten_missing_trading_days() -> None:
    content = load("halted")
    dates = {bar.date for bar in bars(content["bars"])}

    assert len(content["missing_dates"]) == 10
    assert not dates & {date.fromisoformat(day) for day in content["missing_dates"]}


def test_the_bad_tick_jumps_80_percent_for_one_day() -> None:
    content = load("bad_tick")
    series = bars(content["bars"])
    index = next(
        i for i, bar in enumerate(series) if bar.date.isoformat() in content["failed_dates"]
    )

    assert series[index].close / series[index - 1].close == Decimal("1.8")
    assert series[index + 1].close == series[index - 1].close


def test_the_correction_changes_one_existing_bar() -> None:
    content = load("correction")
    (correction,) = content["corrections"]
    original = next(row for row in content["bars"] if row["date"] == correction["date"])

    assert correction["before"] == original
    assert EodBar.model_validate(correction["after"]).close != EodBar.model_validate(original).close


def test_the_young_listing_starts_within_120_days() -> None:
    series = bars(load("young_listing")["bars"])

    assert END - series[0].date <= timedelta(days=120)


def test_the_two_classes_are_8_then_12_percent_apart() -> None:
    content = load("multi_class_close")
    a = bars(content["listings"]["CLSA.US"])
    b = bars(content["listings"]["CLSB.US"])
    boundary = date.fromisoformat(content["phase_boundary_date"])
    early_a = [bar for bar in a if bar.date < boundary]
    early_b = [bar for bar in b if bar.date < boundary]

    assert median_traded_value(early_a) / median_traded_value(early_b) == Decimal("1.08")
    assert median_traded_value(a) / median_traded_value(b) == Decimal("1.12")


def test_the_thin_stock_trades_six_million_a_day() -> None:
    assert median_traded_value(bars(load("thin")["bars"])) == Decimal(6_000_000)
