"""Every common share class becomes a listing; renames, delistings and provider symbols
(research R-205, analysis G1 and G2)."""

from datetime import date
from uuid import UUID, uuid4

from client.edgar.payloads import TickerRow
from service.universe.listing_classes import (
    AddListing,
    ChangeListing,
    CurrentListing,
    DelistListing,
    RemoveListing,
    non_class_tickers,
    plan_listings,
    sec_tickers,
)
from tests.unit.service.universe.support import RULES

TODAY = date(2026, 12, 22)
COMMON = "Common Stock"


def rows(cik: int, *tickers: tuple[str, str]) -> list[tuple[int, TickerRow]]:
    return [
        (position, TickerRow(cik=cik, name="Co", ticker=ticker, exchange=exchange))
        for position, (ticker, exchange) in enumerate(tickers)
    ]


def held(
    ticker: str,
    *,
    sec_order: int = 0,
    symbol: str | None = None,
    exchange: str = "XNAS",
    last_bar: date | None = None,
    listing_id: UUID | None = None,
) -> CurrentListing:
    return CurrentListing(
        id=listing_id or uuid4(),
        ticker=ticker,
        exchange_mic="XNAS" if exchange == "XNAS" else "XNYS",
        sec_order=sec_order,
        provider_symbol=symbol,
        ticker_since=date(2024, 1, 2),
        last_bar_date=last_bar,
    )


ALPHABET = rows(
    1652044,
    ("GOOGL", "Nasdaq"),
    ("GOOG", "Nasdaq"),
    ("GOOGM", "Nasdaq"),
    ("GOOGN", "Nasdaq"),
)
PROVIDER = {
    "GOOGL": COMMON,
    "GOOG": COMMON,
    "BRK-A": COMMON,
    "BRK-B": COMMON,
    "FOX": COMMON,
    "FOXA": COMMON,
    "NWS": COMMON,
    "NWSA": COMMON,
    "JPM": COMMON,
    "JPM-PC": "Preferred Stock",
    "AMJB": "ETF",
    "VYLD": "ETF",
    "FB": COMMON,
    "META": COMMON,
    "XOM": COMMON,
}


def test_alphabet_gets_both_common_classes_and_never_its_notes() -> None:
    googl = held("GOOGL", sec_order=0, symbol=None)

    plan = plan_listings(RULES, sec_tickers(RULES, ALPHABET), PROVIDER, [googl], TODAY)

    assert plan.changes == (
        ChangeListing(googl.id, "GOOGL", "XNAS", 0, "GOOGL.US"),
        AddListing("GOOG", "XNAS", 1, "GOOG.US"),
    )
    assert plan.live == ("GOOGL", "GOOG")


def test_berkshire_fox_and_news_corp_classes_from_scratch() -> None:
    for sec in (
        rows(1067983, ("BRK-B", "NYSE"), ("BRK-A", "NYSE")),
        rows(1754301, ("FOXA", "Nasdaq"), ("FOX", "Nasdaq")),
        rows(1564708, ("NWSA", "Nasdaq"), ("NWS", "Nasdaq")),
    ):
        plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [], TODAY)

        assert [c.ticker for c in plan.changes if isinstance(c, AddListing)] == [
            ticker for _, row in sec for ticker in [row.ticker]
        ]
        assert all(
            isinstance(c, AddListing) and c.provider_symbol == f"{c.ticker}.US"
            for c in plan.changes
        )


def test_preferred_shares_funds_and_etns_never_become_listings() -> None:
    sec = rows(19617, ("JPM", "NYSE"), ("JPM-PC", "NYSE"), ("AMJB", "NYSE"), ("VYLD", "NYSE"))

    plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [], TODAY)

    assert plan.changes == (AddListing("JPM", "XNYS", 0, "JPM.US"),)
    assert [t.ticker for t in sec_tickers(RULES, sec)] == ["JPM", "AMJB", "VYLD"]  # suffix filter


def test_a_common_ticker_the_provider_lacks_is_not_added() -> None:
    sec = rows(1652044, ("GOOGL", "Nasdaq"), ("GOOGX", "Nasdaq"))

    plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [], TODAY)

    assert plan.changes == (AddListing("GOOGL", "XNAS", 0, "GOOGL.US"),)


def test_a_company_the_provider_does_not_list_keeps_its_listing_without_a_symbol() -> None:
    sec = rows(1, ("ACME", "NYSE"))
    acme = held("ACME", exchange="XNYS")

    kept = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [acme], TODAY)
    fresh = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [], TODAY)

    assert kept.changes == ()
    assert kept.live == ("ACME",)
    assert kept.not_in_provider == ("ACME",)
    assert fresh.changes == (AddListing("ACME", "XNYS", 0, None),)
    assert fresh.not_in_provider == ("ACME",)


def test_the_exxon_override_row_becomes_a_listing() -> None:
    override = next(o for o in RULES.listing_overrides if o.ticker == "XOM")
    sec = [(99, TickerRow(cik=override.cik, name=override.name, ticker="XOM", exchange="NYSE"))]

    plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [], TODAY)

    assert plan.changes == (AddListing("XOM", "XNYS", 99, "XOM.US"),)


def test_missing_from_both_sources_is_a_delisting_on_the_last_bar_date() -> None:
    sec = rows(1754301, ("FOXA", "Nasdaq"))
    foxa = held("FOXA", sec_order=0, symbol="FOXA.US")
    gone = held("FOXB", sec_order=1, symbol="FOXB.US", last_bar=date(2026, 12, 18))

    plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [foxa, gone], TODAY)

    assert plan.changes == (DelistListing(gone.id, date(2026, 12, 18)),)
    assert plan.live == ("FOXA",)


def test_a_delisting_without_bars_is_dated_today() -> None:
    gone = held("ZZZ", symbol="ZZZ.US")
    plan = plan_listings(RULES, [], PROVIDER, [gone], TODAY)

    assert plan.changes == (DelistListing(gone.id, TODAY),)


def test_missing_from_only_one_source_is_not_a_delisting() -> None:
    sec = rows(1754301, ("FOXA", "Nasdaq"), ("FOX", "Nasdaq"))
    foxa = held("FOXA", sec_order=0, symbol="FOXA.US")
    fox = held("FOX", sec_order=1, symbol="FOX.US")
    nwsa = held("NWSA", sec_order=2, symbol="NWSA.US")

    sec_only = plan_listings(RULES, sec_tickers(RULES, sec), {"FOXA": COMMON}, [foxa, fox], TODAY)
    provider_only = plan_listings(
        RULES, sec_tickers(RULES, sec), PROVIDER, [foxa, fox, nwsa], TODAY
    )

    assert not any(isinstance(c, DelistListing) for c in sec_only.changes)
    assert sec_only.symbol_pending == ()
    assert "FOX" in sec_only.live
    assert not any(isinstance(c, DelistListing) for c in provider_only.changes)
    assert provider_only.live == ("FOXA", "FOX", "NWSA")


def test_a_ticker_change_moves_the_provider_symbol_and_keeps_the_listing() -> None:
    facebook = held("FB", symbol="FB.US", listing_id=UUID(int=7))
    sec = rows(1326801, ("META", "Nasdaq"))

    plan = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [facebook], TODAY)

    assert plan.changes == (
        ChangeListing(
            UUID(int=7),
            "META",
            "XNAS",
            0,
            "META.US",
            former_ticker="FB",
            former_since=date(2024, 1, 2),
        ),
    )
    assert plan.live == ("META",)


def test_until_the_provider_lists_the_new_ticker_the_old_symbol_stays_pending() -> None:
    facebook = held("FB", symbol="FB.US", listing_id=UUID(int=7))
    sec = rows(1326801, ("META", "Nasdaq"))
    provider = {"FB": COMMON}  # the symbol list has not caught up

    first = plan_listings(RULES, sec_tickers(RULES, sec), provider, [facebook], TODAY)
    renamed = held("META", symbol="FB.US", listing_id=UUID(int=7))
    later = plan_listings(RULES, sec_tickers(RULES, sec), PROVIDER, [renamed], TODAY)

    assert first.changes == (
        ChangeListing(
            UUID(int=7),
            "META",
            "XNAS",
            0,
            "FB.US",
            former_ticker="FB",
            former_since=date(2024, 1, 2),
        ),
    )
    assert first.symbol_pending == ("META",)
    assert not any(isinstance(c, DelistListing) for c in first.changes)
    assert later.changes == (ChangeListing(UUID(int=7), "META", "XNAS", 0, "META.US"),)
    assert later.symbol_pending == ()


def test_an_unchanged_listing_is_left_alone() -> None:
    googl = held("GOOGL", sec_order=0, symbol="GOOGL.US")
    goog = held("GOOG", sec_order=1, symbol="GOOG.US")

    plan = plan_listings(RULES, sec_tickers(RULES, ALPHABET), PROVIDER, [googl, goog], TODAY)

    assert plan.changes == ()
    assert plan.live == ("GOOGL", "GOOG")


def test_duplicate_and_off_exchange_rows_are_ignored() -> None:
    sec = rows(1, ("ACME", "NYSE"), ("ACME", "Nasdaq"), ("ACMX", "OTC"), ("ACME-WT", "NYSE"))

    assert [(t.ticker, t.exchange_mic) for t in sec_tickers(RULES, sec)] == [("ACME", "XNYS")]


# EODHD calls Alphabet's Nasdaq-listed notes "Common Stock" too (T117, 2026-12-27).
NOTES_AS_COMMON = PROVIDER | {"GOOGM": COMMON, "GOOGN": COMMON}
ALPHABET_COVER = frozenset({"GOOGL", "GOOG"})


def test_tickers_not_on_the_cover_page_are_not_share_classes() -> None:
    sec = sec_tickers(RULES, ALPHABET)

    assert non_class_tickers(sec, ALPHABET_COVER) == {"GOOGM", "GOOGN"}
    assert non_class_tickers(sec, None) == set()
    # A cover page naming a ticker the SEC no longer lists (a rename) tells nothing.
    assert non_class_tickers(sec, frozenset({"GOOGL", "GOOG", "OLD"})) == set()


def test_notes_the_provider_calls_common_are_removed_and_never_added() -> None:
    googl, goog, googm = (
        held("GOOGL", symbol="GOOGL.US"),
        held("GOOG", sec_order=1, symbol="GOOG.US"),
        held("GOOGM", sec_order=2, symbol="GOOGM.US"),
    )

    plan = plan_listings(
        RULES,
        sec_tickers(RULES, ALPHABET),
        NOTES_AS_COMMON,
        [googl, goog, googm],
        TODAY,
        cover_symbols=ALPHABET_COVER,
    )

    assert plan.changes == (RemoveListing(googm.id, "GOOGM"),)
    assert plan.live == ("GOOGL", "GOOG")


def test_without_a_cover_page_every_common_ticker_is_a_listing() -> None:
    plan = plan_listings(RULES, sec_tickers(RULES, ALPHABET), NOTES_AS_COMMON, [], TODAY)

    assert [c.ticker for c in plan.changes if isinstance(c, AddListing)] == [
        "GOOGL",
        "GOOG",
        "GOOGM",
        "GOOGN",
    ]
