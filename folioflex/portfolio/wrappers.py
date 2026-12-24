"""
Creates wrappers for different data sources.

The data sources or api may change or become obsolete. This wrapper abstracts the data
from the larger portfolio project, and allows easier integration.

"""

import re
import warnings
from datetime import datetime, time, timedelta
from io import StringIO
from time import sleep
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlencode

import fredapi
import pandas as pd
import requests
import yfinance as yf
from bs4 import BeautifulSoup
from pandas.errors import Pandas4Warning  # for warnings filter

from folioflex.portfolio import helper
from folioflex.utils import config_helper, custom_logger

warnings.filterwarnings("ignore", category=Pandas4Warning)

pd.options.display.float_format = "{:,.2f}".format

logger = custom_logger.setup_logging(__name__)


class BLS:
    """
    Wrapper for bureau of labor statistics.

    Class that provides functions that use data from bureau of labor statistics.
    https://www.bls.gov/cpi/

    The api documentation can be found here and using v1 so don't need an api key:
    https://www.bls.gov/developers/api_signature.htm
    """

    def __init__(self) -> None:
        pass

    def get_cpi(self) -> Dict[str, Any]:
        """
        Get the latest CPI information.

        Returns
        -------
        cpi : dict
            dictionary of CPI information

        """
        # Series ID for CPI-U (U.S. city average, All items)
        series_id = "CUSR0000SA0"
        url = f"https://api.bls.gov/publicAPI/v1/timeseries/data/{series_id}"
        response = requests.get(url)

        data = response.json()

        if data["status"] != "REQUEST_SUCCEEDED":
            logger.warning(data["message"])
            return {"cpi": None, "year": None, "month": None}

        # Process the data as needed
        cpi = {
            "cpi": (
                float(data["Results"]["series"][0]["data"][0]["value"])
                / float(data["Results"]["series"][0]["data"][12]["value"])
            ),
            "year": data["Results"]["series"][0]["data"][0]["year"],
            "month": data["Results"]["series"][0]["data"][0]["periodName"],
        }
        return cpi


class Finviz:
    """
    Wrapper for FinViz data.

    Class that provides functions that use data from FinViz data.

    """

    def __init__(self) -> None:
        pass

    def get_heatmap_data(self, timeframe: str = "day") -> pd.DataFrame:
        """
        Get heatmap data from finviz.

        [Source: FinViz]
        [Snippet Source: OpenBB - function `get_heatmap_data`]

        Parameters
        ----------
        timeframe : str
            Timeframe to get performance for

        Returns
        -------
        heatmap_data : pd.DataFrame
            Dataframe of tickers, changes and sectors

        """
        # dict of valid timeframes
        timeframe_map = {
            "day": "lastChange",
            "week": "perf1w",
            "month": "perf4w",
            "3month": "perf13w",
            "6month": "perf26w",
            "year": "perf52w",
            "ytd": "perfYtd",
        }

        if timeframe not in timeframe_map:
            logger.warning(f"{timeframe} is an invalid timeframe")
            return pd.DataFrame()

        url = (
            f"https://finviz.com/api/bubbles.ashx"
            f"?x=sector&y={timeframe_map[timeframe]}&size=marketCap&color=sector"
            f"&idx=sp500&rangeX=&rangeY=&sec=&ind=&cap=&sh_avgvol=&tickers=&excludeTickers="
        )

        # get data
        request = requests.get(url, headers=_get_header(), timeout=10)
        request.raise_for_status()
        data = request.json()

        # heatmap
        heatmap_df = pd.DataFrame(data).rename(
            columns={
                "size": "market_value",
                "color": "sector",
                "y": "return_pct",
            }
        )
        heatmap_df["return_pct"] = heatmap_df["return_pct"] / 100

        return heatmap_df


class Fred:
    """
    Wrapper for federal reserve data.

    Class that provides functions that use data from federal reserve.

    The api documentation can be found here:
    https://fred.stlouisfed.org/docs/api/fred/
    """

    def __init__(self) -> None:
        pass

    def get_summary(self) -> Dict[str, Any]:
        """
        Get a summary of FRED data.

        Returns
        -------
        fred_summary : dict
            provides dictionary of FRED data

        """
        fred_lkup = {
            "recession": "RECPROUSM156N",
            "unemployment": "UNRATE",
            "inflation": "CPIAUCSL",
            "fed_funds": "FEDFUNDS",
            "housing_starts": "HOUST",
            "10_year": "DGS10",
        }
        fred_summary = {
            "recession": None,
            "unemployment": None,
            "inflation": None,
            "fed_funds": None,
            "housing_starts": None,
            "10_year": None,
        }
        if config_helper.FRED_API is None:
            logger.warning(
                "No FRED API key found you can sign up free here http://research.stlouisfed.org/fred2/"
            )
            return fred_summary
        fred = fredapi.Fred(api_key=config_helper.FRED_API)
        for key, value in fred_lkup.items():
            fred_summary[key] = fred.get_series(value).iloc[-1]

        return fred_summary

    def get_series(
        self, series_id: str, start: Optional[str] = None
    ) -> Optional[pd.Series]:
        """
        Get the observations of a FRED series.

        Parameters
        ----------
        series_id : str
            the FRED series id, e.g. UNRATE
        start : str (optional)
            the first date to get - format YYYY-MM-DD
            default is all observations

        Returns
        -------
        series : Series
            observations indexed by date without missing values, None when there is
            no FRED API key

        """
        if config_helper.FRED_API is None:
            logger.warning(
                "No FRED API key found you can sign up free here http://research.stlouisfed.org/fred2/"
            )
            return None
        fred = fredapi.Fred(api_key=config_helper.FRED_API)
        series = fred.get_series(series_id, observation_start=start)
        return series.dropna()


class TradingView:
    """
    Wrapper for Trading View api.

    Class that provides functions that use data from TradingView.
    https://www.tradingview.com

    """

    def __init__(self) -> None:
        pass

    def get_economic_calendar(
        self,
        to_date: Optional[str] = None,
        from_date: Optional[str] = None,
        minImportance: int = 1,
    ) -> pd.DataFrame:
        """
        Get the latest economic calendar.

        This is sourced from the following site:
        https://www.tradingview.com/economic-calendar/

        Parameters
        ----------
        to_date : str (optional)
            the end date of the calendar - format YYYY-MM-DD
            default is today
        from_date : str (optional)
            the start date of the calendar - format YYYY-MM-DD
            default is 7 days ago
        minImportance : int (optional)
            the minimum importance of the event
            default is 1

        Returns
        -------
        calendar : DataFrame
            DataFrame of economic calendar

        """

        def normalize_date(date, time_value):
            # Format the date and time in ISO 8601 format
            normalize_dt = datetime.combine(date, time_value)
            normalize_dt = normalize_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            return normalize_dt

        if to_date is None:
            to_date_dt = datetime.now() + timedelta(days=7)
        else:
            to_date_dt = datetime.strptime(to_date, "%Y-%m-%d")

        if from_date is None:
            from_date_dt = to_date_dt - timedelta(days=14)
        else:
            from_date_dt = datetime.strptime(from_date, "%Y-%m-%d")

        to_date_iso = normalize_date(to_date_dt, time(23, 0, 0, 0))
        from_date_iso = normalize_date(from_date_dt, time(0, 0, 0, 0))

        url = "https://economic-calendar.tradingview.com/events"
        payload = {
            "from": from_date_iso,
            "to": to_date_iso,
            "countries": ["US"],
            "minImportance": minImportance,
        }
        # headers are now required as 07/24/2024
        headers = {"Origin": "https://us.tradingview.com"}
        response = requests.get(url, params=payload, headers=headers).json()
        calendar = pd.DataFrame(response["result"])
        release = pd.to_datetime(calendar["date"]).dt.tz_convert("US/Eastern")
        calendar["date"] = release.dt.date
        calendar["time"] = release.dt.strftime("%H:%M")
        # select columns to keep
        calendar = calendar[
            [
                "date",
                "time",
                "title",
                "indicator",
                "source",
                "period",
                "actual",
                "previous",
                "forecast",
                "unit",
                "comment",
                "importance",
                "country",
            ]
        ]

        return calendar


class Web:
    """
    Wrapper for web data.

    Class that provides functions that use data from web data.

    """

    def __init__(self) -> None:
        pass

    def get_sp500_tickers(self) -> pd.DataFrame:
        """
        Provide sp500 tickers with sectors.

        Returns
        -------
        sp500_tickers : DataFrame
        sp500 tickers and sectors

        """
        url = r"https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
        request = requests.get(url, headers=_get_header(), timeout=10)
        request.raise_for_status()

        sp500_tickers = pd.read_html(StringIO(request.text))[0][
            ["Symbol", "GICS Sector"]
        ]

        sp500_tickers = sp500_tickers.rename(
            columns={
                "GICS Sector": "sector",
                "Symbol": "ticker",
            },
        )

        return sp500_tickers

    def insider_activity(self, ticker: str) -> pd.DataFrame:
        """
        Get insider activity.

        [Source: Business Insider]
        [Snippet Source: OpenBB - function `get_insider_activity`]

        Parameters
        ----------
        ticker : str
            The ticker to get insider activity for

        Returns
        -------
        df_insider : DataFrame
            Insider activity data

        """
        url = f"https://markets.businessinsider.com/stocks/{ticker.lower()}-stock"
        response = requests.get(url, headers=_get_header(), timeout=10)
        soup = BeautifulSoup(response.content, "html.parser")

        d_insider = {}
        l_insider_vals = []
        for idx, insider_val in enumerate(
            soup.find_all("td", {"class": "table__td text-center"})
        ):
            l_insider_vals.append(insider_val.text.strip())

            # Add value to dictionary
            if (idx + 1) % 6 == 0:
                # Check if we are still parsing insider trading activity
                if "/" not in l_insider_vals[0]:
                    break
                d_insider[(idx + 1) // 6] = l_insider_vals
                l_insider_vals = []

        df_insider = pd.DataFrame.from_dict(
            d_insider,
            orient="index",
            columns=["Date", "Shares Traded", "Shares Held", "Price", "Type", "Option"],
        )

        df_insider["Date"] = pd.to_datetime(df_insider["Date"])

        l_names = []
        # get name
        s_names = soup.find_all("a", {"onclick": "silentTrackPI()"})
        l_names = [s_name.text.strip() for s_name in s_names]
        df_insider["Insider"] = l_names

        df_insider = df_insider.set_index("Date")
        df_insider = df_insider.sort_index(ascending=False)
        return df_insider


def _get_header() -> Dict[str, str]:
    """
    Get header for requests.

    Returns
    -------
    headers : str
        header for requests

    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/58.0.3029.110 Safari/537.3"
    }
    return headers


def _convert_to_number(s: str) -> float:
    """
    Convert string to number.

    Parameters
    ----------
    s : str
        string to convert to number

    Returns
    -------
    s : float
        float value of string

    """
    s = str(s).strip()
    if s[-1] == "M":  # for million values
        return float(s[:-1]) * 10**6
    elif s[-1] == "B":  # for billion values
        return float(s[:-1]) * 10**9
    elif s[-1] == "T":  # for trillion values
        return float(s[:-1]) * 10**12
    elif s[-1] == "%":  # for percentage values
        return float(s[:-1]) / 100
    else:  # if there's no M, B, or %, then we can simply convert to float
        return float(s)


class Yahoo:
    """
    Wrapper for yahoo finance data.

    Class that provides functions that use data from yahoo finance.

    Note:
    ----
    careful of Yahoo api rate limits. it is currently 60 per minute.
    - https://help.yahooinc.com/dsp-api/docs/rate-limits
    - https://github.com/ranaroussi/yfinance/issues/2325

    """

    def __init__(self) -> None:
        pass

    def stock_history(self, tickers: List[str], min_year: int) -> pd.DataFrame:
        """
        Get stock history data for a set of tickers.

        Parameters
        ----------
        tickers : list
            symbols to get data for
        min_year : int
            the minimum year to get data for

        Returns
        -------
        stock_data : DataFrame
            the stock history
               - ticker
               - date
               - last price

        """
        stock_data = yf.download(
            tickers,
            start=datetime(min_year, 1, 1),
            end=datetime(2100, 1, 1),
            actions=True,  # get dividends and stock splits
            timeout=30,  # noticed error with shorter timeout
        )
        stock_data = self._clean_index(clean_df=stock_data, lvl=0, tickers=tickers)
        stock_data.index = stock_data.index.rename("date")
        stock_data.columns = stock_data.columns.rename("measure", level=0)
        stock_data.columns = stock_data.columns.rename("ticker", level=1)

        stock_data = stock_data.stack(level="ticker", future_stack=True)
        stock_data.index = stock_data.index.swaplevel("date", "ticker")
        stock_data = stock_data.sort_index(axis=0, level="ticker")
        stock_data = stock_data.reset_index()
        cols = ["ticker", "date", "close", "stock_splits"]
        stock_data = stock_data[cols]
        stock_data = stock_data.rename(columns={"close": "last_price"})
        stock_data["date"] = helper.convert_date_to_timezone(
            stock_data["date"], timezone=None
        )

        return stock_data

    def news(self, ticker: str) -> pd.DataFrame:
        """
        Get the news for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for

        Returns
        -------
        news : DataFrame
            provides news articles on ticker

        """
        news = yf.Search(ticker, news_count=5).news
        news = pd.DataFrame(
            [
                {
                    "date": datetime.fromtimestamp(story.get("providerPublishTime")),
                    "title": story.get("title"),
                    "url": story.get("link"),
                    "summary": story.get("publisher"),
                }
                for story in news
            ]
        )

        return news

    def info(self, ticker: str) -> pd.DataFrame:
        """
        Get the info for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for

        Returns
        -------
        info : DataFrame
            provides info on ticker

        """
        yf_ticker = yf.Ticker(ticker)
        info = pd.DataFrame([yf_ticker.info])
        info = info.T
        info = info.rename(columns={0: "value"})

        return info

    def earnings_calendar(self, ticker: str, limit: int = 6) -> pd.DataFrame:
        """
        Get the earnings calendar for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for
        limit : int (default=6)
            number of earnings to return

        Returns
        -------
        earnings_calendar : DataFrame
            provides earnings calendar on ticker

        """
        earnings_calendar = yf.Ticker(ticker).get_earnings_dates()
        earnings_calendar = earnings_calendar.head(limit)
        return earnings_calendar

    def insider_transactions(self, ticker: str) -> pd.DataFrame:
        """
        Get the insider transactions for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for

        Returns
        -------
        insider_transactions : DataFrame
            provides insider transactions on ticker, newest first
               - date
               - insider
               - position
               - transaction
               - shares
               - value

        """
        columns = ["date", "insider", "position", "transaction", "shares", "value"]
        insider = yf.Ticker(ticker).insider_transactions
        if insider is None or insider.empty:
            return pd.DataFrame(columns=columns)
        insider = insider.rename(
            columns={
                "Start Date": "date",
                "Insider": "insider",
                "Position": "position",
                "Text": "transaction",
                "Shares": "shares",
                "Value": "value",
            }
        )
        # the text is empty for some transactions such as gifts and awards
        insider["transaction"] = insider["transaction"].where(
            insider["transaction"].astype(str).str.strip() != "",
            insider.get("Transaction"),
        )
        insider["date"] = pd.to_datetime(insider["date"])
        return insider[columns].sort_values("date", ascending=False)

    def fast_info(self, ticker: str) -> Dict[str, Any]:
        """
        Get the info for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for

        Returns
        -------
        fast_info : dict
            provides dictionary of info on ticker

        """
        fast_info = yf.Ticker(ticker).fast_info

        return fast_info

    def quote(self, ticker: str) -> pd.DataFrame:
        """
        Get the quote for ticker.

        Parameters
        ----------
        ticker : str
            symbol to get data for

        Returns
        -------
        quote : DataFrame
            provides quote on ticker

        """
        d = yf.Ticker(ticker).fast_info
        keys = list(d.keys())
        values = list(d.values())

        # Create a DataFrame from these lists
        quote = pd.DataFrame({"Keys": keys, "Values": values})
        quote = quote.set_index("Keys")

        return quote

    def most_active(self, count: int = 25) -> pd.DataFrame:
        """
        Provide a dataframe of the most active stocks for the most recent trading day.

        Parameters
        ----------
        count : int (default=25)
            number of most active stocks to return

        Returns
        -------
        most_active : DataFrame
        DataFrame of most active stocks

        """
        min_count = 0
        max_count = 101
        if count <= min_count or count >= max_count:
            logger.warning(
                f"Count should be between 1 and 100 and the count was {count}"
            )

        url = f"https://finance.yahoo.com/markets/stocks/most-active?count={count}"

        response = requests.get(url, headers=_get_header(), timeout=10)
        most_active = pd.read_html(StringIO(response.text))[0]

        # lower and use underscores for column names
        most_active.columns = (
            most_active.columns.str.lower()
            .str.replace(".", "", regex=False)
            .str.replace("(", "", regex=False)
            .str.replace(")", "", regex=False)
            .str.replace(" ", "_", regex=False)
            .str.replace("_/_", "/", regex=False)
        )
        cols_keep = [
            "symbol",
            "name",
            "price",
            "change",
            "change_%",
            "volume",
            "avg_vol_3m",
            "market_cap",
        ]
        most_active = most_active[cols_keep]

        # update columns
        most_active["price"] = most_active["price"].str.extract(r"^([\d.]+)")
        for var in ["price", "change_%", "volume", "avg_vol_3m", "market_cap"]:
            most_active[var] = most_active[var].apply(_convert_to_number)

        most_active["vol_delta"] = most_active["volume"] / most_active["avg_vol_3m"]
        most_active["vol_price"] = most_active["volume"] * most_active["price"]
        most_active = most_active.sort_values("vol_price", ascending=False)

        return most_active

    def get_change_percent(self, ticker: str, days: int = 365) -> float:
        """
        Get the percentage change of a stock over a given number of days.

        Parameters
        ----------
        ticker : str
            the ticker symbol of the stock
        days : int (default=365)
            the number of days to go back in time

        Returns
        -------
        change_percent : float
            the percentage change of the stock over the given number of days, NaN
            when the price on the start date is missing

        """
        # fixing the date to the last valid stock date
        end_date = helper.most_recent_stock_date()
        # yfinance is exclusive of end date so add 1 day
        # https://github.com/ranaroussi/yfinance/wiki/Ticker#history
        end_date = end_date + timedelta(days=1)
        start_date = end_date - timedelta(days=days + 1)
        start_date = helper.check_stock_dates(start_date, fix=True)["fix_tx_df"][
            "date"
        ][0]
        end_date_str = end_date.strftime("%Y-%m-%d")
        start_date_str = start_date.strftime("%Y-%m-%d")

        data = yf.download(ticker, start=start_date_str, end=end_date_str)

        # yahoo can be missing days, which would compare the wrong prices
        close = data["Close"].dropna()
        if close.empty or close.index[0].strftime("%Y-%m-%d") != start_date_str:
            logger.warning(
                f"{ticker} is missing a price on {start_date_str}, percent change is "
                "not calculated"
            )
            return float("nan")
        if len(close) == 1:
            logger.warning(
                f"{ticker} is missing prices after {start_date_str}, percent change is "
                "not calculated"
            )
            return float("nan")

        # Extract the close price from the start and the most recent price
        start_price = close.iloc[0]
        end_price = close.iloc[-1]

        # Calculate the change percentage and make float
        change_percent = (end_price - start_price) / start_price
        change_percent = change_percent.iloc[0]

        return change_percent

    def get_sma(self, ticker: str, days: int = 365) -> float:
        """
        Get the percentage change of a stock over a given number of days.

        Parameters
        ----------
        ticker : str
            the ticker symbol of the stock
        days : int (default=365)
            the number of days to go back in time

        Returns
        -------
        sma : float
            the simple moving average

        """
        end_date = datetime.today().strftime("%Y-%m-%d")
        start_date = (datetime.today() - timedelta(days=days)).strftime("%Y-%m-%d")

        data = yf.download(ticker, start=start_date, end=end_date)

        # Calculate the SMA using the rolling method
        sma = data["Close"].mean()

        return sma

    def _clean_index(
        self, clean_df: pd.DataFrame, lvl: int, tickers: List[str]
    ) -> pd.DataFrame:
        """
        Clean the index of DataFrame.

        Parameters
        ----------
        clean_df : DataFrame
            the dataframe on which to clean
        lvl : int
            the level of index to clean
        tickers : list (optional)
            when only using 1 ticker that ticker needs to be passed to create a
            multiIndex column

        Returns
        -------
        clean_df : DataFrame
            a clean DataFrame

        """
        if not isinstance(clean_df.columns, pd.MultiIndex):
            clean_df.columns = pd.MultiIndex.from_product([clean_df.columns, tickers])

        idx = clean_df.columns.levels[lvl]
        idx = (
            idx.str.lower()
            .str.replace(".", "", regex=False)
            .str.replace("(", "", regex=False)
            .str.replace(")", "", regex=False)
            .str.replace(" ", "_", regex=False)
            .str.replace("_/_", "/", regex=False)
        )
        clean_df.columns = clean_df.columns.set_levels(idx, level=lvl)

        return clean_df


class KBB:
    """
    Wrapper for kelley blue book.

    Class that provides functions that use data from kelley blue book.
    https://www.kbb.com/
    """

    def __init__(self) -> None:
        self.value: Optional[int] = None

    def get_value(
        self,
        params: Dict[str, Any],
        proxy: Optional[str] = None,
        scraper: str = "selenium",
    ) -> Union[float, None]:
        """
        Get the value for car.

        supported intents are 'trade-in-sell', 'buy-new', and 'buy-used'

        Parameters
        ----------
        params : dict
            dictionary of car parameters
        proxy : str, optional
            proxy to use for requests
        scraper : str, optional
            how to fetch the page: 'selenium' (default) opens the page in a
            browser using the chatbot scraper, 'requests' uses a plain http request
            which kbb currently blocks

        Returns
        -------
        value : float
            value of car

        """
        value = None
        headers = {
            "authority": "www.kbb.com",
            "accept": "*/*",
            "accept-language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
            "content-type": "application/json",
            "origin": "https://www.kbb.com",
            "referer": "https://www.kbb.com/",
            "sec-ch-ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',  # noqa: E501
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",  # noqa: E501
        }

        # creating the url
        base_keys = ["make", "model", "year", "style"]
        options = {key: value for key, value in params.items() if key not in base_keys}
        url = (
            f"https://www.kbb.com/"
            f"{params['make']}/"
            f"{params['model']}/"
            f"{params['year']}/"
            f"{params['style']}/"
            f"?{urlencode(options)}"
        )

        # set the proxy
        proxies = None
        if proxy:
            proxies = {"http": proxy, "https": proxy}

        # set the cookies
        cookies = None
        if params.get("zipcd"):
            cookies = {
                "x-coxauto-aka-data": f"US|VA|{params.get('zipcd')}|VA|||0|0|800|1280|Windows NT|Chrome"  # noqa: E501
            }

        # get the page
        if scraper == "selenium":
            # imported here so selenium is only loaded when needed
            from folioflex.chatbot import scraper as ffx_scraper  # noqa: PLC0415

            if cookies:
                logger.warning("zipcd cookie is not applied when using selenium")
            soup, _ = ffx_scraper.scrape_selenium(url, proxy=proxy)
            page_text = str(soup)
        elif scraper == "requests":
            response = requests.get(
                url, headers=headers, proxies=proxies, cookies=cookies
            )
            if response.status_code != 200:
                logger.warning(
                    f"kbb returned status {response.status_code}, try "
                    f"scraper='selenium'"
                )
            page_text = response.text
        else:
            logger.warning("Only 'selenium' and 'requests' scrapers are supported")
            return None

        # get the value from the pricing range (current kbb layout), uses midpoint
        range_low = re.search(
            r'data-automation="ymmt-pricing-range-low">\$([\d,]+)<', page_text
        )
        range_high = re.search(
            r'data-automation="ymmt-pricing-range-high">\$([\d,]+)<', page_text
        )
        if range_low and range_high:
            low = int(range_low.group(1).replace(",", ""))
            high = int(range_high.group(1).replace(",", ""))
            value = round((low + high) / 2)
            logger.debug(f"url: {url}")
            logger.debug(f"value range: {low} - {high}, using midpoint {value}")
            self.value = value
            return value

        # fallback to the legacy kbb layout
        if params["intent"] == "trade-in-sell":
            match = re.search(r',"value":(\d+)', page_text)
        elif params["intent"] == "buy-new" or params["intent"] == "buy-used":
            match = re.search(r'"price":(\d+)', page_text)
        else:
            logger.warning(
                "Only 'trade-in-sell', 'buy-new', and 'buy-used' intents are supported"
            )
            return None
        if match:
            value = int(match.group(1))
            logger.debug(f"url: {url}")
            logger.debug(f"Trade-in value: {value}")
        else:
            logger.warning(
                f"value not found try different parameters and check url: {url}"
            )
        self.value = value

        return value


class Zillow:
    """
    Wrapper for Zillow data.

    To get this data you will need a RapidAPI key.

    You can sign up for a free key here: https://rapidapi.com
    The api provider is: real-time-real-estate-data

    """

    def __init__(self) -> None:
        self.value: Optional[int] = None

    def get_value(self, params: Dict[str, Any]) -> Union[float, None]:
        """
        Get the zestimate of a home.

        Parameters
        ----------
        params : dict
            dictionary of home parameters

        Returns
        -------
        value : float
            zestimate of home

        """
        value = None
        # get api
        if config_helper.RAPIDAPI_API is None:
            logger.warning(
                "No RapidAPI key found you can sign up free here https://rapidapi.com"
            )
            return None

        # querying the api
        url = (
            "https://real-time-real-estate-data.p.rapidapi.com/property-details-address"
        )
        querystring = {
            "address": f"{params['street']} {params['city']} {params['zipcd']}"
        }
        headers = {
            "x-rapidapi-key": config_helper.RAPIDAPI_API,
            "x-rapidapi-host": "real-time-real-estate-data.p.rapidapi.com",
        }

        # retry logic with exponential backoff
        response = None
        for attempt in range(3):
            try:
                response = requests.get(
                    url, headers=headers, params=querystring, timeout=15
                )
                if response.status_code == 200:
                    break
                elif response.status_code == 429:  # rate limited
                    sleep(2**attempt)
                else:
                    logger.warning(
                        f"Attempt {attempt + 1}: status {response.status_code}"
                    )
                    break  # don't retry on 4xx errors other than 429
            except requests.exceptions.Timeout:
                logger.warning(f"Attempt {attempt + 1} timed out, retrying...")
                sleep(2**attempt)
            except requests.exceptions.RequestException as e:
                logger.warning(f"Request error: {e}")
                break

        # log the responses
        if response is None:
            logger.warning("No response was received for the home value")
        elif response.status_code == 200:
            data = response.json().get("data", {})
            value = data.get("zestimate")

            if value:
                value = float(value)
                logger.debug(f"address: {querystring['address']}")
                logger.debug(f"home value: ${value:,}")
        else:
            logger.warning(f"Error: {response.status_code} - {response.text}")

        self.value = value

        return value
