"""Module for handling assets."""

from typing import TYPE_CHECKING, Optional, Union

import pandas as pd
import plotly.express as px
import sqlalchemy as sa

from folioflex.integrations.plaid import database
from folioflex.portfolio import wrappers
from folioflex.utils import config_helper, custom_logger

pd.options.display.float_format = "{:,.2f}".format

logger = custom_logger.setup_logging(__name__)

if TYPE_CHECKING:
    import plotly.graph_objects as go


def update_asset_info(
    config_path: str,
    asset: Optional[str] = None,
    asset_group: Optional[str] = None,
    db_write: bool = False,
    proxy: Optional[str] = None,
) -> Union[pd.DataFrame, None]:
    """
    Update the value of asset/s.

    Parameters
    ----------
    config_path : str
        The location of the config file.
    asset : str, optional
        The name of the asset.
    asset_group : str, optional
        The name of the asset group.
    db_write : bool, optional
        Whether to write the data to the database.
    proxy : str, optional
        The proxy to use for the request.

    Returns
    -------
    asset_df : DataFrame
        A DataFrame with the asset values

    """
    # initialize variabls
    items = []
    rows = []
    sections = list(config_helper.get_config_options(config_path, "assets").keys())
    sections.remove("users")

    # get list of items
    if asset is None and asset_group is None:
        for section in sections:
            items += list(
                config_helper.get_config_options(config_path, "assets", section).keys()
            )
    elif asset and asset_group is None:
        items.append(asset)
    elif asset is None and asset_group:
        items = list(
            config_helper.get_config_options(config_path, "assets", asset_group).keys()
        )
    else:
        logger.error("Please provide either an asset or an asset group.")
        return None
    logger.info(f"Getting the value of assets: {', '.join(items)}")

    # process each asset
    for item in items:
        for section in sections:
            if item in config_helper.get_config_options(config_path, "assets", section):
                asset_group = section
                break
        if asset_group == "cars":
            params = config_helper.get_config_options(
                config_path, "assets", "cars", item
            )
            value = wrappers.KBB().get_value(params, proxy=proxy)
        elif asset_group == "houses":
            params = config_helper.get_config_options(
                config_path, "assets", "houses", item
            )
            value = wrappers.Zillow().get_value(params)
        else:
            logger.error(f"Asset group '{asset_group}' not found.")
            return None
        rows.append(
            {
                "date": pd.Timestamp.now().date(),
                "asset": item,
                "value": value,
                "params": params,
            }
        )

    asset_df = pd.DataFrame(rows)
    asset_df = asset_df.dropna(subset=["value"])  # drop rows with missing values
    logger.info(f"found {len(asset_df)} assets")
    if db_write:
        engine = database.Engine(config_path)
        engine.write_table(
            table_name="ffx_assets",
            df=asset_df,
            avoid_dups=["date", "asset"],
            dtype={"params": sa.types.JSON},
        )

    return asset_df


def get_asset_df(
    engine: database.Engine,
    current: bool = True,
    user: Optional[str] = None,
    config_path: str = "config.yml",
) -> pd.DataFrame:
    """
    Get the asset df.

    Parameters
    ----------
    engine : ffx engine
        The engine to connect to the database. Used for reading the asset table.
    current : bool, optional
        Whether to get only the most recent value of the asset instead of all values.
    user : str, optional
        The name of the user. Used to only get assets related to the user.
    config_path : str, optional
        The location of the config file. Used if the user is provided.


    Returns
    -------
    asset_df : pd.DataFrame
        A dataframe with the asset info.

    """
    current_df, history_df = get_asset_dfs(engine, user=user, config_path=config_path)
    return current_df if current else history_df


def get_asset_dfs(
    engine: database.Engine,
    user: Optional[str] = None,
    config_path: str = "config.yml",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Get the current and historical asset dfs with one read of the database.

    Parameters
    ----------
    engine : ffx engine
        The engine to connect to the database. Used for reading the asset table.
    user : str, optional
        The name of the user. Used to only get assets related to the user.
    config_path : str, optional
        The location of the config file. Used if the user is provided.

    Returns
    -------
    current_df : pd.DataFrame
        The most recent value of each asset, with a total row.
    history_df : pd.DataFrame
        All values of each asset, with a total row.

    """
    # read in the asset table, filtered by user in the query
    query = "SELECT date, asset, value FROM ffx_assets"
    query_params = {}
    if user:
        user_assets = (
            config_helper.get_config_options(config_path, "assets", "users").get(user)
            or []
        )
        query += " WHERE asset = ANY(:assets)"
        query_params["assets"] = list(user_assets)
    with engine.engine.connect() as conn:
        asset_df = pd.read_sql(sa.text(query), conn, params=query_params)
    asset_df["date"] = pd.to_datetime(asset_df["date"]).dt.date

    # add in the checking account
    checking_value = get_checking_value(engine, user=user)
    checking_df = pd.DataFrame(
        {
            "date": [pd.Timestamp.now().date()],
            "asset": ["checking"],
            "value": [checking_value],
        }
    )
    history_df = pd.concat([asset_df, checking_df], ignore_index=True)

    # only get the current value of the assets
    current_df = (
        history_df.sort_values(by="date", ascending=False)
        .groupby("asset")
        .first()
        .reset_index()
    )

    # sort and total
    current_df = _sort_and_total(current_df)
    history_df = _sort_and_total(history_df)

    return current_df, history_df


def _sort_and_total(df: pd.DataFrame) -> pd.DataFrame:
    """Sort by date descending and append a total row."""
    df = df.sort_values(by="date", ascending=False)
    df.loc["total"] = df.select_dtypes("number").sum()
    return df


def get_checking_value(engine: database.Engine, user: Optional[str] = None) -> float:
    """
    Get the value of the checking account.

    Parameters
    ----------
    engine : ffx engine
        The engine to connect to the database.
    user : str, optional
        The name of the user.

    Returns
    -------
    checking_value : float
        The value of the checking account.

    """
    checking_value = engine.get_account_balance("checking", username=user)

    return checking_value


def create_asset_table(engine: database.Engine) -> None:
    """
    Create a table of assets from the data source.

    Parameters
    ----------
    engine : ffx engine
        The engine to connect to the database.

    """
    # the table structure
    table_name = "ffx_assets"
    columns = [
        sa.Column("idx", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("date", sa.Date),
        sa.Column("asset", sa.String),
        sa.Column("value", sa.Float),
        sa.Column("params", sa.String),
        sa.UniqueConstraint("date", "asset", name="uix_date_asset"),
    ]
    engine.create_table(table_name, columns)


def display_asset_trend(asset_df: pd.DataFrame) -> "go.Figure":
    """
    Display the asset trend.

    Parameters
    ----------
    asset_df : DataFrame
        The asset DataFrame.

    Returns
    -------
    fig : Figure
        The asset trend figure.

    """
    # create line chart
    fig = px.line(
        asset_df,
        x="date",
        y="value",
        color="asset",
        title="Asset Trend",
        labels={"date": "Date", "value": "Value"},
    )

    return fig
