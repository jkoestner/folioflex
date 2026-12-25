"""Macro dashboard."""

from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import pandas as pd
import plotly.graph_objs as go
from dash import ALL, Input, Output, callback, ctx, dcc, html

from folioflex.dashboard.components import ui
from folioflex.dashboard.utils import cache
from folioflex.portfolio.wrappers import Fred, TradingView
from folioflex.utils import config_helper, custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/macro", title="folioflex - Macro", order=2)

# key: (FRED series, label, unit, transform)
# transform "yoy" turns an index into its year over year change
INDICATORS = {
    "fed_funds": ("FEDFUNDS", "Fed funds rate", "%", None),
    "10_year": ("DGS10", "10-year Treasury", "%", None),
    "curve": ("T10Y2Y", "10Y minus 2Y spread", "%", None),
    "mortgage": ("MORTGAGE30US", "30-year mortgage", "%", None),
    "inflation": ("CPIAUCSL", "CPI inflation (YoY)", "%", "yoy"),
    "unemployment": ("UNRATE", "Unemployment rate", "%", None),
    "housing_starts": ("HOUST", "Housing starts", "K", None),
    "recession": ("RECPROUSM156N", "Recession probability", "%", None),
}
RECESSION_SERIES = "USREC"
DEFAULT_INDICATOR = "10_year"

PERIODS = ["1Y", "5Y", "10Y", "20Y", "Max"]
DEFAULT_PERIOD = "10Y"

IMPORTANCE = {"High": 1, "Medium+": 0, "All": -1}
DEFAULT_IMPORTANCE = "Medium+"

# seconds to reuse fetched data
SERIES_TTL = 6 * 60 * 60
CALENDAR_TTL = 30 * 60

#   ____        _
#  |  _ \  __ _| |_ __ _
#  | | | |/ _` | __/ _` |
#  | |_| | (_| | || (_| |
#  |____/ \__,_|\__\__,_|


def _fetch_series() -> dict[str, pd.Series]:
    """Fetch every indicator and the recession dates from FRED in parallel."""
    logger.info("fetching FRED series")
    fred = Fred()
    ids = {key: series_id for key, (series_id, *_) in INDICATORS.items()}
    ids["usrec"] = RECESSION_SERIES

    def fetch(series_id: str) -> Optional[pd.Series]:
        try:
            return fred.get_series(series_id)
        except Exception as e:
            logger.warning(f"could not get FRED series {series_id}: {e}")
            return None

    with ThreadPoolExecutor(max_workers=len(ids)) as pool:
        results = dict(zip(ids, pool.map(fetch, ids.values()), strict=True))

    series = {}
    for key, raw in results.items():
        if raw is None or raw.empty:
            continue
        if key in INDICATORS and INDICATORS[key][3] == "yoy":
            # monthly index, so 12 observations back is a year
            series[key] = (raw.pct_change(12) * 100).dropna()
        else:
            series[key] = raw
    return series


def get_series(refresh: bool = False) -> dict[str, pd.Series]:
    """Get the indicator series, cached for SERIES_TTL seconds."""
    return cache.cached(("macro", "series"), SERIES_TTL, _fetch_series, refresh=refresh)


def get_calendar(refresh: bool = False) -> Optional[pd.DataFrame]:
    """Get the economic calendar of every importance, cached for CALENDAR_TTL."""

    def fetch():
        try:
            return TradingView().get_economic_calendar(minImportance=-1)
        except Exception as e:
            logger.warning(f"could not get the economic calendar: {e}")
            return None

    return cache.cached(("macro", "calendar"), CALENDAR_TTL, fetch, refresh=refresh)


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def fmt_value(value: float, unit: str) -> str:
    """Format an indicator value with its unit."""
    if unit == "K":
        return f"{value:,.0f}K"
    return f"{value:,.2f}{unit}"


def tile_text(values: pd.Series, unit: str) -> tuple[str, str]:
    """Get the latest value and the change since the prior observation."""
    latest, prior = values.iloc[-1], values.iloc[-2]
    change = latest - prior
    arrow = "▲ " if change > 0 else ("▼ " if change < 0 else "")
    if change == 0:
        change_text = "unchanged"
    elif unit == "K":
        change_text = f"{abs(change):,.0f}K"
    else:
        change_text = f"{abs(change):,.2f} pts"
    return fmt_value(
        latest, unit
    ), f"{arrow}{change_text} · {values.index[-1]:%b %d, %Y}"


def indicator_tile(key: str) -> dbc.Col:
    """Create a clickable indicator tile."""
    _, label, *_ = INDICATORS[key]
    return dbc.Col(
        html.Div(
            dbc.Card(
                dbc.CardBody(
                    [
                        html.Div(label, className="text-muted small"),
                        html.H4(id=f"macro-{key}", className="mb-0"),
                        html.Small(id=f"macro-{key}-sub", className="text-muted"),
                    ]
                ),
                id={"type": "macro-card", "index": key},
                className="h-100",
            ),
            id={"type": "macro-tile", "index": key},
            n_clicks=0,
            style={"cursor": "pointer"},
            className="h-100",
        ),
        xs=6,
        lg=3,
        className="mb-3",
    )


def create_indicator_figure(
    values: pd.Series, recessions: Optional[pd.Series], key: str, period: str
) -> go.Figure:
    """Create the history chart of an indicator with recessions shaded."""
    _, label, unit, _ = INDICATORS[key]
    if period != "Max":
        values = values[
            values.index >= values.index.max() - pd.DateOffset(years=int(period[:-1]))
        ]
    start, end = values.index.min(), values.index.max()

    fig = go.Figure(
        go.Scatter(
            x=values.index,
            y=values,
            name=label,
            line={"color": ui.PRIMARY_COLOR, "width": 2},
            hovertemplate=(
                "%{y:,.0f}K<extra></extra>"
                if unit == "K"
                else "%{y:,.2f}%<extra></extra>"
            ),
        )
    )
    if key == "curve":
        # an inverted curve has historically come before recessions
        fig.add_hline(y=0, line={"color": ui.NEGATIVE_COLOR, "width": 1, "dash": "dot"})

    if recessions is not None:
        in_recession = recessions[(recessions.index >= start - pd.DateOffset(months=1))]
        # each run of 1s is a recession
        runs = (in_recession != in_recession.shift()).cumsum()[in_recession == 1]
        for _, months in runs.groupby(runs):
            fig.add_vrect(
                x0=max(months.index.min(), start),
                x1=min(months.index.max() + pd.offsets.MonthEnd(0), end),
                fillcolor=ui.GRID_COLOR,
                opacity=0.25,
                line_width=0,
                layer="below",
            )

    fig.update_layout(
        template="plotly_white",
        height=380,
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        hovermode="x unified",
        showlegend=False,
        yaxis={"ticksuffix": "K" if unit == "K" else "%"},
    )
    return fig


#   _____     _     _
#  |_   _|_ _| |__ | | ___
#    | |/ _` | '_ \| |/ _ \
#    | | (_| | |_) | |  __/
#    |_|\__,_|_.__/|_|\___|


def _calendar_value_col(field: str, header: str) -> dict:
    """Column definition for a calendar value with its unit."""
    return {
        **ui.number_col(field, header),
        "valueFormatter": {
            "function": (
                "params.value == null ? '' : "
                "d3.format(',.2f')(params.value) + (params.data.unit || '')"
            )
        },
    }


CALENDAR_COLUMNS = [
    ui.text_col("date", "Date", minWidth=110),
    ui.text_col("time", "Time (ET)", minWidth=90),
    ui.text_col("title", "Event", minWidth=220, tooltipField="comment"),
    ui.text_col("period", "Period", minWidth=100),
    {**_calendar_value_col("actual", "Actual"), "cellStyle": {"fontWeight": "bold"}},
    _calendar_value_col("forecast", "Forecast"),
    _calendar_value_col("previous", "Previous"),
    ui.text_col("importance_label", "Importance", minWidth=100),
]


def calendar_grid(calendar: pd.DataFrame, importance: str):
    """Create the economic calendar grid, upcoming events highlighted."""
    calendar = calendar[calendar["importance"] >= IMPORTANCE[importance]]
    if calendar.empty:
        return html.Div("No events in this window.", className="text-muted")
    calendar = calendar.sort_values(["date", "time"]).assign(
        date=lambda df: pd.to_datetime(df["date"]).dt.strftime("%a %b %d"),
        unit=lambda df: df["unit"].fillna(""),
        importance_label=lambda df: df["importance"].map(
            {1: "High", 0: "Medium", -1: "Low"}
        ),
    )
    # only units that read well after a number
    calendar["unit"] = calendar["unit"].where(
        calendar["unit"].isin(["%", "K", "M", "B"]), ""
    )
    grid = ui.ag_grid(
        "macro-calendar-grid",
        calendar,
        [
            *CALENDAR_COLUMNS,
            {"field": "unit", "hide": True},
            {"field": "comment", "hide": True},
        ],
        page_size=ui.PAGE_SIZE,
        getRowStyle={
            "styleConditions": [
                {
                    "condition": "params.data.actual == null",
                    "style": {"backgroundColor": "#f8f9fa", "color": "#6c757d"},
                }
            ]
        },
    )
    return grid


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def layout():
    """Macro layout."""
    if config_helper.FRED_API is None:
        indicators = dbc.Alert(
            [
                "Add a FRED API key to the config to see the indicators. ",
                html.A(
                    "Sign up for free.",
                    href="https://fred.stlouisfed.org/docs/api/api_key.html",
                    target="_blank",
                ),
            ],
            color="warning",
        )
    else:
        indicators = html.Div(
            [
                ui.skeleton(
                    dbc.Row(
                        [indicator_tile(key) for key in INDICATORS], id="macro-tiles"
                    ),
                    height=220,
                ),
                ui.card(
                    html.Span(id="macro-chart-title"),
                    [
                        ui.skeleton(
                            dcc.Graph(id="macro-chart", config={"displaylogo": False}),
                            height=380,
                        ),
                        html.Small(
                            [
                                "Shaded areas are US recessions. Source: ",
                                html.A(
                                    "FRED",
                                    id="macro-source",
                                    href="https://fred.stlouisfed.org",
                                    target="_blank",
                                ),
                                ".",
                            ],
                            className="text-muted",
                        ),
                    ],
                    header_right=dmc.SegmentedControl(
                        id="macro-period", data=PERIODS, value=DEFAULT_PERIOD, size="xs"
                    ),
                ),
            ]
        )

    return dbc.Container(
        [
            dcc.Store(id="macro-indicator", data=DEFAULT_INDICATOR),
            html.H2("Macro Economic Dashboard", className="text-center my-4"),
            indicators,
            ui.card(
                "Economic calendar",
                [
                    html.Small(
                        "US releases from the past week and the week ahead. "
                        "Upcoming releases are grayed out; hover an event for "
                        "its description.",
                        className="text-muted d-block mb-2",
                    ),
                    ui.skeleton(html.Div(id="macro-calendar")),
                ],
                header_right=dmc.SegmentedControl(
                    id="macro-importance",
                    data=list(IMPORTANCE),
                    value=DEFAULT_IMPORTANCE,
                    size="xs",
                ),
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
        *[Output(f"macro-{key}", "children") for key in INDICATORS],
        *[Output(f"macro-{key}-sub", "children") for key in INDICATORS],
    ],
    Input("macro-tiles", "id"),
)
def update_tiles(_):
    """Show the latest value of each indicator."""
    series = get_series()
    values, subs = [], []
    for key, (*_, unit, _) in INDICATORS.items():
        if key in series and len(series[key]) > 1:
            value, sub = tile_text(series[key], unit)
        else:
            value, sub = "n/a", "unavailable"
        values.append(value)
        subs.append(sub)
    return [*values, *subs]


@callback(
    [
        Output("macro-indicator", "data"),
        Output({"type": "macro-card", "index": ALL}, "className"),
    ],
    Input({"type": "macro-tile", "index": ALL}, "n_clicks"),
)
def select_indicator(_):
    """Select the clicked indicator and outline its tile."""
    key = ctx.triggered_id["index"] if isinstance(ctx.triggered_id, dict) else None
    key = key or DEFAULT_INDICATOR
    classes = [
        "h-100 border-primary shadow-sm" if tile == key else "h-100"
        for tile in INDICATORS
    ]
    return key, classes


@callback(
    [
        Output("macro-chart", "figure"),
        Output("macro-chart-title", "children"),
        Output("macro-source", "href"),
    ],
    [Input("macro-indicator", "data"), Input("macro-period", "value")],
)
def update_chart(key, period):
    """Show the history of the selected indicator."""
    key = key if key in INDICATORS else DEFAULT_INDICATOR
    series_id, label, *_ = INDICATORS[key]
    series = get_series()
    href = f"https://fred.stlouisfed.org/series/{series_id}"
    if key not in series:
        return go.Figure(), f"{label} (unavailable)", href
    fig = create_indicator_figure(series[key], series.get("usrec"), key, period)
    return fig, label, href


@callback(
    Output("macro-calendar", "children"),
    Input("macro-importance", "value"),
)
def update_calendar(importance):
    """Show the economic calendar filtered to the importance."""
    calendar = get_calendar()
    if calendar is None or calendar.empty:
        return html.Div("Could not load the economic calendar.", className="text-muted")
    return calendar_grid(calendar, importance)
