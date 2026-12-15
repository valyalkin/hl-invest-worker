"""The four EDGAR responses parse into typed models with exact amounts (research R-102)."""

from datetime import date
from decimal import Decimal

from client.edgar.payloads import CompanyFacts, Frame, Submissions, TickersFile, loads

TICKERS = b"""{"fields": ["cik", "name", "ticker", "exchange"], "data": [
  [320193, "Apple Inc.", "AAPL", "Nasdaq"],
  [19617, "JPMORGAN CHASE & CO", "JPM", "NYSE"],
  [19617, "JPMORGAN CHASE & CO", "JPM-PC", "NYSE"],
  [1, "Somewhere Inc.", "SMWH", null]
]}"""

FRAME = b"""{"taxonomy": "dei", "tag": "EntityPublicFloat", "uom": "USD", "pts": 3, "data": [
  {"accn": "0000320193-24-000123", "cik": 320193, "entityName": "Apple Inc.", "loc": "US-CA",
   "end": "2024-03-29", "val": 2628553000000},
  {"accn": "0000070502-26-000511", "cik": 70502, "entityName": "X", "loc": "US-VA",
   "end": "2026-05-31", "val": 0},
  {"accn": "0000000002-24-000001", "cik": 2, "entityName": "Y", "end": "2024-06-28",
   "val": 1234567890.55}
]}"""

SUBMISSIONS = b"""{"cik": "1287750", "entityType": "operating", "sic": "", "sicDescription": "",
 "name": "ARES CAPITAL CORP", "tickers": ["ARCC"], "exchanges": ["Nasdaq"],
 "fiscalYearEnd": "1231", "formerNames": [{"name": "ARES CAPITAL CORP OLD", "from": "2004",
 "to": "2005"}], "filings": {"recent": {
   "accessionNumber": ["0001287750-26-000010", "0001287750-26-000004", "0001287750-25-000009"],
   "filingDate": ["2026-04-29", "2026-02-11", "2025-02-12"],
   "reportDate": ["2026-03-31", "2025-12-31", ""],
   "form": ["10-Q", "10-K", "10-K"],
   "primaryDocument": ["a.htm", "b.htm", "c.htm"]
 }, "files": []}}"""

COMPANYFACTS = b"""{"cik": 320193, "entityName": "Apple Inc.", "facts": {
 "dei": {"EntityPublicFloat": {"units": {"USD": [
   {"end": "2024-03-29", "val": 2628553000000, "accn": "0000320193-24-000123", "fy": 2024,
    "fp": "FY", "form": "10-K", "filed": "2024-11-01"}]}}},
 "us-gaap": {
  "Revenues": {"label": "Revenues", "units": {"USD": [
   {"start": "2023-10-01", "end": "2024-09-28", "val": 391035000000,
    "accn": "0000320193-24-000123", "fy": 2024, "fp": "FY", "form": "10-K",
    "filed": "2024-11-01", "frame": "CY2024"}]}},
  "EarningsPerShareDiluted": {"units": {"USD/shares": [
   {"start": "2023-10-01", "end": "2024-09-28", "val": 6.08, "accn": "0000320193-24-000123",
    "form": "10-K", "filed": "2024-11-01"}]}}
 }}}"""


def test_the_tickers_file_keeps_sec_order_and_null_exchanges() -> None:
    rows = TickersFile.model_validate(loads(TICKERS)).rows()

    assert [(r.cik, r.ticker, r.exchange) for r in rows] == [
        (320193, "AAPL", "Nasdaq"),
        (19617, "JPM", "NYSE"),
        (19617, "JPM-PC", "NYSE"),
        (1, "SMWH", None),
    ]


def test_frames_drop_zero_floats_and_keep_exact_values() -> None:
    frame = Frame.model_validate(loads(FRAME))

    assert [row.cik for row in frame.floats()] == [320193, 2]
    assert frame.floats()[0].val == Decimal(2628553000000)
    assert frame.floats()[0].end == date(2024, 3, 29)
    assert frame.floats()[1].val == Decimal("1234567890.55")


def test_submissions_map_empty_sic_to_none_and_find_the_latest_annual_report() -> None:
    submissions = Submissions.model_validate(loads(SUBMISSIONS))

    assert submissions.cik == 1287750
    assert submissions.sic is None
    assert submissions.sic_description is None
    assert submissions.entity_type == "operating"
    assert submissions.fiscal_year_end == "1231"
    assert [n.name for n in submissions.former_names] == ["ARES CAPITAL CORP OLD"]
    refs = submissions.filings.recent.refs()
    assert refs[2].report_date is None
    latest = submissions.latest({"10-K", "10-K/A"})
    assert latest is not None
    assert latest.accession_number == "0001287750-26-000004"
    assert latest.report_date == date(2025, 12, 31)
    assert submissions.latest({"20-F"}) is None


def test_a_numeric_sic_string_is_an_int() -> None:
    raw = loads(SUBMISSIONS.replace(b'"sic": ""', b'"sic": "3571"'))

    assert Submissions.model_validate(raw).sic == 3571


def test_companyfacts_keep_units_as_reported_and_values_exact() -> None:
    facts = CompanyFacts.model_validate(loads(COMPANYFACTS))

    revenue = facts.concept("us-gaap:Revenues")
    assert revenue is not None
    row = revenue.units["USD"][0]
    assert row.val == Decimal(391035000000)
    assert (row.start, row.end, row.filed) == (
        date(2023, 10, 1),
        date(2024, 9, 28),
        date(2024, 11, 1),
    )
    eps = facts.concept("us-gaap:EarningsPerShareDiluted")
    assert eps is not None
    assert eps.units["USD/shares"][0].val == Decimal("6.08")
    cover = facts.concept("dei:EntityPublicFloat")
    assert cover is not None
    assert cover.units["USD"][0].start is None
    assert facts.concept("us-gaap:Missing") is None
    assert facts.concept("ifrs-full:Revenue") is None


def test_trimming_keeps_only_the_named_concepts() -> None:
    facts = CompanyFacts.model_validate(loads(COMPANYFACTS))

    trimmed = facts.trimmed({"us-gaap:Revenues", "dei:EntityPublicFloat", "us-gaap:Nothing"})

    assert set(trimmed.facts["us-gaap"]) == {"Revenues"}
    assert set(trimmed.facts["dei"]) == {"EntityPublicFloat"}
