"""Market-cap estimates for newcomers that report their shares per class only (003 T117).

Fox, News Corp, McCormick and others tag `dei:EntityCommonStockSharesOutstanding` per share
class, never as one company total, so the SEC's shares-outstanding frames (where newcomers'
estimates come from, R-214) have no row for them, and they never became candidates. For a listed
company with two or more common classes the provider prices and no frame row, the latest 10-K's
cover page is read instead: each class's shares times its own close, and a class whose ticker has
no close (unlisted, as Fox has none) at the lowest close of the listed classes, so the estimate
errs low (market-rules 1.3.0 counts an unlisted common class at the listed price).
"""

import logging
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Protocol

from client.edgar.errors import EdgarUnavailable
from client.edgar.payloads import Submissions
from model.domain.class_share import ClassCount
from model.domain.fact import Filing
from service.fundamentals.class_facts import ArchiveEdgar, read_class_facts
from service.job_run.task_group import run_all

log = logging.getLogger(__name__)

CENTS = Decimal("0.01")
ANNUAL_10K = {"10-K", "10-K/A"}


class CoverEdgar(ArchiveEdgar, Protocol):
    async def submissions(self, cik: int) -> Submissions | None: ...


def cover_estimate(counts: Sequence[ClassCount], closes: Mapping[str, Decimal]) -> Decimal | None:
    """None when no class on the cover page has a close."""
    priced = [
        closes[c.trading_symbol]
        for c in counts
        if c.trading_symbol is not None and c.trading_symbol in closes
    ]
    if not priced:
        return None
    floor = min(priced)
    total = sum(
        (Decimal(c.shares) * closes.get(c.trading_symbol or "", floor) for c in counts),
        Decimal(0),
    )
    return total.quantize(CENTS)


async def cover_estimates(
    edgar: CoverEdgar, ciks: Iterable[int], closes: Mapping[str, Decimal]
) -> dict[int, Decimal]:
    """One estimate per CIK whose latest 10-K cover page gives one; the others are left out
    (they stay sized on the public float, as before)."""
    estimates: dict[int, Decimal] = {}

    async def one(cik: int) -> None:
        try:
            await _one(cik)
        except EdgarUnavailable as exc:
            log.warning(
                "cover_estimate_failed", extra={"fields": {"cik": cik, "reason": exc.safe_message}}
            )

    async def _one(cik: int) -> None:
        submissions = await edgar.submissions(cik)
        latest = submissions.latest(ANNUAL_10K) if submissions is not None else None
        if latest is None:
            return
        filing = Filing(
            accession_number=latest.accession_number,
            form=latest.form,
            filed_on=latest.filing_date,
            period_end=latest.report_date,
        )
        read = await read_class_facts(edgar, cik, [filing])
        estimate = cover_estimate(read.counts, closes)
        if estimate is not None:
            estimates[cik] = estimate

    await run_all(one(cik) for cik in sorted(set(ciks)))
    log.info("universe_cover_estimates", extra={"fields": {"estimated": len(estimates)}})
    return estimates
