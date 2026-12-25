"""Budget dashboard."""

import threading
import time
from typing import Optional

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import numpy as np
import pandas as pd
import plotly.graph_objs as go
from dash import Input, Output, State, callback, ctx, dcc, html
from flask_login import current_user

from folioflex.budget import budget
from folioflex.dashboard.components import ui
from folioflex.dashboard.components.auth import require_login
from folioflex.integrations.plaid import database
from folioflex.portfolio import assets, loans
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/budget", title="folioflex - Budget", order=5)

CONFIG_FILE = "config.yml"

# seconds to reuse loaded transactions between callbacks
TX_CACHE_TTL = 300

# months shown on the trend charts
TREND_MONTHS = 24

# months averaged for the spending pace comparison
PACE_AVG_MONTHS = 3

INCOME_LABEL = "income"
SUBSCRIPTION_LABEL = "subscription"
INCOME_COLOR = ui.POSITIVE_COLOR
EXPENSE_COLOR = ui.NEGATIVE_COLOR
SPENT_COLOR = ui.PRIMARY_COLOR

#   ____        _
#  |  _ \  __ _| |_ __ _
#  | | | |/ _` | __/ _` |
#  | |_| | (_| | || (_| |
#  |____/ \__,_|\__\__,_|

_tx_cache: dict[tuple, tuple[float, int, pd.DataFrame]] = {}
_tx_cache_lock = threading.Lock()


def get_budget() -> budget.Budget:
    """Get the budget of the logged in user."""
    return budget.Budget(config_path=CONFIG_FILE, budget=current_user.get_id())


def get_tx(bdgt: budget.Budget, extra_zero: Optional[list] = None) -> pd.DataFrame:
    """
    Get the processed transactions of a budget.

    The processing extracts names, handles emoji, and removes pending transactions,
    so the result is cached like the raw transactions. Callers must not modify it.

    Parameters
    ----------
    bdgt : Budget
        the budget to get the transactions of
    extra_zero : list (optional)
        labels to zero out in addition to the budget's zero out labels

    Returns
    -------
    tx_df : DataFrame
        the processed transactions

    """
    columns_to_zero = sorted(set(bdgt.zero_txs) | set(extra_zero or []))
    key = (bdgt.budget, tuple(columns_to_zero))
    with _tx_cache_lock:
        cached = _tx_cache.get(key)
    if (
        cached
        and time.monotonic() - cached[0] < TX_CACHE_TTL
        and cached[1] == database.data_version()
    ):
        return cached[2]

    version = database.data_version()
    tx_df = bdgt.get_transactions(cache_ttl=TX_CACHE_TTL)
    tx_df = bdgt.modify_transactions(tx_df, columns_to_zero=columns_to_zero)
    with _tx_cache_lock:
        _tx_cache[key] = (time.monotonic(), version, tx_df)
    return tx_df


def month_of(value: Optional[str]) -> str:
    """Get the YYYY-MM month of a month picker value."""
    if not value:
        return pd.Timestamp.now().strftime("%Y-%m")
    return str(value)[:7]


def monthly_cashflow(tx_df: pd.DataFrame, months: int) -> pd.DataFrame:
    """
    Get the monthly income, expenses, and net savings.

    Parameters
    ----------
    tx_df : DataFrame
        the processed transactions
    months : int
        the number of most recent months to include

    Returns
    -------
    cashflow : DataFrame
        income, expenses, and net by month, all positive when favorable

    """
    is_income = tx_df["label"] == INCOME_LABEL
    cashflow = pd.DataFrame(
        {
            "income": -tx_df[is_income].groupby("month")["amount"].sum(),
            "expenses": tx_df[~is_income].groupby("month")["amount"].sum(),
        }
    ).fillna(0)
    cashflow["net"] = cashflow["income"] - cashflow["expenses"]
    return cashflow.sort_index().tail(months)


def labeled_subscriptions(tx_df: pd.DataFrame, year: int) -> pd.DataFrame:
    """
    Get the charges labeled as a subscription in a year, a row per description.

    Parameters
    ----------
    tx_df : DataFrame
        the processed transactions
    year : int
        the year to get the charges of

    Returns
    -------
    subscriptions : DataFrame
        the description, charges, average, total, and last_date of each
        subscription, with the highest total first

    """
    labeled_df = tx_df[
        (tx_df["label"] == SUBSCRIPTION_LABEL) & (tx_df["date"].dt.year == year)
    ]
    return (
        labeled_df.groupby("name")
        .agg(
            charges=("amount", "size"),
            average=("amount", "mean"),
            total=("amount", "sum"),
            last_date=("date", "max"),
        )
        .rename_axis("description")
        .reset_index()
        .sort_values("total", ascending=False)
    )


def month_label(month: str) -> str:
    """Format a YYYY-MM month for an axis, e.g. Jan 25."""
    return pd.Period(month).strftime("%b %y")


def daily_cumulative(tx_df: pd.DataFrame, month: str) -> pd.Series:
    """Get the cumulative spending by day of month, for every day of the month."""
    month_df = tx_df[tx_df["month"] == month]
    days = pd.Period(month).days_in_month
    daily = month_df.groupby(month_df["date"].dt.day)["amount"].sum()
    return daily.reindex(range(1, days + 1), fill_value=0).cumsum()


#   _____ _
#  |  ___(_) __ _ _   _ _ __ ___  ___
#  | |_  | |/ _` | | | | '__/ _ \/ __|
#  |  _| | | (_| | |_| | | |  __/\__ \
#  |_|   |_|\__, |\__,_|_|  \___||___/
#           |___/


def _base_layout(fig: go.Figure, height: int, **kwargs) -> go.Figure:
    """Apply the shared figure style."""
    fig.update_layout(
        template="plotly_white",
        height=height,
        margin={"l": 10, "r": 20, "t": 30, "b": 10},
        legend={"orientation": "h", "y": 1.08, "x": 0},
        **kwargs,
    )
    return fig


def create_budget_figure(view: pd.DataFrame) -> go.Figure:
    """
    Create the spending vs budget bars of each category.

    Each bar shows the spending up to the budget, the spending over budget, and
    the budget remaining.
    """
    view = view[
        (view["label"] != "TOTAL") & ((view["budget"] != 0) | (view["amount"] != 0))
    ]
    view = view.sort_values(["budget", "amount"])
    parts = [
        ("Spent", "amount_up_to_budget", SPENT_COLOR),
        ("Over budget", "over_budget", EXPENSE_COLOR),
        ("Remaining", "remaining_budget", ui.MUTED_COLOR),
    ]
    customdata = np.stack([view["amount"], view["budget"]], axis=-1)
    fig = go.Figure(
        [
            go.Bar(
                y=view["label"],
                x=view[field],
                name=name,
                orientation="h",
                marker_color=color,
                customdata=customdata,
                hovertemplate=(
                    "%{y}<br>spent $%{customdata[0]:,.0f} "
                    "of $%{customdata[1]:,.0f}<extra></extra>"
                ),
            )
            for name, field, color in parts
        ]
    )
    # label each bar with spent / budget
    ends = view[["amount", "budget"]].max(axis=1).clip(lower=0)
    fig.add_trace(
        go.Scatter(
            y=view["label"],
            x=ends,
            mode="text",
            text=[
                f"  ${a:,.0f} of {b:,.0f}"
                for a, b in zip(view["amount"], view["budget"], strict=True)
            ],
            textposition="middle right",
            textfont={"size": 11, "color": ui.DARK_COLOR},
            hoverinfo="skip",
            showlegend=False,
        )
    )
    fig.update_xaxes(tickprefix="$", range=[0, ends.max() * 1.3 if len(ends) else 1])
    fig.update_yaxes(ticksuffix="  ")
    fig = _base_layout(fig, height=max(300, 28 * len(view) + 80), barmode="stack")
    fig.update_layout(legend_traceorder="normal")
    return fig


def create_pace_figure(
    tx_df: pd.DataFrame, month: str, total_budget: float
) -> go.Figure:
    """Create the cumulative spending of a month against prior months."""
    expenses = tx_df[tx_df["label"] != INCOME_LABEL]
    current = daily_cumulative(expenses, month)
    prior_months = [
        (pd.Period(month) - i).strftime("%Y-%m") for i in range(1, PACE_AVG_MONTHS + 1)
    ]
    prior = daily_cumulative(expenses, prior_months[0])
    average = pd.concat(
        [
            daily_cumulative(expenses, m).reindex(range(1, 32)).ffill()
            for m in prior_months
        ],
        axis=1,
    ).mean(axis=1)

    # only show the days that have happened in the current month
    today = pd.Timestamp.now()
    if month == today.strftime("%Y-%m"):
        current = current[current.index <= today.day]

    fig = go.Figure(
        [
            go.Scatter(
                x=average.index,
                y=average,
                name=f"{PACE_AVG_MONTHS}-month average",
                line={"color": ui.GRID_COLOR, "width": 1.5},
            ),
            go.Scatter(
                x=prior.index,
                y=prior,
                name=pd.Period(prior_months[0]).strftime("%B"),
                line={"color": ui.DARK_COLOR, "width": 1.5, "dash": "dash"},
            ),
            go.Scatter(
                x=current.index,
                y=current,
                name=pd.Period(month).strftime("%B"),
                line={"color": SPENT_COLOR, "width": 3},
            ),
        ]
    )
    if total_budget > 0:
        fig.add_hline(
            y=total_budget,
            line={"color": EXPENSE_COLOR, "width": 1, "dash": "dot"},
            annotation_text="budget",
            annotation_position="top left",
        )
    fig.update_traces(hovertemplate="$%{y:,.0f}")
    fig.update_xaxes(title="Day of month", range=[1, 31])
    fig.update_yaxes(tickprefix="$")
    return _base_layout(fig, height=360, hovermode="x unified")


def create_cashflow_figure(cashflow: pd.DataFrame) -> go.Figure:
    """Create the monthly income and expense bars with the net savings line."""
    labels = [month_label(m) for m in cashflow.index]
    fig = go.Figure(
        [
            go.Bar(
                x=labels,
                y=cashflow["income"],
                name="Income",
                marker_color=INCOME_COLOR,
                opacity=0.75,
            ),
            go.Bar(
                x=labels,
                y=cashflow["expenses"],
                name="Expenses",
                marker_color=EXPENSE_COLOR,
                opacity=0.75,
            ),
            go.Scatter(
                x=labels,
                y=cashflow["net"],
                name="Net saved",
                mode="lines+markers",
                line={"color": ui.DARK_COLOR, "width": 2},
            ),
        ]
    )
    fig.add_hline(y=0, line={"color": ui.GRID_COLOR, "width": 1})
    fig.update_traces(hovertemplate="$%{y:,.0f}")
    fig.update_yaxes(tickprefix="$")
    fig.update_xaxes(type="category")
    return _base_layout(fig, height=380, barmode="group", hovermode="x unified")


def create_category_figure(
    tx_df: pd.DataFrame, label: str, category_budget: float
) -> go.Figure:
    """Create the monthly spending bars of a category with its budget."""
    monthly = tx_df[tx_df["label"] == label].groupby("month")["amount"].sum()
    months = sorted(tx_df["month"].unique())[-TREND_MONTHS:]
    monthly = monthly.reindex(months, fill_value=0)
    average = monthly.rolling(window=12, min_periods=1).mean()
    labels = [month_label(m) for m in monthly.index]

    fig = go.Figure(
        [
            go.Bar(
                x=labels,
                y=monthly,
                customdata=monthly.index,
                name="Spent",
                marker_color=[
                    EXPENSE_COLOR
                    if category_budget and v > category_budget
                    else SPENT_COLOR
                    for v in monthly
                ],
                hovertemplate="%{x}: $%{y:,.0f}<extra></extra>",
            ),
            go.Scatter(
                x=labels,
                y=average,
                name="12-month average",
                line={"color": ui.DARK_COLOR, "width": 2},
                hovertemplate="$%{y:,.0f}",
            ),
        ]
    )
    if category_budget:
        fig.add_hline(
            y=category_budget,
            line={"color": EXPENSE_COLOR, "width": 1, "dash": "dash"},
            annotation_text=f"budget ${category_budget:,.0f}",
            annotation_position="top left",
        )
    fig.update_yaxes(tickprefix="$")
    fig.update_xaxes(type="category")
    return _base_layout(fig, height=340)


def create_asset_figure(history: pd.DataFrame) -> go.Figure:
    """Create the value trend of each asset."""
    fig = go.Figure()
    for asset, group in history.sort_values("date").groupby("asset"):
        fig.add_trace(
            go.Scatter(
                x=group["date"],
                y=group["value"],
                name=asset,
                mode="lines+markers",
                hovertemplate="$%{y:,.0f}",
            )
        )
    fig.update_yaxes(tickprefix="$")
    return _base_layout(fig, height=320, hovermode="x unified")


def create_amortization_figure(
    loan_amount: float, rate: float, payments: float, payment: float
) -> go.Figure:
    """Create the remaining balance of a loan over its payments."""
    k = np.arange(0, int(np.ceil(payments)) + 1)
    if rate == 0:
        balance = loan_amount - payment * k
    else:
        growth = (1 + rate) ** k
        balance = loan_amount * growth - payment * (growth - 1) / rate
    balance = np.clip(balance, 0, None)
    fig = go.Figure(
        go.Scatter(
            x=k,
            y=balance,
            fill="tozeroy",
            line={"color": SPENT_COLOR},
            hovertemplate="payment %{x}: $%{y:,.0f}<extra></extra>",
        )
    )
    fig.update_xaxes(title="Payment")
    fig.update_yaxes(tickprefix="$", title="Balance")
    return _base_layout(fig, height=280)


#   _____     _     _
#  |_   _|_ _| |__ | | ___  ___
#    | |/ _` | '_ \| |/ _ \/ __|
#    | | (_| | |_) | |  __/\__ \
#    |_|\__,_|_.__/|_|\___||___/

TX_COLUMNS = [
    ui.text_col("date", "Date", sort="desc"),
    ui.text_col("name", "Description", minWidth=220),
    ui.money_col("amount", "Amount", decimals=2),
    ui.text_col("label", "Label"),
    ui.text_col("official_name", "Account"),
]

SUBSCRIPTION_COLUMNS = [
    ui.text_col("Description", "Description", minWidth=220),
    ui.money_col("Amount Mean", "Amount", decimals=2),
    ui.money_col("monthly_cost", "Per month", decimals=2),
    ui.number_col("Mean Interval (Days)", "Every (days)", ",.0f"),
    ui.number_col("Occurrences", "Charges", ",.0f"),
    ui.text_col("Last Date", "Last charge"),
    ui.number_col("Days Since Last", "Days since", ",.0f"),
    ui.text_col("Active", "Active"),
]

LABELED_COLUMNS = [
    ui.text_col("description", "Description", minWidth=220),
    ui.number_col("charges", "Charges", ",.0f"),
    ui.money_col("average", "Average", decimals=2),
    ui.money_col("total", "Total", decimals=2),
    ui.text_col("last_date", "Last charge"),
]

ASSET_COLUMNS = [
    ui.text_col("asset", "Asset"),
    ui.money_col("value", "Value"),
    ui.text_col("date", "As of"),
]

LOAN_COLUMNS = [
    ui.text_col("loan", "Loan"),
    ui.money_col("current_loan", "Balance"),
    ui.money_col("monthly_payment", "Monthly payment"),
    ui.number_col("nominal_annual_interest", "Rate %", ",.2f"),
    ui.number_col("payments_left", "Payments left", ",.0f"),
    ui.money_col("interest_left", "Interest left"),
]


def tx_table(grid_id: str, tx_df: pd.DataFrame):
    """Create a transactions grid."""
    tx_df = tx_df.copy()
    tx_df["date"] = tx_df["date"].dt.strftime("%Y-%m-%d")
    return ui.ag_grid(grid_id, tx_df, TX_COLUMNS, page_size=ui.PAGE_SIZE)


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def _overview_tab() -> list:
    return [
        dbc.Row(
            [
                ui.stat_tile("budget-stat-spent", "Spent"),
                ui.stat_tile("budget-stat-income", "Income"),
                ui.stat_tile("budget-stat-net", "Net saved"),
                ui.stat_tile("budget-stat-unlabeled", "Unlabeled"),
            ]
        ),
        dbc.Row(
            [
                dbc.Col(
                    ui.card(
                        "Spending vs budget",
                        ui.skeleton(
                            dcc.Graph(id="budget-chart", config={"displaylogo": False}),
                            height=500,
                        ),
                    ),
                    lg=7,
                ),
                dbc.Col(
                    ui.card(
                        "Spending pace",
                        ui.skeleton(
                            dcc.Graph(id="budget-pace", config={"displaylogo": False}),
                            height=360,
                        ),
                    ),
                    lg=5,
                ),
            ]
        ),
        ui.card(
            "Transactions",
            ui.skeleton(html.Div(id="budget-month-table")),
            header_right=dmc.Select(
                id="budget-month-label",
                placeholder="All labels · click a bar to filter",
                clearable=True,
                searchable=True,
                w=280,
            ),
        ),
    ]


def _trends_tab() -> list:
    return [
        ui.card(
            "Monthly cash flow",
            ui.skeleton(dcc.Graph(id="budget-cashflow", config={"displaylogo": False})),
        ),
        ui.card(
            "Category trend",
            [
                ui.skeleton(
                    dcc.Graph(id="budget-category-chart", config={"displaylogo": False})
                ),
                html.Div(
                    "Click a month to see its transactions.",
                    id="budget-category-hint",
                    className="text-muted small mt-2",
                ),
                ui.skeleton(html.Div(id="budget-category-table", className="mt-2")),
            ],
            header_right=dmc.Select(
                id="budget-category", searchable=True, w=220, allowDeselect=False
            ),
        ),
    ]


def _subscriptions_tab() -> list:
    year = str(pd.Timestamp.now().year)
    return [
        dbc.Row(
            [
                ui.stat_tile("budget-stat-subs", "Subscriptions", lg=4),
                ui.stat_tile("budget-stat-subs-cost", "Estimated per month", lg=4),
            ]
        ),
        ui.card(
            "Recurring charges",
            ui.skeleton(html.Div(id="budget-subscription-table")),
            header_right=dmc.Switch(
                id="budget-subscription-active",
                label="Active only",
                checked=True,
            ),
        ),
        ui.card(
            "Labeled",
            [
                html.Small(id="budget-labeled-sub", className="text-muted"),
                ui.skeleton(html.Div(id="budget-labeled-table")),
            ],
            header_right=dmc.Select(
                id="budget-labeled-year",
                data=[year],
                value=year,
                size="xs",
                allowDeselect=False,
                w=100,
            ),
        ),
    ]


def _net_worth_tab() -> list:
    return [
        dbc.Row(
            [
                ui.stat_tile("budget-stat-assets", "Assets", lg=4),
                ui.stat_tile("budget-stat-debts", "Debts", lg=4),
                ui.stat_tile("budget-stat-networth", "Net worth", lg=4),
            ]
        ),
        dbc.Row(
            [
                dbc.Col(
                    ui.card(
                        "Assets",
                        [
                            ui.skeleton(html.Div(id="budget-assets-table")),
                            ui.skeleton(
                                dcc.Graph(
                                    id="budget-assets-chart",
                                    config={"displaylogo": False},
                                    className="mt-3",
                                )
                            ),
                        ],
                        header_right=dbc.Button(
                            "Update values",
                            id="budget-assets-update",
                            size="sm",
                            color="secondary",
                            outline=True,
                        ),
                    ),
                    lg=6,
                ),
                dbc.Col(
                    ui.card("Debts", ui.skeleton(html.Div(id="budget-loans-table"))),
                    lg=6,
                ),
            ]
        ),
    ]


def _loan_input(input_id: str, label: str, prefix: str, placeholder: str) -> dbc.Col:
    return dbc.Col(
        [
            dbc.Label(label, html_for=input_id, className="small text-muted"),
            dbc.InputGroup(
                [
                    dbc.InputGroupText(prefix),
                    dbc.Input(id=input_id, type="number", placeholder=placeholder),
                ]
            ),
        ],
        xs=12,
        md=6,
        lg=3,
        className="mb-3",
    )


def _loan_tab() -> list:
    return [
        ui.card(
            "Loan calculator",
            [
                html.P(
                    "Enter the loan amount and any two of the other values, "
                    "leave one blank, and calculate.",
                    className="text-muted",
                ),
                dbc.Row(
                    [
                        _loan_input(
                            "loan-calc-loan-amount", "Loan amount", "$", "250000"
                        ),
                        _loan_input(
                            "loan-calc-interest", "Annual interest rate", "%", "6.5"
                        ),
                        _loan_input(
                            "loan-calc-payments-left", "Payments (months)", "#", "360"
                        ),
                        _loan_input(
                            "loan-calc-payment-amount", "Monthly payment", "$", "1580"
                        ),
                    ]
                ),
                dbc.Button("Calculate", id="loan-calc-button", color="primary"),
                html.Div(id="loan-calc-output", className="mt-4"),
            ],
        )
    ]


TABS = {
    "overview": ("Overview", _overview_tab),
    "trends": ("Trends", _trends_tab),
    "subscriptions": ("Subscriptions", _subscriptions_tab),
    "networth": ("Net worth", _net_worth_tab),
    "loans": ("Loan calculator", _loan_tab),
}


def layout():
    """Create layout for the budget dashboard."""
    if not current_user.is_authenticated:
        return html.Div(["Please ", dcc.Link("login", href="/login"), " to continue"])

    bdgt = get_budget()
    labels = bdgt.get_labels()
    today = pd.Timestamp.now()

    return dbc.Container(
        [
            html.H2("Budget Dashboard", className="text-center my-4"),
            # controls
            dbc.Row(
                [
                    dbc.Col(
                        dmc.MonthPickerInput(
                            id="budget-month",
                            label="Month",
                            value=today.strftime("%Y-%m-01"),
                            maxDate=today.strftime("%Y-%m-01"),
                            valueFormat="MMMM YYYY",
                            w=200,
                        ),
                        width="auto",
                    ),
                    dbc.Col(
                        dmc.MultiSelect(
                            id="budget-exclude",
                            label="Exclude labels",
                            data=labels,
                            value=[],
                            clearable=True,
                            searchable=True,
                            description=(
                                f"Always excluded: {', '.join(sorted(bdgt.zero_txs))}"
                            ),
                        ),
                    ),
                ],
                align="end",
                className="mb-4 g-3",
            ),
            dmc.Tabs(
                [
                    dmc.TabsList(
                        [
                            dmc.TabsTab(name, value=key)
                            for key, (name, _) in TABS.items()
                        ]
                    ),
                    *[
                        dmc.TabsPanel(build(), value=key, pt="md")
                        for key, (_, build) in TABS.items()
                    ],
                ],
                id="budget-tabs",
                value="overview",
                keepMounted=True,
            ),
        ],
        fluid=True,
        className="mb-5",
    )


#    ____      _ _ _                _
#   / ___|__ _| | | |__   __ _  ___| | _____
#  | |   / _` | | | '_ \ / _` |/ __| |/ / __|
#  | |__| (_| | | | |_) | (_| | (__|   <\__ \
#   \____\__,_|_|_|_.__/ \__,_|\__|_|\_\___/
#
# each tab updates only while it is open, so hidden tabs don't query anything


def _require_open(tab: str, open_tab: str) -> None:
    """Skip updating a tab that is not open."""
    if tab != open_tab:
        raise dash.exceptions.PreventUpdate


@callback(
    [
        Output("budget-stat-spent", "children"),
        Output("budget-stat-spent-sub", "children"),
        Output("budget-stat-income", "children"),
        Output("budget-stat-income-sub", "children"),
        Output("budget-stat-net", "children"),
        Output("budget-stat-net-sub", "children"),
        Output("budget-stat-unlabeled", "children"),
        Output("budget-stat-unlabeled-sub", "children"),
        Output("budget-chart", "figure"),
        Output("budget-pace", "figure"),
        Output("budget-month-label", "data"),
    ],
    [
        Input("budget-tabs", "value"),
        Input("budget-month", "value"),
        Input("budget-exclude", "value"),
    ],
)
@require_login
def update_overview(tab, month_value, exclude):
    """Update the overview of the selected month."""
    _require_open("overview", tab)
    month = month_of(month_value)
    bdgt = get_budget()
    tx_df = get_tx(bdgt, exclude)
    month_df = tx_df[tx_df["month"] == month]

    view = bdgt.budget_view(tx_df, target_date=month, exclude_labels=[INCOME_LABEL])
    total = view[view["label"] == "TOTAL"].iloc[0]
    spent, total_budget = total["amount"], total["budget"]
    income = -month_df.loc[month_df["label"] == INCOME_LABEL, "amount"].sum()
    net = income - spent
    unlabeled = int(month_df["label"].isna().sum())

    used = spent / total_budget if total_budget else np.nan
    stats = [
        ui.money(spent),
        f"of {ui.money(total_budget)} budget ({used:.0%})"
        if total_budget
        else "no budget set",
        ui.money(income),
        f"{len(month_df[month_df['label'] == INCOME_LABEL])} deposits",
        ui.colored(ui.money(net, signed=True), net),
        f"{net / income:.0%} savings rate" if income > 0 else "",
        ui.colored(str(unlabeled), -unlabeled) if unlabeled else "0",
        f"of {len(month_df)} transactions",
    ]
    label_options = sorted(month_df["label"].dropna().unique().tolist())

    return [
        *stats,
        create_budget_figure(view),
        create_pace_figure(tx_df, month, total_budget),
        label_options,
    ]


@callback(
    Output("budget-month-label", "value"),
    Input("budget-chart", "clickData"),
    prevent_initial_call=True,
)
@require_login
def filter_month_label(click_data):
    """Filter the transactions to the category of a clicked bar."""
    if not click_data:
        raise dash.exceptions.PreventUpdate
    return click_data["points"][0]["y"]


@callback(
    Output("budget-month-table", "children"),
    [
        Input("budget-tabs", "value"),
        Input("budget-month", "value"),
        Input("budget-exclude", "value"),
        Input("budget-month-label", "value"),
    ],
)
@require_login
def update_month_table(tab, month_value, exclude, label):
    """Update the transactions of the selected month."""
    _require_open("overview", tab)
    tx_df = get_tx(get_budget(), exclude)
    month_df = tx_df[tx_df["month"] == month_of(month_value)]
    if label:
        month_df = month_df[month_df["label"] == label]
    return tx_table("budget-month-grid", month_df)


@callback(
    [
        Output("budget-cashflow", "figure"),
        Output("budget-category", "data"),
        Output("budget-category", "value"),
    ],
    [
        Input("budget-tabs", "value"),
        Input("budget-exclude", "value"),
    ],
    State("budget-category", "value"),
)
@require_login
def update_trends(tab, exclude, category):
    """Update the cash flow chart and the category options."""
    _require_open("trends", tab)
    tx_df = get_tx(get_budget(), exclude)
    cashflow = monthly_cashflow(tx_df, TREND_MONTHS)
    if cashflow.empty:
        return go.Figure(), [], None

    # categories ordered by the most spent in the trend months
    recent = tx_df[
        (tx_df["month"] >= cashflow.index.min()) & (tx_df["label"] != INCOME_LABEL)
    ]
    categories = (
        recent.groupby("label")["amount"]
        .sum()
        .sort_values(ascending=False)
        .index.tolist()
    )
    if category not in categories:
        category = categories[0] if categories else None

    return create_cashflow_figure(cashflow), categories, category


@callback(
    Output("budget-category-chart", "figure"),
    [
        Input("budget-tabs", "value"),
        Input("budget-category", "value"),
        Input("budget-exclude", "value"),
    ],
)
@require_login
def update_category_chart(tab, category, exclude):
    """Update the monthly spending of the selected category."""
    _require_open("trends", tab)
    if not category:
        return go.Figure()
    bdgt = get_budget()
    tx_df = get_tx(bdgt, exclude)
    category_budget = float(bdgt.budgets.get(category, 0) or 0)
    return create_category_figure(tx_df, category, category_budget)


@callback(
    [
        Output("budget-category-table", "children"),
        Output("budget-category-hint", "children"),
    ],
    [
        Input("budget-category-chart", "clickData"),
        Input("budget-category", "value"),
    ],
    State("budget-exclude", "value"),
    prevent_initial_call=True,
)
@require_login
def update_category_table(click_data, category, exclude):
    """Show the transactions of a clicked month of the category trend."""
    if ctx.triggered_id == "budget-category" or not click_data or not category:
        return None, "Click a month to see its transactions."
    point = click_data["points"][0]
    if "customdata" not in point:
        raise dash.exceptions.PreventUpdate
    month = point["customdata"]
    tx_df = get_tx(get_budget(), exclude)
    month_df = tx_df[(tx_df["month"] == month) & (tx_df["label"] == category)]
    hint = f"{category} in {pd.Period(month).strftime('%B %Y')}"
    return tx_table("budget-category-grid", month_df), hint


@callback(
    [
        Output("budget-stat-subs", "children"),
        Output("budget-stat-subs-sub", "children"),
        Output("budget-stat-subs-cost", "children"),
        Output("budget-stat-subs-cost-sub", "children"),
        Output("budget-subscription-table", "children"),
    ],
    [
        Input("budget-tabs", "value"),
        Input("budget-subscription-active", "checked"),
    ],
)
@require_login
def update_subscriptions(tab, active_only):
    """Update the recurring charges."""
    _require_open("subscriptions", tab)
    bdgt = get_budget()
    subs = bdgt.identify_subscriptions(tx_df=get_tx(bdgt), active_only=active_only)
    subs["monthly_cost"] = subs["Amount Mean"] * 30.44 / subs["Mean Interval (Days)"]
    subs["Last Date"] = pd.to_datetime(subs["Last Date"]).dt.strftime("%Y-%m-%d")
    subs["Active"] = subs["Active"].map({True: "yes", False: "no"})
    subs = subs.sort_values("monthly_cost", ascending=False)

    active = subs[subs["Active"] == "yes"]
    return [
        str(len(active)),
        f"{len(subs) - len(active)} inactive shown" if not active_only else "active",
        ui.money(active["monthly_cost"].sum()),
        f"{ui.money(active['monthly_cost'].sum() * 12)} per year",
        ui.ag_grid(
            "budget-subscription-grid",
            subs,
            SUBSCRIPTION_COLUMNS,
            page_size=ui.PAGE_SIZE,
        ),
    ]


@callback(
    [
        Output("budget-labeled-year", "data"),
        Output("budget-labeled-sub", "children"),
        Output("budget-labeled-table", "children"),
    ],
    [
        Input("budget-tabs", "value"),
        Input("budget-labeled-year", "value"),
    ],
)
@require_login
def update_labeled_subscriptions(tab, year):
    """Update the charges labeled as a subscription in the selected year."""
    _require_open("subscriptions", tab)
    tx_df = get_tx(get_budget())
    dates = tx_df.loc[tx_df["label"] == SUBSCRIPTION_LABEL, "date"]
    # the current year is the default, so keep it when it has no charges yet
    years = sorted({*dates.dt.year, pd.Timestamp.now().year}, reverse=True)

    subs = labeled_subscriptions(tx_df, int(year))
    total = ui.money(subs["total"].sum())
    subs["last_date"] = subs["last_date"].dt.strftime("%Y-%m-%d")
    return [
        [str(y) for y in years],
        f"{total} across {len(subs)} subscriptions labeled “{SUBSCRIPTION_LABEL}”",
        ui.ag_grid(
            "budget-labeled-grid", subs, LABELED_COLUMNS, page_size=ui.PAGE_SIZE
        ),
    ]


@callback(
    [
        Output("budget-stat-assets", "children"),
        Output("budget-stat-assets-sub", "children"),
        Output("budget-stat-debts", "children"),
        Output("budget-stat-debts-sub", "children"),
        Output("budget-stat-networth", "children"),
        Output("budget-stat-networth-sub", "children"),
        Output("budget-assets-table", "children"),
        Output("budget-assets-chart", "figure"),
        Output("budget-loans-table", "children"),
    ],
    [
        Input("budget-tabs", "value"),
        Input("budget-assets-update", "n_clicks"),
    ],
)
@require_login
def update_net_worth(tab, update_clicks):
    """Update the assets, debts, and net worth."""
    _require_open("networth", tab)
    user = current_user.get_id()
    if ctx.triggered_id == "budget-assets-update":
        logger.info("updating asset values")
        assets.update_asset_info(config_path=CONFIG_FILE, db_write=True)

    engine = database.get_engine(CONFIG_FILE)
    asset_df, asset_history = assets.get_asset_dfs(engine=engine, user=user)
    asset_df = asset_df.drop(index="total", errors="ignore")
    asset_history = asset_history.drop(index="total", errors="ignore")
    loan_df = loans.get_loan_df(config_path=CONFIG_FILE, engine=engine, user=user)
    loan_df = loan_df.drop(index="total", errors="ignore")

    total_assets = asset_df["value"].sum()
    total_debts = loan_df["current_loan"].sum()
    net_worth = total_assets - total_debts
    asset_df = asset_df.sort_values("value", ascending=False).assign(
        date=lambda df: df["date"].astype(str)
    )

    return [
        ui.money(total_assets),
        f"{len(asset_df)} assets",
        ui.money(total_debts),
        f"{len(loan_df)} debts",
        ui.colored(ui.money(net_worth), net_worth),
        "assets minus debts",
        ui.ag_grid("budget-assets-grid", asset_df, ASSET_COLUMNS),
        create_asset_figure(asset_history[asset_history["asset"] != "checking"]),
        ui.ag_grid("budget-loans-grid", loan_df, LOAN_COLUMNS),
    ]


@callback(
    Output("loan-calc-output", "children"),
    Input("loan-calc-button", "n_clicks"),
    [
        State("loan-calc-loan-amount", "value"),
        State("loan-calc-interest", "value"),
        State("loan-calc-payments-left", "value"),
        State("loan-calc-payment-amount", "value"),
    ],
    prevent_initial_call=True,
)
@require_login
def update_loan_calc(n_clicks, loan_amount, annual_rate, payments, payment):
    """Solve the loan for the value left blank."""
    values = {
        "interest rate": annual_rate,
        "payments": payments,
        "monthly payment": payment,
    }
    missing = [name for name, value in values.items() if value is None]
    if loan_amount is None or len(missing) != 1:
        return dbc.Alert(
            "Enter the loan amount and leave exactly one other value blank.",
            color="warning",
        )

    # the loan functions use the rate per monthly payment
    rate = None if annual_rate is None else annual_rate / 100 / 12
    solved = missing[0]
    if rate == 0:
        # without interest the balance falls by the payment each month
        if solved == "payments":
            payments = loan_amount / payment
            result = f"{payments:,.1f} months"
        else:
            payment = loan_amount / payments
            result = f"${payment:,.2f}"
    elif solved == "interest rate":
        rate = loans.get_interest_rate(loan_amount, payments, payment)
        result = None if rate is None else f"{rate * 12 * 100:.3f}%"
    elif solved == "payments":
        payments = loans.get_payments_left(
            current_loan=loan_amount, payment_amount=payment, interest_rate=rate
        )
        result = None if payments is None else f"{payments:,.1f} months"
    else:
        payment = loans.get_payment_amount(loan_amount, payments, rate)
        result = None if payment is None else f"${payment:,.2f}"

    if result is None:
        return dbc.Alert(
            "These values can't pay off the loan. Check the payment is more than "
            "the monthly interest.",
            color="danger",
        )

    total_paid = payment * payments
    return [
        dbc.Row(
            [
                _result_tile(solved.capitalize(), result),
                _result_tile("Total paid", f"${total_paid:,.2f}"),
                _result_tile("Total interest", f"${total_paid - loan_amount:,.2f}"),
            ]
        ),
        dcc.Graph(
            figure=create_amortization_figure(loan_amount, rate, payments, payment),
            config={"displaylogo": False},
        ),
    ]


def _result_tile(label: str, value: str) -> dbc.Col:
    return dbc.Col(
        dbc.Card(
            dbc.CardBody(
                [html.Div(label, className="text-muted small"), html.H4(value)]
            )
        ),
        xs=12,
        md=4,
        className="mb-3",
    )
