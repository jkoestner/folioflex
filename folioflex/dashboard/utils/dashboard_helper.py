"""
Utilities for app.

Provides functions for common used functions in app.
"""

import datetime

from dash import dash_table, html

from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)


def make_dash_table(df):
    """Return a dash definition of an HTML table for a Pandas dataframe."""
    table = []
    for _index, row in df.iterrows():
        html_row = [html.Td([cell]) for cell in row]
        table.append(html.Tr(html_row))
    return table


def unix_time_millis(dt):
    """Convert unix timestamp to seconds."""
    epoch = datetime.datetime.utcfromtimestamp(0)
    return (dt - epoch).total_seconds()


def create_datatable(columns, data):
    """Help function to create a styled DataTable."""
    return dash_table.DataTable(
        columns=columns,
        data=data,
        page_action="native",
        page_size=10,
        style_table={"overflowX": "auto"},
        style_cell={
            "textAlign": "left",
            "padding": "5px",
            "minWidth": "100px",
            "width": "150px",
            "maxWidth": "300px",
            "whiteSpace": "normal",
        },
        style_header={
            "backgroundColor": "rgb(230, 230, 230)",
            "fontWeight": "bold",
        },
        style_data_conditional=[
            {
                "if": {"row_index": "odd"},
                "backgroundColor": "rgb(248, 248, 248)",
            }
        ],
        markdown_options={"html": True},
        sort_action="native",
        filter_action="native",
    )
