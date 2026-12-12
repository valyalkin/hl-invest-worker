"""Builders for fundamentals tests: the real fact rules, fixture files and small payloads."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from client.edgar.payloads import CompanyFacts, loads
from config.edgar import PROJECT_ROOT
from model.domain.fact import Observation
from model.domain.period import PeriodKind
from model.rules.fact_rules import FactRules, load_fact_rules
from service.fundamentals.fact_mapper import Mapping, map_company

RULES: FactRules = load_fact_rules(PROJECT_ROOT / "rules")
FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "edgar"


def _read(path: Path) -> CompanyFacts:
    return CompanyFacts.model_validate(loads(path.read_bytes()))


def recorded(cik: int) -> CompanyFacts:
    return _read(FIXTURES / "companyfacts" / f"CIK{cik:010d}.json")


def synthetic(cik: int) -> CompanyFacts:
    return _read(FIXTURES / "synthetic" / "companyfacts" / f"CIK{cik:010d}.json")


def row(
    end: str,
    val: str | int,
    *,
    start: str | None = None,
    accn: str = "0000000001-25-000001",
    filed: str = "2025-02-15",
    form: str = "10-K",
) -> dict[str, Any]:
    found: dict[str, Any] = {"end": end, "val": val, "accn": accn, "form": form, "filed": filed}
    if start is not None:
        found["start"] = start
    return found


def facts(concepts: dict[str, dict[str, list[dict[str, Any]]]], cik: int = 1) -> CompanyFacts:
    """`{"us-gaap:Revenues": {"USD": [row(...)]}}` to a CompanyFacts payload."""
    tree: dict[str, dict[str, Any]] = {}
    for name, units in concepts.items():
        taxonomy, _, concept = name.partition(":")
        tree.setdefault(taxonomy, {})[concept] = {"units": units}
    return CompanyFacts.model_validate({"cik": cik, "facts": tree})


def year_2024(accn: str = "0000000001-25-000001", filed: str = "2025-02-15") -> dict[str, Any]:
    """A December 2024 revenue line: gives a test company its fiscal year."""
    return row("2024-12-31", 1000, start="2024-01-01", accn=accn, filed=filed)


def annual(mapping: Mapping, key: str) -> dict[int, list[Observation]]:
    """A fact's annual observations by fiscal year."""
    years: dict[int, list[Observation]] = {}
    for o in mapping.series.get(key, []):
        if o.period.kind is PeriodKind.ANNUAL:
            years.setdefault(o.period.fiscal_year, []).append(o)
    return years


def current(mapping: Mapping, key: str, year: int) -> Observation:
    """The latest-filed annual value of a fact for a fiscal year."""
    found = annual(mapping, key)[year]
    return max(found, key=lambda o: (o.filed_on, o.accession_number))


def map_recorded(cik: int) -> Mapping:
    return map_company(recorded(cik), RULES)


def d(text: str) -> date:
    return date.fromisoformat(text)


def dec(text: str | int) -> Decimal:
    return Decimal(text)
