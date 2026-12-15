"""One primary listing per company: the first NYSE/Nasdaq ticker in SEC order (research R-106)."""

from datetime import date
from uuid import uuid4

from client.edgar.payloads import TickerRow
from model.domain.listing import Listing
from service.universe.listings_reconciler import (
    Create,
    Delist,
    PrimaryTicker,
    Unchanged,
    Update,
    primary_ticker,
    reconcile,
)
from tests.unit.service.universe.support import RULES

JPM = ["JPM", "JPM-PC", "AMJB", "JPM-PD", "JPM-PJ", "JPM-PK", "JPM-PL", "JPM-PM", "VYLD"]


def rows(cik: int, *tickers: tuple[str, str | None]) -> list[tuple[int, TickerRow]]:
    return [
        (100 + i, TickerRow(cik=cik, name="X", ticker=t, exchange=e))
        for i, (t, e) in enumerate(tickers)
    ]


def listing(ticker: str = "OLD", since: date = date(2024, 1, 1)) -> Listing:
    return Listing(
        id=uuid4(),
        company_id=uuid4(),
        exchange_mic="XNYS",
        ticker=ticker,
        sec_order=5,
        listed_from=date(2020, 1, 1),
        ticker_since=since,
    )


def test_jpmorgan_gets_only_jpm() -> None:
    found = primary_ticker(RULES, rows(19617, *((t, "NYSE") for t in JPM)))

    assert found == PrimaryTicker(ticker="JPM", exchange_mic="XNYS", sec_order=100)


def test_alphabet_gets_only_googl() -> None:
    found = primary_ticker(
        RULES, rows(1652044, *((t, "Nasdaq") for t in ["GOOGL", "GOOG", "GOOGM"]))
    )

    assert found is not None
    assert (found.ticker, found.exchange_mic) == ("GOOGL", "XNAS")


def test_otc_and_excluded_shapes_are_skipped() -> None:
    found = primary_ticker(
        RULES, rows(1, ("ABCWF", "OTC"), ("ABC-WT", "NYSE"), ("ABC-PA", "NYSE"), ("ABC", "NYSE"))
    )

    assert found is not None
    assert (found.ticker, found.sec_order) == ("ABC", 103)


def test_no_nyse_or_nasdaq_ticker_is_none() -> None:
    assert primary_ticker(RULES, rows(1, ("ABCF", "OTC"), ("ABCD", None))) is None


def test_first_sight_creates_one_listing() -> None:
    primary = PrimaryTicker(ticker="AAPL", exchange_mic="XNAS", sec_order=7)

    assert reconcile(None, primary) == Create(primary)


def test_the_same_ticker_changes_nothing() -> None:
    current = listing("AAPL")

    assert reconcile(current, PrimaryTicker("AAPL", "XNYS", 5)) == Unchanged()


def test_a_ticker_change_keeps_the_listing_and_moves_the_old_ticker_to_history() -> None:
    current = listing("FB", since=date(2012, 5, 18))

    action = reconcile(current, PrimaryTicker("META", "XNAS", 9))

    assert action == Update(
        current.id,
        PrimaryTicker("META", "XNAS", 9),
        former_ticker="FB",
        former_since=date(2012, 5, 18),
    )


def test_a_move_between_exchanges_updates_without_history() -> None:
    current = listing("ABC")

    action = reconcile(current, PrimaryTicker("ABC", "XNAS", 5))

    assert action == Update(
        current.id, PrimaryTicker("ABC", "XNAS", 5), former_ticker=None, former_since=None
    )


def test_losing_every_ticker_delists() -> None:
    current = listing("ABC")

    assert reconcile(current, None) == Delist(current.id)
    assert reconcile(None, None) == Unchanged()


def test_a_delisted_company_listed_again_gets_a_new_listing() -> None:
    gone = listing("ABC").model_copy(update={"delisted_on": date(2025, 1, 1)})
    primary = PrimaryTicker("ABC", "XNYS", 3)

    assert reconcile(gone, primary) == Create(primary)
    assert reconcile(gone, None) == Unchanged()
