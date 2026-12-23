"""Which 10-Ks are read for per-class share counts, and how a missing or bad instance is counted
(research R-211, analysis I1)."""

from datetime import date

import pytest

from client.edgar.payloads import FilingIndex
from model.domain.fact import Filing
from model.rules.fact_rules import ClassFactRules
from service.fundamentals.class_facts import (
    filings_to_read,
    listing_ticker,
    needs_class_facts,
    read_class_facts,
)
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
