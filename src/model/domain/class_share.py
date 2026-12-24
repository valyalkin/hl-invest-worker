"""One class of one filing's cover page (data-model.md `class_share_counts`, research R-211)."""

from datetime import date

from pydantic import BaseModel, ConfigDict


class ClassCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    accession: str
    filed_on: date
    # e.g. us-gaap:CommonClassAMember; None for a cover page without class members.
    member: str | None
    # None for an unlisted class (Alphabet class B).
    trading_symbol: str | None
    shares: int
    as_of: date


# Cover pages tag trading symbols per class from 2019 filings on. A company-wide total shares
# outstanding filed only before then (Visa's 2009 cover) does not make per-class counts unneeded.
CLASS_TAGGING_YEAR = 2019
