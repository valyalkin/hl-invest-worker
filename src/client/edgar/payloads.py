"""The four SEC EDGAR responses the jobs read (research R-102), parsed into typed models.

Amounts are `Decimal`, never float (Constitution money rule): JSON numbers are parsed with
`parse_float=Decimal` and integers converted exactly. Unknown fields are ignored so an SEC
addition never breaks a run.
"""

import json
from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator


def loads(body: bytes) -> object:
    """JSON with exact decimals."""
    return json.loads(body, parse_float=Decimal)


def _empty_as_none(value: object) -> object:
    return None if value in {"", None} else value


type OptionalText = Annotated[str | None, BeforeValidator(_empty_as_none)]


class _Payload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)


# ------------------------------------------------------------------------------ tickers file


class TickerRow(_Payload):
    cik: int
    name: str
    ticker: str
    exchange: str | None


class TickersFile(_Payload):
    """`company_tickers_exchange.json`: `fields` + `data` rows, in the SEC's order."""

    fields: list[str]
    data: list[list[object]]

    def rows(self) -> list[TickerRow]:
        return [
            TickerRow.model_validate(dict(zip(self.fields, row, strict=True))) for row in self.data
        ]


# ------------------------------------------------------------------------------------ frames


class FrameRow(_Payload):
    cik: int
    end: date
    val: Decimal
    accn: str


class Frame(_Payload):
    """`frames/dei/EntityPublicFloat/USD/CY{yyyy}Q{q}I.json`."""

    data: list[FrameRow]

    def floats(self) -> list[FrameRow]:
        """Rows with a usable float: `val == 0` means none (live check 2026-12-11)."""
        return [row for row in self.data if row.val > 0]


# ------------------------------------------------------------------------------- archives


class FilingIndexItem(_Payload):
    name: str


class FilingDirectory(_Payload):
    item: list[FilingIndexItem]


class FilingIndex(_Payload):
    """`Archives/edgar/data/<cik>/<accession>/index.json`: the files of one filing."""

    directory: FilingDirectory

    def instance_name(self) -> str | None:
        """The XBRL instance: the SEC's `*_htm.xml` extract of an inline filing, else the one
        plain `.xml` instance (never the schema, linkbases or FilingSummary)."""
        names = [item.name for item in self.directory.item]
        inline = [n for n in names if n.endswith("_htm.xml")]
        if inline:
            return inline[0]
        plain = [
            n
            for n in names
            if n.endswith(".xml")
            and not n.endswith(("_cal.xml", "_def.xml", "_lab.xml", "_pre.xml"))
            and n != "FilingSummary.xml"
        ]
        return plain[0] if len(plain) == 1 else None


# ------------------------------------------------------------------------------- submissions


class FormerName(_Payload):
    name: str


class FilingRef(_Payload):
    accession_number: str
    form: str
    filing_date: date
    report_date: date | None


class RecentFilings(_Payload):
    """Parallel arrays in `filings.recent`."""

    accession_number: list[str] = Field(alias="accessionNumber")
    form: list[str]
    filing_date: list[date] = Field(alias="filingDate")
    report_date: list[OptionalText] = Field(alias="reportDate")

    def refs(self) -> list[FilingRef]:
        return [
            FilingRef(
                accession_number=accession,
                form=form,
                filing_date=filed,
                report_date=date.fromisoformat(report) if report else None,
            )
            for accession, form, filed, report in zip(
                self.accession_number, self.form, self.filing_date, self.report_date, strict=True
            )
        ]


class Filings(_Payload):
    recent: RecentFilings


class Submissions(_Payload):
    """`submissions/CIK##########.json`."""

    cik: int
    name: str
    entity_type: OptionalText = Field(alias="entityType")
    sic: int | None
    sic_description: OptionalText = Field(alias="sicDescription")
    fiscal_year_end: OptionalText = Field(alias="fiscalYearEnd")
    tickers: list[str] = []
    exchanges: list[OptionalText] = []
    former_names: list[FormerName] = Field(default=[], alias="formerNames")
    filings: Filings

    @field_validator("sic", mode="before")
    @classmethod
    def _sic(cls, value: object) -> object:
        # A string in the JSON, "" for companies without one (ARCC, live check).
        return _empty_as_none(value)

    def latest(self, forms: set[str]) -> FilingRef | None:
        """The most recently filed filing of one of `forms` (filings.recent is newest first)."""
        candidates = [ref for ref in self.filings.recent.refs() if ref.form in forms]
        return max(candidates, key=lambda ref: ref.filing_date, default=None)


# ------------------------------------------------------------------------------ companyfacts


class FactRow(_Payload):
    start: date | None = None
    end: date
    val: Decimal
    accn: str
    fy: int | None = None
    fp: str | None = None
    form: str
    filed: date


class Concept(_Payload):
    # Unit keys as reported: USD, EUR, shares, USD/shares, ...
    units: dict[str, list[FactRow]]


class CompanyFacts(_Payload):
    """`api/xbrl/companyfacts/CIK##########.json`; `facts.{taxonomy}.{concept}`."""

    cik: int
    facts: dict[str, dict[str, Concept]] = {}

    def concept(self, name: str) -> Concept | None:
        """`us-gaap:Revenues` style name to its data, or None when not reported."""
        taxonomy, _, concept = name.partition(":")
        return self.facts.get(taxonomy, {}).get(concept)

    def trimmed(self, names: set[str]) -> Self:
        """Only the named concepts (record_edgar.py keeps fixture files small)."""
        kept: dict[str, dict[str, Concept]] = {}
        for name in sorted(names):
            taxonomy, _, concept = name.partition(":")
            found = self.concept(name)
            if found is not None:
                kept.setdefault(taxonomy, {})[concept] = found
        return self.model_copy(update={"facts": kept})
