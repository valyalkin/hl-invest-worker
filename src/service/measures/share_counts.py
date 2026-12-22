"""Share counts on a trading day's basis (003 research R-210, R-212). Pure.

Single class (US1): the cover-page `shares_outstanding` fact filed on or before the day, put on
the day's basis by the splits effective after its count date. Per-class counts come in US2.
"""

from collections.abc import Sequence
from datetime import date

from pydantic import BaseModel, ConfigDict

from model.domain.corporate_action import Split
from model.domain.fact import StoredValue
from model.domain.split_factor import adjust_shares, factor


class ShareCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    # On the trading day's basis.
    shares: int
    # The count date reported (the cover date), before any adjustment.
    as_of: date
    accession: str


def latest_filed(facts: Sequence[StoredValue], day: date) -> StoredValue | None:
    """The latest count date among values filed on or before `day`; a restatement of the same
    date (filed later) wins."""
    known = [fact for fact in facts if fact.filed_on <= day]
    return max(known, key=lambda f: (f.period.end, f.filed_on), default=None)


def single_class_shares(
    facts: Sequence[StoredValue], splits: Sequence[Split], day: date
) -> ShareCount | None:
    latest = latest_filed(facts, day)
    if latest is None:
        return None
    as_of = latest.period.end
    # A count is dated before it is filed, so as_of <= day; min() only guards bad data.
    split_factor = factor(splits, min(as_of, day), day)
    return ShareCount(
        shares=adjust_shares(int(latest.value), split_factor),
        as_of=as_of,
        accession=latest.accession_number,
    )
