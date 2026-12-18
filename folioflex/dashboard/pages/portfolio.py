"""Portfolio dashboard."""

import threading
import time
from typing import Callable, Optional

import dash
import dash_ag_grid as dag
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import numpy as np
import pandas as pd
import plotly.graph_objs as go
from dash import Input, Output, callback, ctx, dcc, html
from flask_login import current_user

from folioflex.portfolio import portfolio as pf
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(
    __name__,
    path="/portfolio",
    redirect_from=["/personal"],
    title="folioflex - Portfolio",
    name="Portfolio",
    order=4,
)

CONFIG_FILE = "config.yml"

PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "All"]
DEFAULT_PERIOD = "1Y"

# seconds to reuse the built portfolios before rebuilding with new prices
MANAGER_TTL = 60 * 60

GRAPH_TYPES = {
    "return_pct": "Return %",
    "return": "Return $",
    "market_value": "Market value",
    "cost": "Cost basis",
}

POSITIVE_COLOR = "#2e7d32"
NEGATIVE_COLOR = "#c62828"
PORTFOLIO_COLOR = "#1f77b4"
BENCHMARK_COLOR = "#212529"

#    ____           _
#   / ___|__ _  ___| |__   ___
#  | |   / _` |/ __| '_ \ / _ \
#  | |__| (_| | (__| | | |  __/
#   \____\__,_|\___|_| |_|\___|
#
# building the portfolios downloads prices and processes every transaction, so the
# manager is built once and every period's results are kept until it is rebuilt.

_cache: dict = {"built_at": None, "manager": None, "results": {}}
# reentrant so a result can be computed while holding the lock, which keeps
# callbacks that fire together from computing the same result twice
_cache_lock = threading.RLock()


def get_manager(refresh: bool = False) -> pf.Manager:
    """Get the shared Manager, building it when missing, expired, or refreshed."""
    with _cache_lock:
        built_at = _cache["built_at"]
        expired = built_at is None or time.monotonic() - built_at > MANAGER_TTL
        if refresh or expired:
            logger.info("building portfolio manager")
            start = time.monotonic()
            _cache["manager"] = pf.Manager(config_path=CONFIG_FILE)
            _cache["results"] = {}
            _cache["built_at"] = time.monotonic()
            logger.info(f"built portfolio manager in {time.monotonic() - start:.1f}s")
            threading.Thread(
                target=_warm_periods, args=(_cache["built_at"],), daemon=True
            ).start()
        return _cache["manager"]


def _warm_periods(built_at: float) -> None:
    """Compute every period in the background so switching periods is instant."""
    # the default first, as the page is usually waiting on it
    periods = [DEFAULT_PERIOD] + [p for p in PERIODS if p != DEFAULT_PERIOD]
    for period in periods:
        # stop if the manager was rebuilt since this warm up started
        if _cache["built_at"] != built_at:
            return
        try:
            get_summary(period)
        except Exception as e:
            logger.warning(f"could not precompute period {period}: {e}")
            return
    logger.info("precomputed all portfolio periods")


def _cached_result(key: tuple, compute: Callable[[], object]):
    """Return a result cached with the current manager, computing it if missing."""
    with _cache_lock:
        if key not in _cache["results"]:
            _cache["results"][key] = compute()
        return _cache["results"][key]


#   ____        _
#  |  _ \  __ _| |_ __ _
#  | | | |/ _` | __/ _` |
#  | |_| | (_| | || (_| |
#  |____/ \__,_|\__\__,_|


def period_to_lookback(period: str, end: pd.Timestamp) -> Optional[int]:
    """
    Convert a period to a lookback in calendar days from the end date.

    Parameters
    ----------
    period : str
        one of PERIODS
    end : Timestamp
        the last date of the data

    Returns
    -------
    lookback : int or None
        the days to look back, None for all history

    """
    if period == "All":
        return None
    if period == "YTD":
        start = pd.Timestamp(year=end.year, month=1, day=1)
    elif period.endswith("M"):
        start = end - pd.DateOffset(months=int(period[:-1]))
    else:
        start = end - pd.DateOffset(years=int(period[:-1]))
    return (end - start).days


def get_portfolio_period(name: str, period: str) -> dict:
    """
    Get the performance and views of a portfolio over a period.

    The transaction history is filtered once and reused for every output.

    Parameters
    ----------
    name : str
        the portfolio key in the config
    period : str
        one of PERIODS

    Returns
    -------
    result : dict
        - performance: performance of each ticker, the portfolio and benchmark
        - views: return, cost, and market value of the portfolio and benchmark
        - transactions: the transactions of the portfolio

    """

    def compute():
        manager = get_manager()
        portfolio = manager.portfolios[manager.portfolio_names.index(name)]
        lookback = period_to_lookback(period, portfolio._max_date)
        tx_hist = portfolio.transactions_history
        if lookback is not None:
            tx_hist = portfolio._filter_lookback(
                lookback=lookback, adjust_vars=True, tx_hist_df=tx_hist
            )
        performance = portfolio.get_performance(tx_hist_df=tx_hist, prettify=False)

        columns = None
        views = {}
        for view in ["return", "cumulative_cost", "market_value"]:
            view_df = portfolio.get_view(view=view, tx_hist_df=tx_hist)
            if columns is None:
                columns = [
                    col
                    for col in view_df.columns
                    if col == "portfolio" or "benchmark" in col
                ]
            views[view] = view_df[columns]

        return {
            "performance": performance,
            "views": views,
            "transactions": portfolio.transactions,
        }

    return _cached_result(("portfolio", name, period), compute)


def get_summary(period: str) -> pd.DataFrame:
    """
    Get the summary of every portfolio over a period.

    Parameters
    ----------
    period : str
        one of PERIODS

    Returns
    -------
    summary : DataFrame
        a row per portfolio with its values and period returns

    """
    manager = get_manager()
    rows = []
    for name, portfolio in zip(
        manager.portfolio_names, manager.portfolios, strict=True
    ):
        performance = get_portfolio_period(name, period)["performance"]
        total = performance.loc["portfolio"]
        benchmarks = performance[performance.index.str.contains("benchmark")]
        benchmark_pct = benchmarks["dwrr_pct"].iloc[0] if len(benchmarks) else np.nan
        rows.append(
            {
                "portfolio": portfolio.name,
                "key": name,
                "market_value": total["market_value"],
                "equity": total["equity"],
                "cash": total["cash"],
                "cost": -total["cumulative_cost"],
                "return": total["return"],
                "unrealized": total["unrealized"],
                "realized": total["realized"],
                "dividends": total["cumulative_dividend"],
                "return_pct": total["dwrr_pct"],
                "benchmark": benchmarks.index[0].split("-", 1)[1]
                if len(benchmarks)
                else None,
                "benchmark_pct": benchmark_pct,
                "excess_pct": total["dwrr_pct"] - benchmark_pct,
                "start": total["lookback_date"],
                "end": total["date"],
            }
        )
    return pd.DataFrame(rows)


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def create_summary_figure(summary: pd.DataFrame) -> go.Figure:
    """Create grouped bars of each portfolio's period return against its benchmark."""
    summary = summary.sort_values("return_pct")
    bars = [
        ("Benchmark", "benchmark_pct", "#ced4da"),
        ("Portfolio", "return_pct", PORTFOLIO_COLOR),
    ]
    fig = go.Figure(
        [
            go.Bar(
                y=summary["portfolio"],
                x=summary[field] * 100,
                name=name,
                orientation="h",
                marker_color=color,
                text=[f"{v:+.1%}" for v in summary[field]],
                textposition="outside",
                cliponaxis=False,
                hovertemplate=f"%{{y}}: %{{x:.2f}}%<extra>{name}</extra>",
            )
            for name, field, color in bars
        ]
    )
    values = pd.concat([summary["return_pct"], summary["benchmark_pct"]]) * 100
    low, high = min(values.min(), 0), max(values.max(), 0)
    pad = (high - low) * 0.2
    fig.update_layout(
        barmode="group",
        xaxis={
            "ticksuffix": "%",
            "range": [low - pad if low < 0 else 0, high + pad],
            "zeroline": True,
            "zerolinecolor": "#adb5bd",
        },
        yaxis={"ticksuffix": "  "},
        legend={"orientation": "h", "y": -0.15, "traceorder": "reversed"},
        margin={"l": 10, "r": 20, "t": 10, "b": 10},
        height=60 + 70 * len(summary),
        template="plotly_white",
    )
    return fig


def create_trend_figure(views: dict, graph_type: str) -> go.Figure:
    """Create the portfolio and benchmark trend for a graph type."""
    cost = -views["cumulative_cost"]
    if graph_type == "return_pct":
        # return over the period relative to the cost basis
        df = (views["return"] / cost.where(cost != 0)) * 100
        suffix, prefix, fmt = "%", "", ".1f"
        title = "Return on cost basis"
    else:
        df = {
            "return": views["return"],
            "cost": cost,
            "market_value": views["market_value"],
        }[graph_type]
        suffix, prefix, fmt = "", "$", ",.0f"
        title = GRAPH_TYPES[graph_type]

    fig = go.Figure()
    for col in df.columns:
        is_benchmark = col != "portfolio"
        label = f"Benchmark ({col.split('-', 1)[1]})" if is_benchmark else "Portfolio"
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df[col],
                name=label,
                mode="lines",
                line={
                    "color": BENCHMARK_COLOR if is_benchmark else PORTFOLIO_COLOR,
                    "width": 1.75 if is_benchmark else 2.5,
                    "dash": "dash" if is_benchmark else "solid",
                },
                hovertemplate=f"{prefix}%{{y:{fmt}}}{suffix}",
            )
        )
    if graph_type in ("return_pct", "return"):
        fig.add_hline(y=0, line={"color": "#adb5bd", "width": 1})
    fig.update_layout(
        hovermode="x unified",
        yaxis={"ticksuffix": suffix, "tickprefix": prefix, "title": title},
        xaxis={"title": None},
        legend={"orientation": "h", "y": 1.08, "x": 0},
        margin={"l": 60, "r": 20, "t": 30, "b": 40},
        height=420,
        template="plotly_white",
        uirevision="portfolio-trend",
    )
    return fig


#   _____     _     _
#  |_   _|_ _| |__ | | ___  ___
#    | |/ _` | '_ \| |/ _ \/ __|
#    | | (_| | |_) | |  __/\__ \
#    |_|\__,_|_.__/|_|\___||___/


def _money(field: str, header: str, decimals: int = 0, signed: bool = False) -> dict:
    """Column definition for a dollar value."""
    sign = "+" if signed else ""
    col = {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {
            "function": f"d3.format('{sign}$,.{decimals}f')(params.value)"
        },
    }
    if signed:
        col["cellStyle"] = _sign_style()
    return col


def _pct(field: str, header: str) -> dict:
    """Column definition for a signed percentage stored as a fraction."""
    return {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {
            "function": ("params.value == null ? '' : d3.format('+.2%')(params.value)")
        },
        "cellStyle": _sign_style(),
    }


def _number(field: str, header: str, fmt: str = ",.2f") -> dict:
    """Column definition for a plain number."""
    return {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {"function": f"d3.format('{fmt}')(params.value)"},
    }


def _sign_style() -> dict:
    """Color positive values green and negative values red."""
    return {
        "styleConditions": [
            {"condition": "params.value > 0", "style": {"color": POSITIVE_COLOR}},
            {"condition": "params.value < 0", "style": {"color": NEGATIVE_COLOR}},
        ]
    }


def _grid(grid_id: str, rows: pd.DataFrame, columns: list, page_size: int = 0):
    """Create a styled AG Grid."""
    options = {"domLayout": "autoHeight", "animateRows": False}
    if page_size:
        options |= {"pagination": True, "paginationPageSize": page_size}
    fields = [col["field"] for col in columns]
    rows = rows[fields].astype(object).where(rows[fields].notna(), None)
    return dag.AgGrid(
        id=grid_id,
        rowData=rows.to_dict("records"),
        columnDefs=columns,
        defaultColDef={
            "sortable": True,
            "filter": True,
            "resizable": True,
            "minWidth": 110,
        },
        columnSize="responsiveSizeToFit",
        dashGridOptions=options,
        style={"height": None},
    )


SUMMARY_COLUMNS = [
    {"field": "portfolio", "headerName": "Portfolio", "pinned": "left"},
    _money("market_value", "Market value"),
    _money("equity", "Equity"),
    _money("cash", "Cash"),
    _money("cost", "Cost basis"),
    _money("return", "Return", signed=True),
    _pct("return_pct", "Return %"),
    _pct("benchmark_pct", "Benchmark %"),
    _pct("excess_pct", "vs Benchmark"),
    _money("unrealized", "Unrealized", signed=True),
    _money("realized", "Realized", signed=True),
    _money("dividends", "Dividends"),
]

HOLDINGS_COLUMNS = [
    {"field": "ticker", "headerName": "Ticker", "pinned": "left"},
    _money("market_value", "Market value"),
    _pct("weight", "Weight"),
    _number("cumulative_units", "Units", ",.2f"),
    _money("average_price", "Avg price", decimals=2),
    _money("last_price", "Last price", decimals=2),
    _money("return", "Return", signed=True),
    _pct("dwrr_pct", "Return %"),
    _pct("dwrr_ann_pct", "Annualized %"),
    _money("unrealized", "Unrealized", signed=True),
    _money("realized", "Realized", signed=True),
    _money("cumulative_dividend", "Dividends"),
]

TRANSACTION_COLUMNS = [
    {"field": "date", "headerName": "Date", "sort": "desc"},
    {"field": "ticker", "headerName": "Ticker"},
    {"field": "type", "headerName": "Type"},
    _number("units", "Units", ",.4f"),
    _money("price", "Price", decimals=2),
    _money("cost", "Cost", decimals=2, signed=True),
]


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def _loading(child, height: int = 320) -> dcc.Loading:
    """Wrap a component with a skeleton loader."""
    return dcc.Loading(
        child, custom_spinner=dmc.Skeleton(visible=True, h=height, w="100%")
    )


def _stat(stat_id: str, label: str) -> dbc.Col:
    """Create a stat tile."""
    return dbc.Col(
        dbc.Card(
            dbc.CardBody(
                [
                    html.Div(label, className="text-muted small"),
                    html.H4(id=stat_id, className="mb-0"),
                    html.Small(id=f"{stat_id}-sub", className="text-muted"),
                ]
            ),
            className="h-100",
        ),
        xs=6,
        lg=3,
        className="mb-3",
    )


def layout():
    """Create layout for the portfolio dashboard."""
    if not current_user.is_authenticated:
        return html.Div(["Please ", dcc.Link("login", href="/login"), " to continue"])

    return dbc.Container(
        [
            html.H2("Portfolio Dashboard", className="text-center my-4"),
            # period controls
            dbc.Row(
                [
                    dbc.Col(
                        dmc.SegmentedControl(
                            id="portfolio-period",
                            data=PERIODS,
                            value=DEFAULT_PERIOD,
                        ),
                        width="auto",
                    ),
                    dbc.Col(
                        html.Small(id="portfolio-asof", className="text-muted"),
                    ),
                    dbc.Col(
                        dbc.Button(
                            "Refresh prices",
                            id="portfolio-refresh",
                            size="sm",
                            color="secondary",
                            outline=True,
                        ),
                        width="auto",
                    ),
                ],
                align="center",
                className="mb-4 g-3",
            ),
            # manager
            dbc.Card(
                [
                    dbc.CardHeader(html.H4("Portfolio Manager", className="mb-0")),
                    dbc.CardBody(
                        _loading(
                            html.Div(
                                [
                                    dcc.Graph(
                                        id="portfolio-manager-graph",
                                        config={"displaylogo": False},
                                    ),
                                    html.Div(
                                        id="portfolio-manager-table", className="mt-3"
                                    ),
                                ]
                            ),
                            height=500,
                        )
                    ),
                ],
                className="mb-4",
            ),
            # portfolio detail
            dbc.Card(
                [
                    dbc.CardHeader(
                        dbc.Row(
                            [
                                dbc.Col(html.H4("Portfolio", className="mb-0")),
                                dbc.Col(
                                    dcc.Dropdown(
                                        id="portfolio-select",
                                        clearable=False,
                                        style={"minWidth": "200px"},
                                    ),
                                    width="auto",
                                ),
                            ],
                            align="center",
                        )
                    ),
                    dbc.CardBody(
                        [
                            _loading(
                                dbc.Row(
                                    [
                                        _stat("stat-market-value", "Market value"),
                                        _stat("stat-return", "Return"),
                                        _stat("stat-return-pct", "Return %"),
                                        _stat("stat-benchmark", "Benchmark"),
                                    ]
                                ),
                                height=110,
                            ),
                            dmc.SegmentedControl(
                                id="portfolio-graph-type",
                                data=[
                                    {"value": k, "label": v}
                                    for k, v in GRAPH_TYPES.items()
                                ],
                                value="return_pct",
                                size="xs",
                                className="mb-2",
                            ),
                            _loading(
                                dcc.Graph(
                                    id="portfolio-graph",
                                    config={"displaylogo": False},
                                ),
                                height=420,
                            ),
                            html.H5("Holdings", className="mt-4"),
                            _loading(html.Div(id="portfolio-holdings-table")),
                            html.H5("Transactions", className="mt-4"),
                            _loading(html.Div(id="portfolio-transactions-table")),
                        ]
                    ),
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
        Output("portfolio-manager-graph", "figure"),
        Output("portfolio-manager-table", "children"),
        Output("portfolio-asof", "children"),
        Output("portfolio-select", "options"),
        Output("portfolio-select", "value"),
    ],
    [Input("portfolio-period", "value"), Input("portfolio-refresh", "n_clicks")],
    dash.State("portfolio-select", "value"),
)
def update_manager(period, _refresh_clicks, selected):
    """Update the manager summary for the selected period."""
    get_manager(refresh=ctx.triggered_id == "portfolio-refresh")
    try:
        summary = get_summary(period)
    except Exception as e:
        logger.exception(f"error building portfolio summary: {e}")
        message = dbc.Alert(f"Could not build the portfolios: {e}", color="danger")
        return go.Figure(), message, "", [], None

    options = [
        {"label": row.portfolio, "value": row.key} for row in summary.itertuples()
    ]
    if selected not in summary["key"].values:
        selected = summary["key"].iloc[0]
    start, end = summary["start"].min(), summary["end"].max()
    asof = f"Returns from {start:%Y-%m-%d} to {end:%Y-%m-%d}"

    return (
        create_summary_figure(summary),
        _grid("portfolio-manager-grid", summary, SUMMARY_COLUMNS),
        asof,
        options,
        selected,
    )


def _signed_money(value: float) -> str:
    """Format a dollar value with its sign, e.g. +$1,234."""
    return f"{'-' if value < 0 else '+'}${abs(value):,.0f}"


@callback(
    [
        Output("stat-market-value", "children"),
        Output("stat-market-value-sub", "children"),
        Output("stat-return", "children"),
        Output("stat-return-sub", "children"),
        Output("stat-return-pct", "children"),
        Output("stat-return-pct-sub", "children"),
        Output("stat-benchmark", "children"),
        Output("stat-benchmark-sub", "children"),
        Output("portfolio-holdings-table", "children"),
        Output("portfolio-transactions-table", "children"),
    ],
    [Input("portfolio-select", "value"), Input("portfolio-period", "value")],
)
def update_portfolio(name, period):
    """Update the stats and tables of the selected portfolio."""
    if not name:
        return [""] * 8 + [None, None]
    result = get_portfolio_period(name, period)
    performance = result["performance"]
    total = performance.loc["portfolio"]
    benchmarks = performance[performance.index.str.contains("benchmark")]

    # stats
    return_pct = total["dwrr_pct"]
    if len(benchmarks):
        benchmark_pct = benchmarks["dwrr_pct"].iloc[0]
        benchmark_name = benchmarks.index[0].split("-", 1)[1]
        excess = return_pct - benchmark_pct
        benchmark_sub = f"{benchmark_name} · portfolio {excess:+.2%} vs benchmark"
        benchmark_text = f"{benchmark_pct:+.2%}"
    else:
        benchmark_text, benchmark_sub = "n/a", ""
    stats = [
        f"${total['market_value']:,.0f}",
        f"equity ${total['equity']:,.0f} · cash ${total['cash']:,.0f}",
        html.Span(
            _signed_money(total["return"]),
            style={"color": POSITIVE_COLOR if total["return"] >= 0 else NEGATIVE_COLOR},
        ),
        (
            f"unrealized {_signed_money(total['unrealized'])} · "
            f"realized {_signed_money(total['realized'])}"
        ),
        html.Span(
            f"{return_pct:+.2%}",
            style={"color": POSITIVE_COLOR if return_pct >= 0 else NEGATIVE_COLOR},
        ),
        f"money-weighted · annualized {total['dwrr_ann_pct']:+.2%}",
        benchmark_text,
        benchmark_sub,
    ]

    # holdings
    holdings = performance[
        ~performance.index.str.contains("portfolio|benchmark")
        & (performance["market_value"] != 0)
    ].copy()
    holdings["weight"] = holdings["market_value"] / holdings["market_value"].sum()
    holdings = (
        holdings.sort_values("market_value", ascending=False)
        .rename_axis("ticker")
        .reset_index()
    )

    # transactions
    transactions = result["transactions"].copy()
    transactions["date"] = transactions["date"].dt.strftime("%Y-%m-%d")

    return [
        *stats,
        _grid("portfolio-holdings-grid", holdings, HOLDINGS_COLUMNS, page_size=15),
        _grid(
            "portfolio-transactions-grid",
            transactions,
            TRANSACTION_COLUMNS,
            page_size=15,
        ),
    ]


@callback(
    Output("portfolio-graph", "figure"),
    [
        Input("portfolio-select", "value"),
        Input("portfolio-period", "value"),
        Input("portfolio-graph-type", "value"),
    ],
)
def update_portfolio_graph(name, period, graph_type):
    """Update the trend graph of the selected portfolio."""
    if not name:
        return go.Figure()
    views = get_portfolio_period(name, period)["views"]
    return create_trend_figure(views, graph_type)
