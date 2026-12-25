"""
Shared UI building blocks for the dashboard pages.

Provides the colors, stat tiles, skeleton loaders, and AG Grid helpers so pages
look consistent.
"""

import dash_ag_grid as dag
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import pandas as pd
from dash import dcc, html

POSITIVE_COLOR = "#2e7d32"
NEGATIVE_COLOR = "#c62828"
PRIMARY_COLOR = "#1f77b4"
MUTED_COLOR = "#ced4da"
DARK_COLOR = "#212529"
GRID_COLOR = "#adb5bd"


#   _____                          _
#  |  ___|__  _ __ _ __ ___   __ _| |_
#  | |_ / _ \| '__| '_ ` _ \ / _` | __|
#  |  _| (_) | |  | | | | | | (_| | |_
#  |_|  \___/|_|  |_| |_| |_|\__,_|\__|


def money(value: float, signed: bool = False) -> str:
    """Format a dollar value, e.g. $1,234 or +$1,234 when signed."""
    if pd.isna(value):
        return "n/a"
    sign = "-" if value < 0 else ("+" if signed else "")
    return f"{sign}${abs(value):,.0f}"


def pct(value: float, decimals: int = 2) -> str:
    """Format a signed percentage stored as a fraction, e.g. +1.23%."""
    return "n/a" if pd.isna(value) else f"{value:+.{decimals}%}"


def colored(text: str, value: float) -> html.Span:
    """Color text green when the value is positive and red when negative."""
    color = POSITIVE_COLOR if value >= 0 else NEGATIVE_COLOR
    return html.Span(text, style={"color": color})


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def skeleton(child, height: int = 320) -> dcc.Loading:
    """Wrap a component with a skeleton loader."""
    return dcc.Loading(
        child, custom_spinner=dmc.Skeleton(visible=True, h=height, w="100%")
    )


def stat_tile(stat_id: str, label: str, xs: int = 6, lg: int = 3) -> dbc.Col:
    """
    Create a stat tile with a value and a subtitle.

    The value is `stat_id` and the subtitle is `{stat_id}-sub`.
    """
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
        xs=xs,
        lg=lg,
        className="mb-3",
    )


def card(title, body, header_right=None, class_name: str = "mb-4") -> dbc.Card:
    """Create a card with a title and optional component on the right."""
    header = html.H5(title, className="mb-0")
    if header_right is not None:
        header = dbc.Row(
            [dbc.Col(header), dbc.Col(header_right, width="auto")],
            align="center",
        )
    return dbc.Card([dbc.CardHeader(header), dbc.CardBody(body)], className=class_name)


#    ____      _     _
#   / ___|_ __(_) __| |
#  | |  _| '__| |/ _` |
#  | |_| | |  | | (_| |
#   \____|_|  |_|\__,_|


def sign_style() -> dict:
    """Cell style coloring positive values green and negative values red."""
    return {
        "styleConditions": [
            {"condition": "params.value > 0", "style": {"color": POSITIVE_COLOR}},
            {"condition": "params.value < 0", "style": {"color": NEGATIVE_COLOR}},
        ]
    }


def text_col(field: str, header: str, **kwargs) -> dict:
    """Column definition for text."""
    return {"field": field, "headerName": header, **kwargs}


def money_col(
    field: str,
    header: str,
    decimals: int = 0,
    signed: bool = False,
    colored: bool = False,
) -> dict:
    """Column definition for a dollar value."""
    sign = "+" if signed else ""
    col = {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {
            "function": (
                f"params.value == null ? '' : "
                f"d3.format('{sign}$,.{decimals}f')(params.value)"
            )
        },
    }
    if signed or colored:
        col["cellStyle"] = sign_style()
    return col


def pct_col(field: str, header: str, signed: bool = True) -> dict:
    """Column definition for a percentage stored as a fraction."""
    fmt = "+.2%" if signed else ".2%"
    col = {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {
            "function": f"params.value == null ? '' : d3.format('{fmt}')(params.value)"
        },
    }
    if signed:
        col["cellStyle"] = sign_style()
    return col


def number_col(field: str, header: str, fmt: str = ",.2f") -> dict:
    """Column definition for a plain number."""
    return {
        "field": field,
        "headerName": header,
        "type": "rightAligned",
        "valueFormatter": {
            "function": f"params.value == null ? '' : d3.format('{fmt}')(params.value)"
        },
    }


def grid_rows(rows: pd.DataFrame, columns: list) -> list[dict]:
    """Get the row data of a grid: only the column fields, missing values as null."""
    fields = [col["field"] for col in columns]
    rows = rows.reindex(columns=fields)
    return rows.astype(object).where(rows.notna(), None).to_dict("records")


# rows per page of a grid, which has to be one of the options of ag grid: 20, 50, 100
PAGE_SIZE = 20


def ag_grid(
    grid_id: str, rows: pd.DataFrame, columns: list, page_size: int = 0, **kwargs
) -> dag.AgGrid:
    """
    Create a styled AG Grid that sizes to its rows.

    Only the fields in `columns` are sent to the browser, with missing values as
    null so the data is valid JSON. A `page_size` of 0 shows every row on one page.
    Other keyword arguments are passed to the grid.
    """
    options = {"domLayout": "autoHeight", "animateRows": False}
    if page_size:
        options |= {"pagination": True, "paginationPageSize": page_size}
    return dag.AgGrid(
        id=grid_id,
        rowData=grid_rows(rows, columns),
        columnDefs=columns,
        defaultColDef={
            "sortable": True,
            "filter": True,
            "resizable": True,
            "minWidth": 100,
        },
        columnSize="responsiveSizeToFit",
        dashGridOptions=options,
        style={"height": None},
        **kwargs,
    )
