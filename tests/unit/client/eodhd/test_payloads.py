"""EODHD responses parse into exact models (T018): prices and amounts are `Decimal` whether the
provider sends strings or numbers, never through float; unknown fields are ignored."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from client.eodhd.payloads import (
    BulkBar,
    BulkDividend,
    BulkSplit,
    Dividend,
    EodBar,
    Split,
    SymbolRow,
    UserInfo,
    loads,
    parse_list,
)


def test_an_eod_row_parses_exact_decimals_from_numbers_and_ignores_adjusted_close() -> None:
    rows = parse_list(
        EodBar,
        b'[{"date":"2020-08-28","open":504.05,"high":505.77,"low":498.31,"close":499.23,'
        b'"adjusted_close":120.8638,"volume":46907479}]',
    )

    bar = rows[0]
    assert bar.date == date(2020, 8, 28)
    assert bar.close == Decimal("499.23")
    assert isinstance(bar.close, Decimal)
    assert bar.volume == 46907479
    assert not hasattr(bar, "adjusted_close")


def test_an_eod_row_parses_prices_sent_as_strings() -> None:
    bar = EodBar.model_validate(
        {
            "date": "2020-08-28",
            "open": "1",
            "high": "2.5",
            "low": "0.5",
            "close": "1.25",
            "volume": "10",
        }
    )

    assert bar.high == Decimal("2.5")
    assert bar.volume == 10


def test_a_float_value_is_refused_rather_than_rounded() -> None:
    with pytest.raises(ValidationError, match="close"):
        EodBar.model_validate(
            {"date": "2020-08-28", "open": 1, "high": 1, "low": 1, "close": 0.1, "volume": 1}
        )


@pytest.mark.parametrize(
    ("volume", "shares"),
    [("355123588.04", 355123588), ("10.5", 10), ("11.5", 12), ("16379.9", 16380)],
)
def test_a_fractional_bulk_volume_rounds_half_even_to_whole_shares(
    volume: str, shares: int
) -> None:
    # Past bulk days carry these (TSLA 2020-08-31); /api/eod has the whole number.
    bar = EodBar.model_validate(
        {"date": "2020-08-31", "open": 1, "high": 1, "low": 1, "close": 1, "volume": volume}
    )

    assert bar.volume == shares


@pytest.mark.parametrize("volume", ["NaN", "Infinity"])
def test_a_volume_that_is_not_a_number_is_refused(volume: str) -> None:
    with pytest.raises(ValidationError, match="volume"):
        EodBar.model_validate(
            {"date": "2020-08-28", "open": 1, "high": 1, "low": 1, "close": 1, "volume": volume}
        )


def test_a_bulk_row_carries_its_code_and_exchange() -> None:
    row = parse_list(
        BulkBar,
        b'[{"code":"BRK-B","exchange_short_name":"US","date":"2026-12-18","open":480.1,'
        b'"high":482,"low":478.5,"close":481.25,"adjusted_close":481.25,"volume":3120044,'
        b'"prev_close":479.9}]',
    )[0]

    assert row.code == "BRK-B"
    assert row.exchange_short_name == "US"
    assert row.close == Decimal("481.25")


def test_a_split_string_becomes_an_exact_ratio() -> None:
    split = Split.model_validate({"date": "2020-08-31", "split": "4.000000/1.000000"})
    reverse = Split.model_validate({"date": "2024-01-02", "split": "1.000000/10.000000"})

    assert (split.numerator, split.denominator) == (4, 1)
    assert (reverse.numerator, reverse.denominator) == (1, 10)


@pytest.mark.parametrize(
    ("text", "ratio"),
    [("101.375000/100.000000", (811, 800)), ("3.000000/2.000000", (3, 2)), ("4.5/1", (9, 2))],
)
def test_a_decimal_split_ratio_is_kept_exact_in_lowest_terms(
    text: str, ratio: tuple[int, int]
) -> None:
    # The 2020-08-31 bulk file has NCRRP at 101.375000/100.000000.
    split = Split.model_validate({"date": "2020-08-31", "split": text})

    assert (split.numerator, split.denominator) == ratio


@pytest.mark.parametrize("text", ["4", "4/0", "0/1", "a/b", "4./1", "-2/1", "0.000000/1.000000"])
def test_a_bad_split_ratio_is_refused(text: str) -> None:
    with pytest.raises(ValidationError, match="split"):
        Split.model_validate({"date": "2020-08-31", "split": text})


def test_a_bulk_split_carries_its_code() -> None:
    split = BulkSplit.model_validate(
        {"code": "AAPL", "exchange": "US", "date": "2020-08-31", "split": "4.000000/1.000000"}
    )

    assert split.code == "AAPL"
    assert split.numerator == 4


def test_a_dividend_uses_the_unadjusted_amount_as_traded() -> None:
    dividend = parse_list(
        Dividend,
        b'[{"date":"2020-08-07","value":0.205,"unadjustedValue":0.82,"currency":"USD",'
        b'"declarationDate":"2020-07-30","recordDate":"2020-08-10","paymentDate":"2020-08-13",'
        b'"period":"Quarterly"}]',
    )[0]

    assert dividend.ex_date == date(2020, 8, 7)
    assert dividend.amount == Decimal("0.82")
    assert dividend.currency == "USD"


def test_a_dividend_without_an_unadjusted_amount_uses_value() -> None:
    dividend = Dividend.model_validate({"date": "2024-05-10", "value": "0.25", "currency": "USD"})

    assert dividend.amount == Decimal("0.25")


def test_a_bulk_dividend_reads_its_dividend_field() -> None:
    dividend = BulkDividend.model_validate(
        {
            "code": "KO",
            "exchange": "US",
            "date": "2020-09-14",
            "dividend": "0.41",
            "currency": "USD",
        }
    )

    assert dividend.code == "KO"
    assert dividend.amount == Decimal("0.41")


def test_a_symbol_row_reads_the_provider_names() -> None:
    row = SymbolRow.model_validate(
        {
            "Code": "JPM-PC",
            "Name": "JPMorgan Chase & Co",
            "Country": "USA",
            "Exchange": "NYSE",
            "Currency": "USD",
            "Type": "Preferred Stock",
            "Isin": None,
        }
    )

    assert row.code == "JPM-PC"
    assert row.type == "Preferred Stock"
    assert row.isin is None


def test_user_info_reads_the_call_counter_only() -> None:
    user = UserInfo.model_validate(
        loads(
            b'{"name":"Someone","email":"x@example.org","subscriptionType":"monthly",'
            b'"apiRequests":306,"dailyRateLimit":10000,"apiRequestsDate":"2026-12-21"}'
        )
    )

    assert user.api_requests == 306
    assert user.daily_rate_limit == 10000
    assert not hasattr(user, "email")
    assert not hasattr(user, "name")


def test_a_non_list_body_is_refused() -> None:
    with pytest.raises(ValueError, match="list"):
        parse_list(EodBar, b'{"error":"not found"}')
