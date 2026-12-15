"""Builders for universe tests: rules from the real file, and small SEC payloads."""

from datetime import date
from decimal import Decimal

from client.edgar.payloads import Frame, FrameRow, Submissions
from config.edgar import PROJECT_ROOT
from model.domain.company import PublicFloat
from model.rules.universe_rules import UniverseRules, load_universe_rules

RULES: UniverseRules = load_universe_rules(PROJECT_ROOT / "rules")
TODAY = date(2026, 12, 11)
BILLION = Decimal(1_000_000_000)


def float_of(billions: str, as_of: date = date(2026, 6, 30)) -> PublicFloat:
    return PublicFloat(amount=Decimal(billions) * BILLION, as_of=as_of)


def submissions(
    *,
    cik: int = 320193,
    sic: str = "3571",
    entity_type: str = "operating",
    filings: tuple[tuple[str, str, str], ...] = (("0000320193-26-000100", "10-K", "2026-11-03"),),
) -> Submissions:
    """`filings` rows: (accession, form, filed), newest first."""
    return Submissions.model_validate(
        {
            "cik": str(cik),
            "name": "Test Co",
            "entityType": entity_type,
            "sic": sic,
            "sicDescription": "Test",
            "fiscalYearEnd": "1231",
            "filings": {
                "recent": {
                    "accessionNumber": [f[0] for f in filings],
                    "form": [f[1] for f in filings],
                    "filingDate": [f[2] for f in filings],
                    "reportDate": ["" for _ in filings],
                }
            },
        }
    )


def frame(*rows: tuple[int, str, date]) -> Frame:
    """Rows (cik, value, end)."""
    return Frame(
        data=[
            FrameRow(cik=cik, val=Decimal(value), end=end, accn=f"{cik:010d}-00-000001")
            for cik, value, end in rows
        ]
    )
