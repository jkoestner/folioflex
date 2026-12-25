"""Ideas dashboard."""

import re
import warnings
from typing import Optional

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import pandas as pd
import plotly.graph_objs as go
import yfinance as yf
from dash import Input, Output, callback, dcc, html
from plotly.subplots import make_subplots

from folioflex.dashboard.components import ui
from folioflex.dashboard.utils import cache
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/ideas", title="folioflex - Ideas", order=3)

DEFAULT_TICKERS = ["SPY", "QQQ", "IWM", "EFA", "EEM", "AGG", "GLD"]
MAX_TICKERS = 20
# yahoo's 10-year treasury yield index, quoted in percent
TREASURY = "^TNX"
# daily closes in a year
YEAR_DAYS = 252

PERIODS = ["1Y", "3Y", "5Y"]
DEFAULT_PERIOD = "3Y"

PRICES_TTL = 60 * 60

#   ____        _
#  |  _ \  __ _| |_ __ _
#  | | | |/ _` | __/ _` |
#  | |_| | (_| | || (_| |
#  |____/ \__,_|\__\__,_|


def clean_tickers(tickers: Optional[list[str]]) -> list[str]:
    """Uppercase, dedupe, and drop anything that can't be a symbol."""
    clean = []
    for ticker in tickers or []:
        symbol = ticker.strip().upper()
        if re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", symbol) and symbol not in clean:
            clean.append(symbol)
    return clean[:MAX_TICKERS]


def get_prices(tickers: list[str]) -> pd.DataFrame:
    """Get 6 years of daily closes for the tickers and the treasury yield."""

    def fetch():
        logger.info(f"fetching prices for {', '.join(tickers)}")
        symbols = [*tickers, TREASURY]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            data = yf.download(
                symbols, period="6y", auto_adjust=True, progress=False, timeout=30
            )
        prices = data["Close"].reindex(columns=symbols)
        prices.index = pd.to_datetime(prices.index).tz_localize(None)
        return prices.dropna(how="all")

    return cache.cached(("ideas", "prices", tuple(sorted(tickers))), PRICES_TTL, fetch)


def get_signals(prices: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    """
    Get the momentum and value signals of each ticker.

    - sma: the price is above the 12-month moving average
    - tmom: the 12-month return beats the 10-year treasury yield

    The allocation puts half in each method, so 0%, 50%, or 100% invested.
    """
    treasury = prices[TREASURY].dropna()
    treasury_yield = treasury.iloc[-1] / 100 if not treasury.empty else float("nan")

    rows = []
    for ticker in tickers:
        close = prices[ticker].dropna()
        if len(close) <= YEAR_DAYS:
            rows.append({"ticker": ticker, "status": "Not enough data"})
            continue
        price = close.iloc[-1]
        moving_average = close.iloc[-YEAR_DAYS:].mean()
        year_return = price / close.iloc[-YEAR_DAYS - 1] - 1
        sma = price > moving_average
        tmom = year_return > treasury_yield
        rows.append(
            {
                "ticker": ticker,
                "price": price,
                "moving_average": moving_average,
                "vs_average": price / moving_average - 1,
                "year_return": year_return,
                "excess_return": year_return - treasury_yield,
                "sma": "✔ Above" if sma else "✘ Below",
                "tmom": "✔ Beats" if tmom else "✘ Trails",
                "allocation": 0.5 * sma + 0.5 * tmom,
                "status": "ok",
            }
        )
    return pd.DataFrame(rows)


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def create_signal_figure(prices: pd.DataFrame, ticker: str, period: str) -> go.Figure:
    """
    Create the signal chart of a ticker.

    The top shows the price against its 12-month moving average and the bottom the
    12-month return against the 10-year treasury yield.
    """
    close = prices[ticker].dropna()
    moving_average = close.rolling(YEAR_DAYS).mean()
    year_return = close.pct_change(YEAR_DAYS) * 100
    treasury = prices[TREASURY].reindex(close.index).ffill()

    start = close.index.max() - pd.DateOffset(years=int(period[:-1]))
    window = close.index >= start

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.6, 0.4],
        vertical_spacing=0.08,
        subplot_titles=["Price vs 12-month average", "12-month return vs 10Y Treasury"],
    )
    fig.add_trace(
        go.Scatter(
            x=close.index[window],
            y=close[window],
            name="Price",
            line={"color": ui.PRIMARY_COLOR, "width": 2},
            hovertemplate="$%{y:,.2f}",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=close.index[window],
            y=moving_average[window],
            name="12-month average",
            line={"color": ui.DARK_COLOR, "width": 1.5, "dash": "dash"},
            hovertemplate="$%{y:,.2f}",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=close.index[window],
            y=year_return[window],
            name="12-month return",
            line={"color": ui.PRIMARY_COLOR, "width": 2},
            hovertemplate="%{y:+.2f}%",
            showlegend=False,
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=close.index[window],
            y=treasury[window],
            name="10Y Treasury",
            line={"color": ui.NEGATIVE_COLOR, "width": 1.5, "dash": "dot"},
            hovertemplate="%{y:.2f}%",
        ),
        row=2,
        col=1,
    )
    fig.update_yaxes(tickprefix="$", row=1, col=1)
    fig.update_yaxes(ticksuffix="%", row=2, col=1)
    fig.update_annotations(font_size=13, x=0, xanchor="left")
    fig.update_layout(
        template="plotly_white",
        height=520,
        margin={"l": 10, "r": 10, "t": 50, "b": 10},
        hovermode="x unified",
        legend={"orientation": "h", "y": 1.1, "x": 1, "xanchor": "right"},
    )
    return fig


#   _____     _     _
#  |_   _|_ _| |__ | | ___
#    | |/ _` | '_ \| |/ _ \
#    | | (_| | |_) | |  __/
#    |_|\__,_|_.__/|_|\___|


def _signal_col(field: str, header: str) -> dict:
    """Column definition for a pass or fail signal."""
    return {
        **ui.text_col(field, header, minWidth=110),
        "cellStyle": {
            "styleConditions": [
                {
                    "condition": "params.value && params.value.startsWith('✔')",
                    "style": {"color": ui.POSITIVE_COLOR},
                },
                {
                    "condition": "params.value && params.value.startsWith('✘')",
                    "style": {"color": ui.NEGATIVE_COLOR},
                },
            ]
        },
    }


SIGNAL_COLUMNS = [
    ui.text_col("ticker", "Ticker", pinned="left", minWidth=90),
    ui.money_col("price", "Price", decimals=2),
    ui.money_col("moving_average", "12M avg", decimals=2),
    ui.pct_col("vs_average", "vs avg"),
    _signal_col("sma", "Trend"),
    ui.pct_col("year_return", "12M return"),
    ui.pct_col("excess_return", "vs Treasury"),
    _signal_col("tmom", "Momentum"),
    {
        **ui.pct_col("allocation", "Invest", signed=False),
        "valueFormatter": {"function": "d3.format('.0%')(params.value)"},
        "cellStyle": {
            "styleConditions": [
                {
                    "condition": "params.value == 1",
                    "style": {"color": ui.POSITIVE_COLOR, "fontWeight": "bold"},
                },
                {"condition": "params.value == 0.5", "style": {"fontWeight": "bold"}},
                {
                    "condition": "params.value == 0",
                    "style": {"color": ui.NEGATIVE_COLOR, "fontWeight": "bold"},
                },
            ]
        },
    },
]


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


EXPLAINER = """
Two rules decide whether to be in the market or in bonds and cash. Put half of
the money behind each rule.

- **Trend:** invested when the price is above its 12-month moving average.
- **Momentum:** invested when the 12-month return beats the 10-year Treasury yield.

**Invest** is the combined allocation: 100% when both rules pass, 50% when one
does, and 0% when neither does.
"""


def layout():
    """Ideas layout."""
    return dbc.Container(
        [
            html.H2("Investment Ideas Dashboard", className="text-center my-4"),
            ui.card(
                "Trend and momentum signals",
                [
                    dcc.Markdown(EXPLAINER, className="small"),
                    dmc.TagsInput(
                        id="ideas-tickers",
                        label="Watchlist",
                        description="Type a symbol and press Enter. Click a row "
                        "to chart it.",
                        value=DEFAULT_TICKERS,
                        clearable=True,
                        splitChars=[",", " "],
                        persistence=True,
                        persistence_type="local",
                        className="mb-3",
                    ),
                    html.Div(id="ideas-treasury", className="small text-muted mb-2"),
                    html.Div(id="ideas-alert"),
                    # in the layout from the start so row clicks can be an input
                    ui.skeleton(
                        ui.ag_grid(
                            "ideas-grid",
                            pd.DataFrame(),
                            SIGNAL_COLUMNS,
                            getRowId="params.data.ticker",
                        ),
                        height=300,
                    ),
                ],
            ),
            ui.card(
                html.Span(id="ideas-chart-title"),
                ui.skeleton(
                    dcc.Graph(id="ideas-chart", config={"displaylogo": False}),
                    height=520,
                ),
                header_right=dmc.SegmentedControl(
                    id="ideas-period", data=PERIODS, value=DEFAULT_PERIOD, size="xs"
                ),
            ),
            dcc.Store(id="ideas-selected"),
        ],
        fluid=True,
    )


#    ____      _ _ _                _
#   / ___|__ _| | | |__   __ _  ___| | _____
#  | |   / _` | | | '_ \ / _` |/ __| |/ / __|
#  | |__| (_| | | | |_) | (_| | (__|   <\__ \
#   \____\__,_|_|_|_.__/ \__,_|\___|_|\_\___/


@callback(
    [
        Output("ideas-alert", "children"),
        Output("ideas-grid", "rowData"),
        Output("ideas-treasury", "children"),
    ],
    Input("ideas-tickers", "value"),
)
def update_signals(tickers):
    """Show the signals of the watchlist."""
    tickers = clean_tickers(tickers)
    if not tickers:
        message = html.Div("Add a symbol to the watchlist.", className="text-muted")
        return message, [], None
    prices = get_prices(tickers)
    signals = get_signals(prices, tickers)

    treasury = prices[TREASURY].dropna()
    treasury_text = (
        f"10-year Treasury yield: {treasury.iloc[-1]:.2f}% "
        f"as of {treasury.index[-1]:%b %d, %Y}"
        if not treasury.empty
        else "10-year Treasury yield unavailable"
    )

    missing = signals.loc[signals["status"] != "ok", "ticker"].tolist()
    alert = (
        dbc.Alert(
            f"No price history for: {', '.join(missing)}",
            color="warning",
            className="py-2",
        )
        if missing
        else None
    )
    ok = signals[signals["status"] == "ok"]
    return alert, ui.grid_rows(ok, SIGNAL_COLUMNS), treasury_text


@callback(
    Output("ideas-selected", "data"),
    [Input("ideas-grid", "cellClicked"), Input("ideas-tickers", "value")],
)
def select_ticker(cell, tickers):
    """Chart the clicked row, or the first ticker of the watchlist."""
    tickers = clean_tickers(tickers)
    if dash.ctx.triggered_id == "ideas-grid" and cell and cell.get("rowId"):
        return cell["rowId"]
    return tickers[0] if tickers else None


@callback(
    [Output("ideas-chart", "figure"), Output("ideas-chart-title", "children")],
    [
        Input("ideas-selected", "data"),
        Input("ideas-period", "value"),
        Input("ideas-tickers", "value"),
    ],
)
def update_chart(ticker, period, tickers):
    """Show the signal chart of the selected ticker."""
    tickers = clean_tickers(tickers)
    if not ticker or ticker not in tickers:
        return go.Figure(), "Signals"
    prices = get_prices(tickers)
    if prices[ticker].dropna().size <= YEAR_DAYS:
        return go.Figure(), f"{ticker}: not enough history"
    return create_signal_figure(prices, ticker, period), f"{ticker} signals"
