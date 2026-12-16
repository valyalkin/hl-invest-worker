"""Scorecard type and cyclical flag from the SIC code and the exceptions list (research R-107)."""

import pytest

from model.rules.universe_rules import Scorecard
from service.universe.classification import classify
from tests.unit.service.universe.support import RULES

GOLDMAN_SACHS = 886982


@pytest.mark.parametrize(
    ("sic", "scorecard"),
    [
        (6798, Scorecard.REIT),
        (6021, Scorecard.BANK),  # JPMorgan
        (6022, Scorecard.BANK),  # a state commercial bank
        (6035, Scorecard.BANK),  # a savings institution
        (6141, Scorecard.BANK),  # a consumer lender
        (6199, Scorecard.GENERAL),  # finance services: crypto miners, Coinbase (1.1.0)
        (6099, Scorecard.GENERAL),  # payments, e.g. Euronet
        (6162, Scorecard.GENERAL),  # mortgage, e.g. Rocket
        (6311, Scorecard.INSURANCE),
        (6331, Scorecard.INSURANCE),  # Berkshire Hathaway
        (6200, Scorecard.GENERAL),  # CME
        (6211, Scorecard.GENERAL),  # a broker without an exception
        (3571, Scorecard.GENERAL),
        (None, Scorecard.GENERAL),
    ],
)
def test_the_sic_table_decides_the_scorecard(sic: int | None, scorecard: Scorecard) -> None:
    assert classify(RULES, cik=1, sic=sic).scorecard is scorecard


def test_an_exception_overrides_the_sic_table() -> None:
    assert classify(RULES, cik=GOLDMAN_SACHS, sic=6211).scorecard is Scorecard.BANK


@pytest.mark.parametrize("cik", [4962, 1601712, 1818874])  # AmEx, Synchrony, SoFi
def test_bank_holding_companies_filed_as_6199_stay_banks(cik: int) -> None:
    assert classify(RULES, cik=cik, sic=6199).scorecard is Scorecard.BANK


@pytest.mark.parametrize("sic", [1311, 2911, 3312, 3711, 4512, 1531])
def test_cyclical_industries(sic: int) -> None:
    assert classify(RULES, cik=1, sic=sic).cyclical


@pytest.mark.parametrize("sic", [3571, 6798, None])
def test_non_cyclical_industries(sic: int | None) -> None:
    assert not classify(RULES, cik=1, sic=sic).cyclical


def test_the_result_carries_the_rules_version() -> None:
    assert classify(RULES, cik=1, sic=3571).rules_version == RULES.rule_set_version
