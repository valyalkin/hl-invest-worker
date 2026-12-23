"""Which 10-Ks are read for per-class share counts, and how a missing or bad instance is counted
(research R-211, analysis I1)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from client.edgar.payloads import FilingIndex, loads
from config.edgar import PROJECT_ROOT
from model.domain.fact import Filing, Observation
from model.domain.period import Period, PeriodKind
from model.rules.fact_rules import ClassFactRules, load_fact_rules
from service.fundamentals.class_facts import (
    filings_to_read,
    listing_ticker,
    merge_per_class,
    needs_class_facts,
    read_class_facts,
    read_per_class_diluted,
)
from service.fundamentals.periods import fiscal_year
from tests.unit.service.fundamentals.test_xbrl_instance import ALPHABET_LIKE

CIK = 1652044
RULES = ClassFactRules(multi_class_since_year=2019)


def filing(accession: str, form: str = "10-K", filed: date = date(2025, 2, 4)) -> Filing:
    return Filing(
        accession_number=accession,
        form=form,
        filed_on=filed,
        period_end=date(filed.year - 1, 12, 31),
    )


class FakeArchive:
    """Serves one instance per accession; `None` for a filing with no index or no instance."""

    def __init__(self, documents: dict[str, tuple[str, bytes] | None]) -> None:
        self._documents = documents
        self.fetched: list[str] = []

    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None:
        assert cik == CIK
        entry = self._documents.get(accession)
        if entry is None:
            return None
        return FilingIndex.model_validate(
            {"directory": {"item": [{"name": "FilingSummary.xml"}, {"name": entry[0]}]}}
        )

    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None:
        assert cik == CIK
        self.fetched.append(f"{accession}/{name}")
        entry = self._documents.get(accession)
        return entry[1] if entry is not None else None


@pytest.mark.parametrize(
    ("live", "has_total", "expected"),
    [(2, True, True), (1, False, True), (1, True, False), (3, False, True)],
)
def test_who_needs_class_facts(*, live: int, has_total: bool, expected: bool) -> None:
    assert needs_class_facts(live_listings=live, has_total_shares=has_total) is expected


def test_only_unread_10ks_since_the_start_year_are_read_oldest_first() -> None:
    filings = [
        filing("b", filed=date(2024, 2, 1)),
        filing("a", filed=date(2023, 2, 1)),
        filing("old", filed=date(2018, 2, 1)),
        filing("q", form="10-Q", filed=date(2024, 5, 1)),
        filing("amended", form="10-K/A", filed=date(2024, 6, 1)),
        filing("read", filed=date(2025, 2, 1)),
    ]
    chosen = filings_to_read(RULES, filings, already_read={"read"})
    assert [f.accession_number for f in chosen] == ["a", "b", "amended"]


async def test_each_readable_instance_yields_its_class_counts() -> None:
    archive = FakeArchive({"x": ("goog-20241231_htm.xml", ALPHABET_LIKE)})
    result = await read_class_facts(archive, CIK, [filing("x")])
    assert (result.filings_read, result.filings_without_instance) == (1, 0)
    assert archive.fetched == ["x/goog-20241231_htm.xml"]
    assert {c.accession for c in result.counts} == {"x"}
    assert all(c.filed_on == date(2025, 2, 4) for c in result.counts)
    assert len(result.counts) >= 2


async def test_a_missing_or_unreadable_instance_is_counted_and_skipped() -> None:
    archive = FakeArchive(
        {
            "bad": ("bad_htm.xml", b"<not xml"),
            "good": ("goog-20241231_htm.xml", ALPHABET_LIKE),
        }
    )
    result = await read_class_facts(archive, CIK, [filing("none"), filing("bad"), filing("good")])
    assert (result.filings_read, result.filings_without_instance) == (1, 2)
    assert {c.accession for c in result.counts} == {"good"}


@pytest.mark.parametrize(
    ("symbol", "ticker"),
    [("BRK.A", "BRK-A"), ("brk.b", "BRK-B"), ("GOOGL", "GOOGL"), ("BF/B", "BF-B"), (None, None)],
)
def test_a_cover_page_symbol_takes_the_listing_form(symbol: str | None, ticker: str | None) -> None:
    assert listing_ticker(symbol) == ticker


# ------------------------------------------------------------------ per-class diluted (T089)

RECORDED = Path(__file__).resolve().parents[3] / "fixtures" / "edgar" / "instances"
VISA, BERKSHIRE = 1403161, 1067983
FACT_RULES = load_fact_rules(PROJECT_ROOT / "rules")


class RecordedArchive:
    """Serves the recorded instances of one company; None for a filing not recorded."""

    def __init__(self, cik: int) -> None:
        self._folder = RECORDED / str(cik)

    def _dir(self, accession: str) -> Path:
        return self._folder / accession.replace("-", "")

    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None:
        index = self._dir(accession) / "index.json"
        return FilingIndex.model_validate(loads(index.read_bytes())) if index.is_file() else None

    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None:
        path = self._dir(accession) / name
        return path.read_bytes() if path.is_file() else None


def recorded_filings(cik: int) -> list[Filing]:
    found = []
    for folder in sorted((RECORDED / str(cik)).iterdir()):
        digits = folder.name
        accession = f"{digits[:10]}-{digits[10:12]}-{digits[12:]}"
        found.append(
            Filing(
                accession_number=accession,
                form="10-K",
                filed_on=date(2000 + int(digits[10:12]), 12, 31),
                period_end=None,
            )
        )
    return found


def annual(start: date, end: date) -> Period:
    return Period(kind=PeriodKind.ANNUAL, start=start, end=end, fiscal_year=fiscal_year(end))


def latest_by_year(observations: list[Observation]) -> dict[int, Decimal]:
    by_year: dict[int, Observation] = {}
    for o in sorted(observations, key=lambda o: (o.filed_on, o.accession_number)):
        by_year[o.period.fiscal_year] = o
    return {year: o.value for year, o in by_year.items()}


async def test_visa_class_a_diluted_shares_every_year_since_2009() -> None:
    rule = FACT_RULES.per_class_rule(VISA)
    assert rule is not None

    read = await read_per_class_diluted(
        RecordedArchive(VISA), VISA, recorded_filings(VISA), rule, annual
    )

    years = latest_by_year(read.observations)
    assert min(years) == 2009
    assert max(years) == 2026
    assert len(years) >= 10  # SC-004
    assert years[2026] == Decimal(1_907_000_000)
    # Before Visa's 4:1 split of 2015, the basis is the old class A share (the backend adjusts).
    assert years[2011] == Decimal(707_000_000)
    assert read.rejected == 0
    first = read.observations[0]
    assert first.fact_key == "diluted_shares"
    assert first.share_class_basis == "Class A equivalents"
    assert first.derived_from == (
        "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding[us-gaap:CommonClassAMember]",
    )
    assert first.is_fallback is False


async def test_berkshire_average_shares_and_the_scale_error_is_rejected() -> None:
    rule = FACT_RULES.per_class_rule(BERKSHIRE)
    assert rule is not None

    read = await read_per_class_diluted(
        RecordedArchive(BERKSHIRE), BERKSHIRE, recorded_filings(BERKSHIRE), rule, annual
    )

    # The FY2011 10-K says 1,551,174,000,000 for FY2009 (and so on): a million times too large.
    # Later 10-Ks give FY2010 onwards correctly; FY2009 keeps its estimate.
    assert read.rejected == 3
    assert latest_by_year(read.observations) == {
        2010: Decimal(1_635_661),
        2011: Decimal(1_649_891),
        2012: Decimal(1_651_294),
        2013: Decimal(1_643_613),
    }
    # The 2026 10-K is outside the rule's years.
    assert all(o.period.fiscal_year <= 2013 for o in read.observations)


def observation(year: int, value: int, *, fallback: bool, basis: str | None = None) -> Observation:
    return Observation(
        fact_key="diluted_shares",
        period=annual(date(year, 1, 1), date(year, 12, 31)),
        value=Decimal(value),
        unit="shares",
        concept="c",
        accession_number=f"a-{year}",
        form="10-K",
        filed_on=date(year + 1, 2, 1),
        is_fallback=fallback,
        share_class_basis=basis,
    )


def test_per_class_replaces_estimates_but_never_a_reported_value() -> None:
    reported = observation(2024, 100, fallback=False)
    estimate = observation(2023, 90, fallback=True)
    kept_estimate = observation(2022, 80, fallback=True)
    per_class = [
        observation(2024, 101, fallback=False, basis="Class A equivalents"),
        observation(2023, 91, fallback=False, basis="Class A equivalents"),
    ]

    merged = merge_per_class([reported, estimate, kept_estimate], per_class, "diluted_shares")

    assert merged == [reported, kept_estimate, per_class[1]]
