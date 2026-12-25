"""Stocks dashboard."""

import warnings
from typing import Callable, Optional

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import numpy as np
import pandas as pd
import plotly.graph_objs as go
import yfinance as yf
from dash import Input, Output, callback, dcc, html
from plotly.subplots import make_subplots

from folioflex.dashboard.components import ui
from folioflex.dashboard.utils import cache
from folioflex.portfolio import wrappers
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/", title="folioflex", name="Stocks", order=0)

DEFAULT_TICKER = "SPY"

PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "5Y", "Max"]
DEFAULT_PERIOD = "1Y"

# seconds to reuse fetched data
TICKER_TTL = 10 * 60
MOVERS_TTL = 5 * 60

#    ____           _
#   / ___|__ _  ___| |__   ___
#  | |   / _` |/ __| '_ \ / _ \
#  | |__| (_| | (__| | | |  __/
#   \____\__,_|\___|_| |_|\___|


def get_info(ticker: str) -> dict:
    """Get the yahoo info of a ticker, empty if the ticker isn't found."""

    def fetch():
        try:
            info = yf.Ticker(ticker).info or {}
        except Exception as e:
            logger.warning(f"could not get info for {ticker}: {e}")
            info = {}
        # yahoo returns a stub without a price for unknown tickers
        has_price = info.get("regularMarketPrice") or info.get("currentPrice")
        return info if has_price else {}

    return cache.cached(("stocks", "info", ticker), TICKER_TTL, fetch)


def get_history(ticker: str) -> pd.DataFrame:
    """Get the full daily price history of a ticker."""

    def fetch():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            history = yf.Ticker(ticker).history(period="max", auto_adjust=True)
        history.index = pd.to_datetime(history.index).tz_localize(None)
        return history[["Close", "Volume"]]

    return cache.cached(("stocks", "history", ticker), TICKER_TTL, fetch)


def _safe(fetch: Callable[[], pd.DataFrame], label: str) -> Optional[pd.DataFrame]:
    """Run a fetch, returning None if the source fails."""
    try:
        return fetch()
    except Exception as e:
        logger.warning(f"could not get {label}: {e}")
        return None


def get_news(ticker: str) -> Optional[pd.DataFrame]:
    """Get the latest news of a ticker."""
    return cache.cached(
        ("stocks", "news", ticker),
        TICKER_TTL,
        lambda: _safe(lambda: wrappers.Yahoo().news(ticker), "news"),
    )


def get_earnings(ticker: str) -> Optional[pd.DataFrame]:
    """Get the earnings dates of a ticker."""
    return cache.cached(
        ("stocks", "earnings", ticker),
        TICKER_TTL,
        lambda: _safe(
            lambda: wrappers.Yahoo().earnings_calendar(ticker, limit=12), "earnings"
        ),
    )


def get_insiders(ticker: str) -> Optional[pd.DataFrame]:
    """Get the insider transactions of a ticker."""
    return cache.cached(
        ("stocks", "insiders", ticker),
        TICKER_TTL,
        lambda: _safe(
            lambda: wrappers.Yahoo().insider_transactions(ticker), "insiders"
        ),
    )


def get_movers() -> Optional[pd.DataFrame]:
    """Get the most active stocks."""
    return cache.cached(
        ("stocks", "movers"),
        MOVERS_TTL,
        lambda: _safe(lambda: wrappers.Yahoo().most_active(count=25), "most active"),
    )


#   _____                          _
#  |  ___|__  _ __ _ __ ___   __ _| |_
#  | |_ / _ \| '__| '_ ` _ \ / _` | __|
#  |  _| (_) | |  | | | | | | (_| | |_
#  |_|  \___/|_|  |_| |_| |_|\__,_|\__|


def _compact(value: Optional[float], prefix: str = "") -> str:
    """Format a large number, e.g. $3.31T."""
    if value is None or pd.isna(value):
        return "n/a"
    for size, suffix in [(1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")]:
        if abs(value) >= size:
            return f"{prefix}{value / size:,.2f}{suffix}"
    return f"{prefix}{value:,.0f}"


def _num(value: Optional[float], fmt: str = ",.2f", prefix: str = "", suffix: str = ""):
    """Format a number, n/a if missing."""
    if value is None or pd.isna(value):
        return "n/a"
    return f"{prefix}{value:{fmt}}{suffix}"


def key_stats(info: dict) -> list[tuple[str, str]]:
    """Get the labelled key statistics of a ticker."""
    price = info.get("regularMarketPrice") or info.get("currentPrice")
    target = info.get("targetMeanPrice")
    upside = f" ({target / price - 1:+.0%})" if target and price else ""
    is_fund = info.get("quoteType") in ("ETF", "MUTUALFUND")
    # yahoo gives dividendYield in percent
    dividend_yield = info.get("dividendYield")

    stats = [
        (
            "Net assets" if is_fund else "Market cap",
            _compact(
                info.get("totalAssets") if is_fund else info.get("marketCap"), "$"
            ),
        ),
        ("P/E (TTM)", _num(info.get("trailingPE"))),
        ("Forward P/E", _num(info.get("forwardPE"))),
        ("EPS (TTM)", _num(info.get("trailingEps"), prefix="$")),
        ("Dividend yield", _num(dividend_yield, suffix="%")),
        ("Beta", _num(info.get("beta") or info.get("beta3Year"))),
        (
            "52-week range",
            (
                f"{_num(info.get('fiftyTwoWeekLow'), prefix='$')} to "
                f"{_num(info.get('fiftyTwoWeekHigh'), prefix='$')}"
            ),
        ),
        ("Volume (avg)", _compact(info.get("averageVolume"))),
    ]
    if not is_fund:
        stats += [
            ("Analyst target", _num(target, prefix="$") + upside),
            (
                "Recommendation",
                str(info.get("recommendationKey", "n/a")).replace("_", " ").title(),
            ),
            ("Profit margin", _num(info.get("profitMargins"), ".1%")),
            ("Revenue growth", _num(info.get("revenueGrowth"), "+.1%")),
        ]
    else:
        stats += [
            ("Expense ratio", _num(info.get("netExpenseRatio"), suffix="%")),
            ("YTD return", _num(info.get("ytdReturn"), "+.2f", suffix="%")),
        ]
    return stats


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def period_start(period: str, end: pd.Timestamp) -> Optional[pd.Timestamp]:
    """Get the start date of a period ending on the end date, None for all."""
    if period == "Max":
        return None
    if period == "YTD":
        return pd.Timestamp(year=end.year, month=1, day=1)
    amount, unit = int(period[:-1]), period[-1]
    offset = (
        pd.DateOffset(months=amount) if unit == "M" else pd.DateOffset(years=amount)
    )
    return end - offset


def create_price_figure(history: pd.DataFrame, period: str) -> go.Figure:
    """Create the price chart with moving averages and volume for a period."""
    close = history["Close"]
    sma = {days: close.rolling(days).mean() for days in (50, 200)}
    start = period_start(period, history.index.max())
    window = history.index >= start if start is not None else slice(None)
    history = history[window]
    close = close[window]

    change = close.iloc[-1] / close.iloc[0] - 1
    color = ui.POSITIVE_COLOR if change >= 0 else ui.NEGATIVE_COLOR

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.8, 0.2], vertical_spacing=0.03
    )
    fig.add_trace(
        go.Scatter(
            x=close.index,
            y=close,
            name="Price",
            line={"color": color, "width": 2},
            fill="tozeroy",
            fillcolor=f"rgba({_rgb(color)}, 0.08)",
            hovertemplate="$%{y:,.2f}",
        ),
        row=1,
        col=1,
    )
    for days, dash_style in [(50, "dot"), (200, "dash")]:
        fig.add_trace(
            go.Scatter(
                x=close.index,
                y=sma[days][window],
                name=f"{days}-day avg",
                line={"color": ui.GRID_COLOR, "width": 1.25, "dash": dash_style},
                hovertemplate="$%{y:,.2f}",
            ),
            row=1,
            col=1,
        )
    fig.add_trace(
        go.Bar(
            x=history.index,
            y=history["Volume"],
            name="Volume",
            marker_color=ui.MUTED_COLOR,
            showlegend=False,
            hovertemplate="%{y:,.0f}",
        ),
        row=2,
        col=1,
    )
    # zoom the price axis to the data rather than to zero
    shown = pd.concat([close, sma[50][window], sma[200][window]])
    low, high = shown.min(), shown.max()
    pad = (high - low) * 0.08 or high * 0.02
    fig.update_yaxes(tickprefix="$", range=[low - pad, high + pad], row=1, col=1)
    fig.update_yaxes(showticklabels=False, row=2, col=1)
    fig.update_layout(
        template="plotly_white",
        height=440,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        hovermode="x unified",
        legend={"orientation": "h", "y": 1.08, "x": 0},
        uirevision="stock-price",
    )
    return fig


def _rgb(hex_color: str) -> str:
    """Convert a hex color to an r, g, b string."""
    hex_color = hex_color.lstrip("#")
    return ", ".join(str(int(hex_color[i : i + 2], 16)) for i in (0, 2, 4))


#   _____     _     _
#  |_   _|_ _| |__ | | ___  ___
#    | |/ _` | '_ \| |/ _ \/ __|
#    | | (_| | |_) | |  __/\__ \
#    |_|\__,_|_.__/|_|\___||___/


def _compact_col(field: str, header: str, prefix: str = "", **kwargs) -> dict:
    """Column definition for a large number shown compactly, e.g. 327M or 3.31T."""
    return {
        **ui.number_col(field, header),
        "minWidth": 80,
        "valueFormatter": {
            "function": (
                f"params.value == null ? '' : '{prefix}' + "
                "d3.format('.3s')(params.value).replace('G', 'B')"
            )
        },
        **kwargs,
    }


MOVER_COLUMNS = [
    ui.text_col("symbol", "Symbol", pinned="left", minWidth=80),
    ui.money_col("price", "Price", decimals=2),
    ui.pct_col("change_%", "Change"),
    ui.number_col("vol_delta", "Rel. vol", ",.1f"),
    _compact_col("market_cap", "Mkt cap", prefix="$"),
    _compact_col("volume", "Volume"),
    _compact_col("avg_vol_3m", "Avg vol (3M)"),
    # the list is ranked by the dollar value traded
    _compact_col("vol_price", "$ volume", prefix="$", sort="desc"),
]

EARNINGS_COLUMNS = [
    ui.text_col("date", "Date", sort="desc"),
    ui.number_col("EPS Estimate", "EPS estimate"),
    ui.number_col("Reported EPS", "Reported EPS"),
    {
        **ui.number_col("Surprise(%)", "Surprise", "+.2f"),
        "cellStyle": ui.sign_style(),
    },
]

INSIDER_COLUMNS = [
    ui.text_col("date", "Date", sort="desc"),
    ui.text_col("insider", "Insider"),
    ui.text_col("position", "Position"),
    ui.text_col("transaction", "Transaction", minWidth=240),
    ui.number_col("shares", "Shares", ",.0f"),
    ui.money_col("value", "Value"),
]


def news_list(news: Optional[pd.DataFrame]):
    """Create a list of news links."""
    if news is None or news.empty:
        return html.Div("No news found.", className="text-muted")
    return dbc.ListGroup(
        [
            dbc.ListGroupItem(
                [
                    html.A(
                        row.title,
                        href=row.url,
                        target="_blank",
                        className="fw-semibold",
                    ),
                    html.Div(
                        f"{row.summary} · {row.date:%b %d, %Y %H:%M}",
                        className="text-muted small",
                    ),
                ]
            )
            for row in news.itertuples()
        ],
        flush=True,
    )


def earnings_table(earnings: Optional[pd.DataFrame]):
    """Create the earnings dates table."""
    if earnings is None or earnings.empty:
        return html.Div("No earnings dates found.", className="text-muted")
    earnings = earnings.reset_index()
    earnings["date"] = pd.to_datetime(earnings.iloc[:, 0]).dt.strftime("%Y-%m-%d")
    return ui.ag_grid("stock-earnings-grid", earnings, EARNINGS_COLUMNS)


def insider_table(insiders: Optional[pd.DataFrame]):
    """Create the insider transactions table."""
    if insiders is None or insiders.empty:
        return html.Div("No insider transactions found.", className="text-muted")
    insiders = insiders.assign(date=insiders["date"].dt.strftime("%Y-%m-%d"))
    return ui.ag_grid(
        "stock-insider-grid", insiders, INSIDER_COLUMNS, page_size=ui.PAGE_SIZE
    )


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def layout():
    """Stocks layout."""
    return dbc.Container(
        [
            dcc.Store(id="stock-ticker", storage_type="session", data=DEFAULT_TICKER),
            html.H2("Stock Analysis Dashboard", className="text-center my-4"),
            dbc.Row(
                [
                    # ticker
                    dbc.Col(
                        [
                            dbc.InputGroup(
                                [
                                    dbc.Input(
                                        id="stock-input",
                                        placeholder="Search a symbol, e.g. AAPL",
                                        type="text",
                                        debounce=True,
                                    ),
                                    dbc.Button("Go", id="stock-go", color="primary"),
                                ],
                                className="mb-3",
                            ),
                            html.Div(id="stock-alert"),
                            ui.skeleton(html.Div(id="stock-header"), height=90),
                            ui.card(
                                "Price",
                                [
                                    dmc.SegmentedControl(
                                        id="stock-period",
                                        data=PERIODS,
                                        value=DEFAULT_PERIOD,
                                        size="xs",
                                        className="mb-2",
                                    ),
                                    ui.skeleton(
                                        dcc.Graph(
                                            id="stock-price",
                                            config={"displaylogo": False},
                                        ),
                                        height=440,
                                    ),
                                ],
                                header_right=html.Small(
                                    id="stock-period-change", className="fw-semibold"
                                ),
                            ),
                            ui.skeleton(html.Div(id="stock-stats"), height=200),
                            dmc.Tabs(
                                [
                                    dmc.TabsList(
                                        [
                                            dmc.TabsTab("News", value="news"),
                                            dmc.TabsTab("Earnings", value="earnings"),
                                            dmc.TabsTab("Insiders", value="insiders"),
                                        ]
                                    ),
                                    dmc.TabsPanel(
                                        ui.skeleton(html.Div(id="stock-news")),
                                        value="news",
                                        pt="md",
                                    ),
                                    dmc.TabsPanel(
                                        ui.skeleton(html.Div(id="stock-earnings")),
                                        value="earnings",
                                        pt="md",
                                    ),
                                    dmc.TabsPanel(
                                        ui.skeleton(html.Div(id="stock-insiders")),
                                        value="insiders",
                                        pt="md",
                                    ),
                                ],
                                id="stock-tabs",
                                value="news",
                                className="mb-4",
                            ),
                        ],
                        lg=8,
                    ),
                    # market movers
                    dbc.Col(
                        ui.card(
                            "Most active",
                            [
                                html.Small(
                                    "Click a row to analyze it.",
                                    className="text-muted d-block mb-2",
                                ),
                                ui.skeleton(html.Div(id="stock-movers")),
                            ],
                        ),
                        lg=4,
                    ),
                ]
            ),
        ],
        fluid=True,
    )


#    ____      _ _ _                _
#   / ___|__ _| | | |__   __ _  ___| | _____
#  | |   / _` | | | '_ \ / _` |/ __| |/ / __|
#  | |__| (_| | | | |_) | (_| | (__|   <\__ \
#   \____\__,_|_|_|_.__/ \__,_|\__|_|\_\___/


@callback(
    Output("stock-movers", "children"),
    Input("stock-movers", "id"),
)
def update_movers(_):
    """Show the most active stocks."""
    movers = get_movers()
    if movers is None or movers.empty:
        return html.Div(
            "Could not load the most active stocks.", className="text-muted"
        )
    return ui.ag_grid(
        "stock-movers-grid",
        movers,
        MOVER_COLUMNS,
        page_size=ui.PAGE_SIZE,
        getRowId="params.data.symbol",
    )


@callback(
    Output("stock-ticker", "data"),
    [Input("stock-input", "value"), Input("stock-go", "n_clicks")],
    prevent_initial_call=True,
)
def search_ticker(value, _go):
    """Set the ticker from the search."""
    ticker = (value or "").strip().upper()
    if not ticker:
        raise dash.exceptions.PreventUpdate
    return ticker


@callback(
    [
        Output("stock-ticker", "data", allow_duplicate=True),
        Output("stock-input", "value"),
    ],
    Input("stock-movers-grid", "cellClicked"),
    prevent_initial_call=True,
)
def pick_mover(cell):
    """Set the ticker from a clicked most active row."""
    if not cell or not cell.get("rowId"):
        raise dash.exceptions.PreventUpdate
    return cell["rowId"], cell["rowId"]


@callback(
    [
        Output("stock-alert", "children"),
        Output("stock-header", "children"),
        Output("stock-stats", "children"),
    ],
    Input("stock-ticker", "data"),
)
def update_header(ticker):
    """Show the name, price, and key statistics of the ticker."""
    ticker = ticker or DEFAULT_TICKER
    info = get_info(ticker)
    if not info:
        alert = dbc.Alert(f"Could not find the symbol '{ticker}'.", color="warning")
        return alert, None, None

    price = info.get("regularMarketPrice") or info.get("currentPrice")
    change = info.get("regularMarketChange") or 0
    change_pct = (info.get("regularMarketChangePercent") or 0) / 100
    subtitle = " · ".join(
        part
        for part in [
            info.get("fullExchangeName") or info.get("exchange"),
            info.get("sector"),
            info.get("industry") or info.get("category"),
        ]
        if part
    )
    header = dbc.Card(
        dbc.CardBody(
            dbc.Row(
                [
                    dbc.Col(
                        [
                            html.H3(
                                [
                                    info.get("longName")
                                    or info.get("shortName")
                                    or ticker,
                                    dbc.Badge(
                                        ticker, color="secondary", className="ms-2 fs-6"
                                    ),
                                ],
                                className="mb-1",
                            ),
                            html.Div(subtitle, className="text-muted small"),
                        ]
                    ),
                    dbc.Col(
                        [
                            html.H3(f"${price:,.2f}", className="mb-0 text-end"),
                            html.Div(
                                ui.colored(
                                    f"{change:+,.2f} ({change_pct:+.2%}) today", change
                                ),
                                className="text-end small",
                            ),
                        ],
                        width="auto",
                    ),
                ],
                align="center",
            )
        ),
        className="mb-4",
    )

    stats = dbc.Row(
        [
            dbc.Col(
                [
                    html.Div(label, className="text-muted small"),
                    html.Div(value, className="fw-semibold"),
                ],
                xs=6,
                md=3,
                className="mb-3",
            )
            for label, value in key_stats(info)
        ]
    )
    summary = info.get("longBusinessSummary")
    about = (
        html.Details(
            [
                html.Summary("About", className="fw-semibold"),
                html.P(summary, className="mt-2 small"),
            ],
            className="mt-2",
        )
        if summary
        else None
    )
    return None, header, ui.card("Key statistics", [stats, about])


@callback(
    [Output("stock-price", "figure"), Output("stock-period-change", "children")],
    [Input("stock-ticker", "data"), Input("stock-period", "value")],
)
def update_price(ticker, period):
    """Show the price chart of the ticker for the period."""
    ticker = ticker or DEFAULT_TICKER
    try:
        history = get_history(ticker)
    except Exception as e:
        logger.warning(f"could not get history for {ticker}: {e}")
        history = pd.DataFrame()
    if history.empty:
        return go.Figure(), ""
    fig = create_price_figure(history, period)
    close = fig.data[0].y
    change = close[-1] / close[0] - 1 if len(close) else np.nan
    label = "all time" if period == "Max" else period
    return fig, ui.colored(f"{change:+.2%} {label}", change)


@callback(
    [
        Output("stock-news", "children"),
        Output("stock-earnings", "children"),
        Output("stock-insiders", "children"),
    ],
    [Input("stock-ticker", "data"), Input("stock-tabs", "value")],
)
def update_tabs(ticker, tab):
    """Show the open tab of the ticker, leaving the others unchanged."""
    ticker = ticker or DEFAULT_TICKER
    outputs = [dash.no_update] * 3
    if tab == "news":
        outputs[0] = news_list(get_news(ticker))
    elif tab == "earnings":
        outputs[1] = earnings_table(get_earnings(ticker))
    else:
        outputs[2] = insider_table(get_insiders(ticker))
    return outputs
