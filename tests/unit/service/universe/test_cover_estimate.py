"""Newcomers that report shares per class only get a market-cap estimate from their latest
10-K cover page (003 T117: Fox, News Corp, McCormick were never candidates)."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import FilingIndex, Submissions
from model.domain.class_share import ClassCount
from service.universe.cover_estimate import cover_estimate, cover_estimates

FOX = 1754301
FOX_INSTANCE = b"""<?xml version="1.0"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
  xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:dei="http://xbrl.sec.gov/dei/2024">
  <xbrli:context id="A"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis"
    >us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:instant>2026-07-31</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="B"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis"
    >us-gaap:CommonClassBMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:instant>2026-07-31</xbrli:instant></xbrli:period></xbrli:context>
  <dei:EntityCommonStockSharesOutstanding contextRef="A"
    >200000000</dei:EntityCommonStockSharesOutstanding>
  <dei:EntityCommonStockSharesOutstanding contextRef="B"
    >230000000</dei:EntityCommonStockSharesOutstanding>
  <dei:TradingSymbol contextRef="A">FOXA</dei:TradingSymbol>
  <dei:TradingSymbol contextRef="B">FOX</dei:TradingSymbol>
</xbrli:xbrl>"""


def count(symbol: str | None, shares: int) -> ClassCount:
    return ClassCount(
        accession="a",
        filed_on=date(2026, 8, 6),
        member=f"us-gaap:{symbol}Member",
        trading_symbol=symbol,
        shares=shares,
        as_of=date(2026, 7, 31),
    )


def test_each_class_at_its_own_close() -> None:
    estimate = cover_estimate(
        [count("FOXA", 200), count("FOX", 230)], {"FOXA": Decimal("60"), "FOX": Decimal("55")}
    )

    assert estimate == Decimal("24650.00")  # 200 x 60 + 230 x 55


def test_an_unlisted_class_counts_at_the_lowest_listed_close() -> None:
    estimate = cover_estimate(
        [count("A", 100), count("B", 100), count(None, 50)],
        {"A": Decimal("10"), "B": Decimal("8")},
    )

    assert estimate == Decimal("2200.00")  # 1,000 + 800 + 50 x 8


def test_no_priced_class_means_no_estimate() -> None:
    assert cover_estimate([count("X", 100)], {"FOXA": Decimal("60")}) is None
    assert cover_estimate([], {"FOXA": Decimal("60")}) is None


@dataclass
class FakeEdgar:
    fail: set[int] = field(default_factory=set)

    async def submissions(self, cik: int) -> Submissions | None:
        if cik in self.fail:
            raise EdgarUnavailable("submissions", 503)
        if cik != FOX:
            return None
        return Submissions.model_validate(
            {
                "cik": FOX,
                "name": "Fox Corp",
                "entityType": "operating",
                "sic": "4833",
                "sicDescription": "Television Broadcasting Stations",
                "fiscalYearEnd": "0630",
                "filings": {
                    "recent": {
                        "accessionNumber": ["0001754301-26-000040", "0001754301-26-000001"],
                        "form": ["10-K", "10-Q"],
                        "filingDate": ["2026-08-06", "2026-02-04"],
                        "reportDate": ["2026-06-30", "2025-12-31"],
                    }
                },
            }
        )

    async def filing_index(self, cik: int, accession: str) -> FilingIndex | None:
        assert (cik, accession) == (FOX, "0001754301-26-000040")
        return FilingIndex.model_validate(
            {"directory": {"item": [{"name": "foxa-20260630_htm.xml", "type": "text.gif"}]}}
        )

    async def filing_document(self, cik: int, accession: str, name: str) -> bytes | None:
        assert name == "foxa-20260630_htm.xml"
        return FOX_INSTANCE


async def test_fox_is_estimated_from_its_latest_10k_cover_page() -> None:
    closes = {"FOXA": Decimal("60"), "FOX": Decimal("55")}

    estimates = await cover_estimates(FakeEdgar(fail={2}), [FOX, 1, 2], closes)

    assert estimates == {FOX: Decimal("24650000000.00")}
