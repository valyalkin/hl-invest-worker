"""universe-rules.yaml is validated at start; a bad file names its path and problem
(rule-files.md)."""

import copy
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from config.edgar import PROJECT_ROOT
from model.rules.loading import RuleFileError
from model.rules.universe_rules import Scorecard, UniverseRules, load_universe_rules

VALID: dict[str, object] = {
    "version": "1.0.0",
    "size_threshold_usd": "2000000000",
    "retain_threshold_usd": "1000000000",
    "retain_consecutive_reports": 2,
    "public_float_lookback_quarters": 8,
    "max_annual_report_age_months": 18,
    "exchanges": {"NYSE": "XNYS", "Nasdaq": "XNAS"},
    "annual_report_forms": ["10-K", "10-K/A", "10-KT", "10-KT/A"],
    "excluded_sic_codes": [6770, 6722, 6726, 6221],
    "exclude_missing_sic": True,
    "allowed_entity_types": ["operating"],
    "excluded_ticker_patterns": ["-WT$", "-P[A-Z]*$"],
    "primary_listing_rule": "SEC_FIRST_LISTED",
    "classification": [
        {"scorecard": "REIT", "sic": [[6798, 6798]]},
        {"scorecard": "BANK", "sic": [[6000, 6199]]},
        {"scorecard": "INSURANCE", "sic": [[6300, 6411]]},
    ],
    "classification_exceptions": [
        {"cik": 886982, "scorecard": "BANK", "name": "Goldman Sachs", "reason": "SIC 6211"},
    ],
    "cyclical_sic_ranges": [[1000, 1499], [4512, 4512]],
}


def write(tmp_path: Path, content: dict[str, object]) -> Path:
    (tmp_path / "universe-rules.yaml").write_text(yaml.safe_dump(content), encoding="utf-8")
    return tmp_path


def rules(tmp_path: Path, **changes: object) -> UniverseRules:
    content = copy.deepcopy(VALID) | changes
    return load_universe_rules(write(tmp_path, content))


def test_a_valid_file_loads(tmp_path: Path) -> None:
    loaded = rules(tmp_path)

    assert loaded.rule_set_version == "universe-rules@1.0.0"
    assert loaded.size_threshold_usd == Decimal(2_000_000_000)
    assert loaded.exchanges == {"NYSE": "XNYS", "Nasdaq": "XNAS"}


@pytest.mark.parametrize(
    ("cik", "sic", "expected"),
    [
        (320193, 3571, Scorecard.GENERAL),
        (19617, 6021, Scorecard.BANK),
        (1067983, 6331, Scorecard.INSURANCE),
        (726728, 6798, Scorecard.REIT),
        (1374310, 6200, Scorecard.GENERAL),  # an exchange: brokers fall to GENERAL
        (886982, 6211, Scorecard.BANK),  # Goldman Sachs by the CIK exception
        (1, None, Scorecard.GENERAL),
    ],
)
def test_scorecard_by_exception_then_sic(
    tmp_path: Path, cik: int, sic: int | None, expected: Scorecard
) -> None:
    assert rules(tmp_path).scorecard_for(cik, sic) is expected


def test_cyclical_ranges_and_ticker_patterns(tmp_path: Path) -> None:
    loaded = rules(tmp_path)

    assert loaded.is_cyclical(1311)
    assert loaded.is_cyclical(4512)
    assert not loaded.is_cyclical(3571)
    assert not loaded.is_cyclical(None)
    assert loaded.ticker_excluded("JPM-PC")
    assert loaded.ticker_excluded("ACME-WT")
    assert not loaded.ticker_excluded("JPM")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"version": "1.0"}, "version"),
        ({"retain_threshold_usd": "3000000000"}, "retain_threshold_usd must not exceed"),
        ({"retain_consecutive_reports": 0}, "retain_consecutive_reports"),
        ({"exchanges": {"LSE": "XLON"}}, "exchanges"),
        ({"primary_listing_rule": "MOST_TRADED"}, "primary_listing_rule"),
        ({"classification": [{"scorecard": "FINANCIAL", "sic": [[6000, 6199]]}]}, "scorecard"),
        ({"classification": [{"scorecard": "BANK", "sic": [[6199, 6000]]}]}, "ordered"),
        ({"cyclical_sic_ranges": [[50, 99]]}, "within 100-9999"),
        ({"excluded_ticker_patterns": ["-P[A-Z"]}, "excluded_ticker_patterns"),
        ({"surprise": 1}, "surprise"),
        (
            {
                "classification_exceptions": [
                    {"cik": 1, "scorecard": "BANK", "name": "A", "reason": "x"},
                    {"cik": 1, "scorecard": "BANK", "name": "B", "reason": "y"},
                ]
            },
            "more than once",
        ),
        (
            {
                "listing_overrides": [
                    {"cik": 1, "ticker": "A", "exchange": "LSE", "name": "A", "reason": "x"}
                ]
            },
            "exchange 'LSE' is not listed",
        ),
        (
            {
                "listing_overrides": [
                    {"cik": 1, "ticker": "A", "exchange": "NYSE", "name": "A", "reason": "x"},
                    {"cik": 1, "ticker": "B", "exchange": "NYSE", "name": "B", "reason": "y"},
                ]
            },
            "listing_overrides lists a CIK more than once",
        ),
    ],
)
def test_invalid_content_names_the_file_and_the_problem(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    with pytest.raises(RuleFileError, match=message) as raised:
        rules(tmp_path, **changes)

    assert "universe-rules.yaml" in str(raised.value)


def test_a_missing_file_is_a_rule_file_error(tmp_path: Path) -> None:
    with pytest.raises(RuleFileError, match="cannot be read"):
        load_universe_rules(tmp_path)


def test_a_file_that_is_not_yaml_is_a_rule_file_error(tmp_path: Path) -> None:
    (tmp_path / "universe-rules.yaml").write_text("version: [1.0", encoding="utf-8")

    with pytest.raises(RuleFileError, match="not valid YAML"):
        load_universe_rules(tmp_path)


def test_the_committed_file_loads() -> None:
    loaded = load_universe_rules(PROJECT_ROOT / "rules")

    assert loaded.version == "1.2.0"
    assert loaded.size_threshold_usd == Decimal(2_000_000_000)
    assert loaded.retain_threshold_usd == Decimal(1_000_000_000)
    assert loaded.scorecard_for(895421, 6211) is Scorecard.BANK
