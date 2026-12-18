"""Sector dashboard."""

import threading
import time
import warnings
from typing import Callable

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import pandas as pd
import plotly.graph_objs as go
import yfinance as yf
from dash import Input, Output, callback, ctx, dcc, html

from folioflex.portfolio import heatmap
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/sectors", title="folioflex - Sectors", order=1)

# sector etfs and the benchmark
SECTORS = {
    "XLK": "Technology",
    "XLV": "Health Care",
    "XLF": "Financials",
    "XLY": "Consumer Discretionary",
    "XLP": "Consumer Staples",
    "XLI": "Industrials",
    "XLB": "Materials",
    "XLU": "Utilities",
    "RWR": "Real Estate",
    "IYT": "Transportation",
}
BENCHMARK = "SPY"
BENCHMARK_NAME = "S&P 500"

PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y"]
DEFAULT_PERIOD = "1Y"

# seconds to reuse fetched data: prices are daily closes, the heatmap is intraday
PRICES_TTL = 60 * 60
HEATMAP_TTL = 15 * 60

COLORS = [
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#bcbd22",
    "#17becf",
    "#7f7f7f",
]
SECTOR_COLORS = dict(zip(SECTORS, COLORS, strict=True))
POSITIVE_COLOR = "#2e7d32"
NEGATIVE_COLOR = "#c62828"
BENCHMARK_COLOR = "#212529"

#    ____           _
#   / ___|__ _  ___| |__   ___
#  | |   / _` |/ __| '_ \ / _ \
#  | |__| (_| | (__| | | |  __/
#   \____\__,_|\___|_| |_|\___|

_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: float, fetch: Callable[[], object], refresh: bool = False):
    """Return a cached value, fetching it when missing, expired, or refreshed."""
    with _cache_lock:
        hit = _cache.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < ttl:
        return hit[1]
    value = fetch()
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
    return value


def _fetch_prices() -> pd.DataFrame:
    """Fetch 5 years of daily closes for the sectors and benchmark."""
    logger.info("fetching sector prices")
    tickers = [*SECTORS, BENCHMARK]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        data = yf.download(tickers, period="5y", progress=False, timeout=30)
    prices = data["Close"][tickers].dropna(how="all")
    prices.index = pd.to_datetime(prices.index).tz_localize(None)
    return prices


def get_sector_prices(refresh: bool = False) -> pd.DataFrame:
    """Get the sector prices, cached for PRICES_TTL seconds."""
    return _cached("sector_prices", PRICES_TTL, _fetch_prices, refresh=refresh)


def get_market_heatmap(refresh: bool = False) -> go.Figure:
    """Get the market heatmap, cached for HEATMAP_TTL seconds."""
    return _cached("heatmap", HEATMAP_TTL, heatmap.get_heatmap, refresh=refresh)


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def get_period_returns(prices: pd.DataFrame, period: str) -> pd.DataFrame:
    """
    Get the cumulative returns of each ticker over a period.

    Parameters
    ----------
    prices : DataFrame
        daily closes with a date index and a column per ticker
    period : str
        one of PERIODS

    Returns
    -------
    returns : DataFrame
        cumulative return in percent since the start of the period

    """
    end = prices.index.max()
    if period == "YTD":
        start = pd.Timestamp(year=end.year, month=1, day=1)
    else:
        amount, unit = int(period[:-1]), period[-1]
        offset = pd.DateOffset(months=amount) if unit == "M" else None
        offset = offset or pd.DateOffset(years=amount)
        start = end - offset
    window = prices[prices.index >= start]
    return (window / window.bfill().iloc[0] - 1) * 100


def _label(ticker: str) -> str:
    """Get the display label for a ticker."""
    return f"{SECTORS.get(ticker, BENCHMARK_NAME)} ({ticker})"


def create_trend_figure(returns: pd.DataFrame) -> go.Figure:
    """Create the cumulative return line chart, legend ordered by return."""
    fig = go.Figure()
    for ticker in returns.iloc[-1].sort_values(ascending=False).index:
        is_benchmark = ticker == BENCHMARK
        fig.add_trace(
            go.Scatter(
                x=returns.index,
                y=returns[ticker],
                name=_label(ticker),
                mode="lines",
                line={
                    "color": BENCHMARK_COLOR if is_benchmark else SECTOR_COLORS[ticker],
                    "width": 3 if is_benchmark else 1.75,
                    "dash": "dash" if is_benchmark else "solid",
                },
                hovertemplate="%{y:.1f}%",
            )
        )
    fig.add_hline(y=0, line={"color": "#adb5bd", "width": 1})
    fig.update_layout(
        hovermode="x unified",
        yaxis={"ticksuffix": "%", "title": "Cumulative return"},
        xaxis={"title": None},
        legend={"title": None},
        margin={"l": 60, "r": 20, "t": 20, "b": 40},
        height=480,
        template="plotly_white",
        uirevision="sector-trend",
    )
    return fig


def create_ranking_figure(returns: pd.DataFrame) -> go.Figure:
    """Create a ranked bar chart of the period return of each ticker."""
    final = returns.iloc[-1].sort_values()
    colors = [
        BENCHMARK_COLOR
        if ticker == BENCHMARK
        else (POSITIVE_COLOR if value >= 0 else NEGATIVE_COLOR)
        for ticker, value in final.items()
    ]
    fig = go.Figure(
        go.Bar(
            x=final.values,
            y=[SECTORS.get(t, BENCHMARK_NAME) for t in final.index],
            orientation="h",
            marker_color=colors,
            text=[f"{v:+.1f}%" for v in final.values],
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y}: %{x:.1f}%<extra></extra>",
        )
    )
    # pad the axis so the outside labels fit inside the plot area
    low, high = min(final.min(), 0), max(final.max(), 0)
    pad = (high - low) * 0.2
    fig.add_vline(
        x=final[BENCHMARK],
        line={"color": "#adb5bd", "width": 1, "dash": "dash"},
        layer="below",
    )
    fig.update_layout(
        xaxis={
            "ticksuffix": "%",
            "range": [low - pad if low < 0 else 0, high + pad],
            "zeroline": True,
            "zerolinecolor": "#adb5bd",
        },
        yaxis={"ticksuffix": "  "},
        margin={"l": 10, "r": 20, "t": 20, "b": 40},
        height=480,
        template="plotly_white",
        showlegend=False,
    )
    return fig


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def _card_header(title: str, refresh_id: str, subtitle_id: str) -> dbc.CardHeader:
    """Create a card header with a title, subtitle, and refresh button."""
    return dbc.CardHeader(
        dbc.Row(
            [
                dbc.Col(
                    [
                        html.H4(title, className="mb-0"),
                        html.Small(id=subtitle_id, className="text-muted"),
                    ]
                ),
                dbc.Col(
                    dbc.Button(
                        "Refresh",
                        id=refresh_id,
                        size="sm",
                        color="secondary",
                        outline=True,
                    ),
                    width="auto",
                ),
            ],
            align="center",
        )
    )


def _loading(graph_id: str) -> dcc.Loading:
    """Wrap a graph with a skeleton loader."""
    return dcc.Loading(
        dcc.Graph(id=graph_id, config={"displaylogo": False}),
        custom_spinner=dmc.Skeleton(visible=True, h=480, w="100%"),
    )


def layout():
    """Sectors layout."""
    return dbc.Container(
        [
            html.H2("Sector Analysis Dashboard", className="text-center my-4"),
            # sector performance
            dbc.Card(
                [
                    _card_header(
                        "Sector Performance", "sector-refresh", "sector-subtitle"
                    ),
                    dbc.CardBody(
                        [
                            dmc.SegmentedControl(
                                id="sector-period",
                                data=PERIODS,
                                value=DEFAULT_PERIOD,
                                className="mb-3",
                            ),
                            dbc.Row(
                                [
                                    dbc.Col(_loading("sector-trend-graph"), lg=8),
                                    dbc.Col(_loading("sector-ranking-graph"), lg=4),
                                ]
                            ),
                        ]
                    ),
                ],
                className="mb-4",
            ),
            # market heatmap
            dbc.Card(
                [
                    _card_header(
                        "Market Heatmap", "heatmap-refresh", "heatmap-subtitle"
                    ),
                    dbc.CardBody(_loading("heatmap-graph")),
                ],
                className="mb-4",
            ),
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
        Output("sector-trend-graph", "figure"),
        Output("sector-ranking-graph", "figure"),
        Output("sector-subtitle", "children"),
    ],
    [Input("sector-period", "value"), Input("sector-refresh", "n_clicks")],
)
def update_sector_graphs(period, _refresh_clicks):
    """Update the sector graphs for the selected period."""
    refresh = ctx.triggered_id == "sector-refresh"
    try:
        prices = get_sector_prices(refresh=refresh)
    except Exception as e:
        logger.error(f"error fetching sector prices: {e}")
        return go.Figure(), go.Figure(), "Could not load sector prices."

    returns = get_period_returns(prices, period)
    start, end = returns.index.min(), returns.index.max()
    subtitle = f"Return since {start:%Y-%m-%d} · prices as of {end:%Y-%m-%d}"

    return create_trend_figure(returns), create_ranking_figure(returns), subtitle


@callback(
    [Output("heatmap-graph", "figure"), Output("heatmap-subtitle", "children")],
    Input("heatmap-refresh", "n_clicks"),
)
def update_heatmap(_refresh_clicks):
    """Update the market heatmap."""
    refresh = ctx.triggered_id == "heatmap-refresh"
    try:
        fig = get_market_heatmap(refresh=refresh)
    except Exception as e:
        logger.error(f"error fetching heatmap: {e}")
        return go.Figure(), "Could not load the heatmap."

    fig.update_layout(margin={"l": 10, "r": 10, "t": 10, "b": 10}, height=600)
    return fig, "S&P 500 daily return by sector, sized by market cap"
