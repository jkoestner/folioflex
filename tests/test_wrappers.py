"""Tests the wrappers."""

from datetime import date

import pandas as pd
import pytest

from folioflex.portfolio import wrappers
from folioflex.utils import mailer


def test_stock_history():
    """Checks that stock information can be pulled."""
    yahoo = wrappers.Yahoo()
    tickers = ["AMD"]
    min_year = 2020
    stock_data = yahoo.stock_history(tickers, min_year)

    assert round(stock_data.iloc[0]["last_price"], 2) == 49.1, (
        "Stock data not pulled correctly."
    )

    expected_columns = ["ticker", "date", "last_price", "stock_splits"]
    assert list(stock_data.columns) == expected_columns, (
        "Stock data columns not correct."
    )


def test_news():
    """Checks that stock news can be pulled."""
    yahoo = wrappers.Yahoo()
    ticker = "AMD"
    news = yahoo.news(ticker)
    assert news.shape[0] > 0, "News not pulled."


@pytest.mark.xfail
def test_info():
    """Checks that stock information can be pulled."""
    yahoo = wrappers.Yahoo()
    ticker = "AMD"
    info = yahoo.info(ticker)
    assert info.shape[0] > 0, "Info not pulled."


def test_quote():
    """Checks that stock quote can be pulled."""
    yahoo = wrappers.Yahoo()
    ticker = "AMD"
    quote = yahoo.quote(ticker)
    assert quote.shape[0] > 0, "Quote not pulled."


def test_change_percent_missing_day(monkeypatch):
    """Checks that a missing day is not shown as a change of 0."""
    monkeypatch.setattr(
        wrappers.helper, "most_recent_stock_date", lambda: date(2026, 12, 23)
    )

    def set_prices(prices):
        close = pd.DataFrame({"SPY": prices}).set_index(pd.to_datetime(list(prices)))
        data = pd.concat({"Close": close}, axis=1)
        monkeypatch.setattr(wrappers.yf, "download", lambda *_, **__: data)

    set_prices({"2026-12-22": 100.0, "2026-12-23": 101.0})
    change = wrappers.Yahoo().get_change_percent("SPY", days=1)
    assert round(change, 4) == 0.01, "Expected change between the two days"

    set_prices({"2026-12-23": 101.0})
    change = wrappers.Yahoo().get_change_percent("SPY", days=1)
    assert pd.isna(change), "Expected change to be missing"
    # the next day should not be used when the start is missing
    set_prices({"2026-12-22": 100.0, "2026-12-23": 101.0})
    assert pd.isna(wrappers.Yahoo().get_change_percent("SPY", days=2))
    assert mailer.format_return(change) == "unavailable (missing prices)"
