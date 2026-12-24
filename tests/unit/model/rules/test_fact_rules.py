"""fact-rules.yaml is validated at start; a bad file names its path and problem (rule-files.md)."""

import copy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
import yaml

from config.edgar import PROJECT_ROOT
from model.rules.fact_rules import FactRules, UnitKind, load_fact_rules
from model.rules.loading import RuleFileError
from model.rules.universe_rules import Scorecard

MONEY_CHECKS = ["UNIT_MATCHES", "SINGLE_CURRENCY", "MAGNITUDE"]

VALID: dict[str, object] = {
    "version": "1.0.0",
    "annual_forms": ["10-K", "10-K/A"],
    "annual_duration_days": [350, 380],
    "instant_fye_tolerance_days": 3,
    "stale_after_months": 15,
    "fetch_failure_share": "0.05",
    "split_ratios": ["2", "3/2", "1/10"],
    "split_ratio_tolerance": "0.005",
    "facts": {
        "revenue": {
            "period": "duration",
            "unit": "MONEY",
            "concepts": ["us-gaap:Revenues"],
            "checks": MONEY_CHECKS,
        },
        "operating_income": {
            "period": "duration",
            "unit": "MONEY",
            "concepts": ["us-gaap:OperatingIncomeLoss"],
            "fallback_fact": "pretax_income",
            "checks": MONEY_CHECKS,
        },
        "pretax_income": {
            "period": "duration",
            "unit": "MONEY",
            "concepts": ["us-gaap:IncomeTaxesBefore"],
            "checks": MONEY_CHECKS,
        },
        "long_term_debt": {
            "period": "instant",
            "unit": "MONEY",
            "concepts": ["us-gaap:LongTermDebtNoncurrent"],
            "derive": {"minus": ["us-gaap:LongTermDebt", "us-gaap:LongTermDebtCurrent"]},
            "checks": MONEY_CHECKS,
        },
        "total_debt": {
            "period": "instant",
            "unit": "MONEY",
            "derive": {
                "sum": {"required": ["long_term_debt"], "optional": []},
                "prefer": {"sum": ["us-gaap:DebtCurrent", "long_term_debt"]},
            },
            "checks": MONEY_CHECKS,
        },
        "diluted_shares": {
            "period": "duration",
            "unit": "SHARES",
            "concepts": ["us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding"],
            "checks": ["UNIT_MATCHES", "POSITIVE"],
        },
    },
    "core_facts": {"GENERAL": ["revenue", "operating_income"], "BANK": ["revenue"]},
    "not_applicable": {"BANK": ["total_debt"]},
    "optional_facts": ["diluted_shares"],
}


def load(tmp_path: Path, content: dict[str, object]) -> FactRules:
    (tmp_path / "fact-rules.yaml").write_text(yaml.safe_dump(content), encoding="utf-8")
    return load_fact_rules(tmp_path)


def changed(path: str, value: object) -> dict[str, object]:
    """VALID with one dotted path replaced (or removed when value is ...)."""
    content = copy.deepcopy(VALID)
    *parents, last = path.split(".")
    node: dict[str, object] = content
    for part in parents:
        child = node[part]
        assert isinstance(child, dict)
        node = child
    if value is ...:
        del node[last]
    else:
        node[last] = value
    return content


def test_a_valid_file_loads(tmp_path: Path) -> None:
    rules = load(tmp_path, VALID)

    assert rules.rule_set_version == "fact-rules@1.0.0"
    assert rules.fetch_failure_share == Decimal("0.05")
    assert rules.ratios == [Fraction(2), Fraction(3, 2), Fraction(1, 10)]
    assert rules.facts["diluted_shares"].unit is UnitKind.SHARES
    assert rules.facts["total_debt"].derive_only
    assert set(rules.applicable(Scorecard.BANK)) == {
        "revenue",
        "operating_income",
        "pretax_income",
        "long_term_debt",
        "diluted_shares",
    }
    assert "total_debt" in rules.applicable(Scorecard.REIT)


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("version", "v1", "semantic version"),
        ("facts.revenue.period", "quarter", "period"),
        ("facts.revenue.unit", "USD", "unit"),
        ("facts.revenue.concepts", ["ifrs-full:Revenue"], "us-gaap:<Name> or dei:<Name>"),
        ("facts.revenue.concepts", ["us-gaap:Revenues", "us-gaap:Revenues"], "must not repeat"),
        ("facts.revenue.checks", ["UNIT_MATCHES", "MAGNITUDE"], "SINGLE_CURRENCY"),
        ("facts.revenue.checks", ["SINGLE_CURRENCY", "MAGNITUDE"], "UNIT_MATCHES"),
        ("facts.revenue.checks", ["UNIT_MATCHES", "SINGLE_CURRENCY", "LOUD"], "checks"),
        ("facts.revenue.concepts", [], "concepts, a derive rule, or both"),
        ("facts.operating_income.fallback_fact", "ebit", "'ebit' is not defined"),
        ("facts.pretax_income.fallback_fact", "revenue", "has a fallback itself"),
        ("facts.long_term_debt.derive", {"minus": ["us-gaap:A"]}, "derive"),
        ("facts.long_term_debt.derive", {}, "exactly one of minus, sum or divide"),
        (
            "facts.total_debt.derive",
            {"sum": {"required": ["long_term_debt"], "not_with_fallback": ["current_debt"]}},
            "not_with_fallback must name optional parts",
        ),
        (
            "facts.diluted_shares.derive",
            {
                "divide": {
                    "numerator": ["us-gaap:NetIncomeLoss"],
                    "denominator": "us-gaap:EarningsPerShareDiluted",
                    "min_abs_denominator": "0",
                }
            },
            "min_abs_denominator",
        ),
        ("facts.total_debt.fallback_concepts", ["us-gaap:Debt"], "need concepts"),
        ("facts.revenue.fallback_concepts", ["us-gaap:Revenues"], "must not repeat a concept"),
        ("facts.revenue.fallback_concepts", ["Revenues"], "us-gaap:<Name> or dei:<Name>"),
        (
            "facts.long_term_debt.derive",
            {"minus": ["us-gaap:A", "us-gaap:B"], "prefer": {"sum": ["us-gaap:A", "us-gaap:B"]}},
            "prefer is only allowed with sum",
        ),
        (
            "facts.total_debt.derive",
            {"sum": {"required": ["net_debt"]}},
            "neither a concept nor a fact",
        ),
        ("core_facts.GENERAL", ["revenue", "ebitda"], "'ebitda' is listed but not defined"),
        ("not_applicable.BANK", ["revenue"], "core fact 'revenue' is not applicable to BANK"),
        ("core_facts.OTHER", ["revenue"], "core_facts"),
        ("split_ratios", ["2", "4/2"], "must not repeat"),
        ("split_ratios", ["0"], "positive integers"),
        ("split_ratio_tolerance", "0.1", r"\(0, 0.05\]"),
        ("annual_duration_days", [380, 350], "ordered pair"),
        ("facts.revenue.surprise", 1, "surprise"),
    ],
)
def test_invalid_content_names_the_file_and_the_problem(
    tmp_path: Path, path: str, value: object, message: str
) -> None:
    with pytest.raises(RuleFileError, match=message) as raised:
        load(tmp_path, changed(path, value))

    assert "fact-rules.yaml" in str(raised.value)


def test_a_fact_key_must_be_snake_case(tmp_path: Path) -> None:
    content = copy.deepcopy(VALID)
    facts = content["facts"]
    assert isinstance(facts, dict)
    facts["Revenue2"] = facts["revenue"]

    with pytest.raises(RuleFileError, match="not snake_case"):
        load(tmp_path, content)


def test_a_derive_input_that_is_derived_itself_is_a_chain(tmp_path: Path) -> None:
    content = changed("facts.long_term_debt.derive", {"minus": ["total_debt", "us-gaap:X"]})

    with pytest.raises(RuleFileError, match="derived itself"):
        load(tmp_path, content)


def test_the_committed_file_loads_with_every_metrics_fact() -> None:
    rules = load_fact_rules(PROJECT_ROOT / "rules")

    assert rules.version == "1.3.0"
    assert rules.class_facts is not None
    assert rules.class_facts.multi_class_since_year == 2009
    assert len(rules.facts) == 42
    assert rules.facts["operating_income"].fallback_fact == "pretax_income"
    assert rules.facts["total_debt"].derive_only
    assert "operating_lease_liabilities" not in rules.applicable(Scorecard.BANK)
    # Banks do not split debt into current and non-current (JPMorgan, fixture recording).
    assert "long_term_debt" not in rules.applicable(Scorecard.BANK)
    assert "current_debt" not in rules.applicable(Scorecard.BANK)
    assert rules.facts["dividends_paid"].concepts[0] == "us-gaap:PaymentsOfDividends"
