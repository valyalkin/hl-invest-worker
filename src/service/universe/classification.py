"""Scorecard type and cyclical flag for a company (research R-107). Pure."""

from dataclasses import dataclass

from model.rules.universe_rules import Scorecard, UniverseRules


@dataclass(frozen=True)
class Classification:
    scorecard: Scorecard
    cyclical: bool
    rules_version: str


def classify(rules: UniverseRules, *, cik: int, sic: int | None) -> Classification:
    return Classification(
        scorecard=rules.scorecard_for(cik, sic),
        cyclical=rules.is_cyclical(sic),
        rules_version=rules.rule_set_version,
    )
