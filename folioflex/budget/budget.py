"""
Create a budget class that will provide methods to analyze a budget.

The initialization will take in a config file that will provide the budget
information.

Some methods that are included are:
    - get_transactions: Gets the transactions for the budget.
    - modify_transactions: Modifies the transactions for the budget.
    - budget_view: Provides a view of categories and their budget status.
    - display_budget_view: Displays a view of budgets in plotly.
    - display_income_view: Displays a view of income and expenses in plotly.
"""

import re
import threading
import time
from typing import TYPE_CHECKING, Any, List, Optional

import emoji
import numpy as np
import pandas as pd
import plotly.express as px

from folioflex.integrations.plaid import database
from folioflex.utils import config_helper, custom_logger

logger = custom_logger.setup_logging(__name__)

# cache of get_transactions results: (config_path, user) -> (time, data version, df)
_tx_cache: dict[tuple, tuple[float, int, pd.DataFrame]] = {}
_tx_cache_lock = threading.Lock()

if TYPE_CHECKING:
    import plotly.graph_objects as go


class Budget:
    """
    A class to represent a budget.

    Parameters
    ----------
    config_path : str
        the location of the config file
    budget : str
        the name of the budget to analyze

    """

    def __init__(
        self,
        config_path: str,
        budget: str,
    ) -> None:
        """Initialize the Portfolio class."""
        logger.info("Initializing Budget class.")
        self.config_path = config_path
        self.config_dict = config_helper.get_config_options(
            config_path, "budgets", budget
        )
        self.budgets = self.config_dict["budgets"]
        self.default = self.config_dict["default"]
        self.zero_txs = self.config_dict["zero_out"]
        self.budget = budget
        self.model = self.config_dict.get("model", None)

    def get_transactions(
        self,
        engine: Optional[Any] = None,
        user: Optional[str] = None,
        cache_ttl: float = 0,
    ) -> pd.DataFrame:
        """
        Get the transactions for the budget.

        The transactions come from a database that uses Plaid to be populated.

        Parameters
        ----------
        engine : SQLAlchemy engine
            The engine to connect to the database.
        user : str, optional
            The user to get the transactions for.
        cache_ttl : float, optional
            Seconds a cached result can be reused for. The cache is also dropped
            when this process writes to the database. 0 disables the cache.

        Returns
        -------
        tx_df : DataFrame
            The transactions for the budget.
                - id: transaction id
                - plaid_institution_id: institution id
                - official_name: institution name
                - date: date of transaction
                - name: description of transaction
                - amount: amount of transaction
                - category: category of transaction determined by account
                - primary_category: category of transaction determined by plaid
                - detailed_category: subcategory of transaction determined by plaid
                - pending: whether the transaction is pending
                - type: type of transaction
                - label: label of transaction that is determined by user

        """
        if user is None:
            user = self.config_dict.get("user", None)

        # reuse the cached transactions if fresh and no writes since
        cache_key = (str(self.config_path), user)
        if cache_ttl > 0:
            with _tx_cache_lock:
                cached = _tx_cache.get(cache_key)
            if (
                cached
                and time.monotonic() - cached[0] < cache_ttl
                and cached[1] == database.data_version()
            ):
                logger.info("Getting transactions from cache.")
                return cached[2].copy()

        if engine is None:
            engine = database.get_engine(self.config_path)
        version = database.data_version()
        logger.info("Getting transactions.")
        # creating a dataframe of transactions that include
        # the account name, item name, and transaction name
        user_df = engine.read_table("users_table")
        item_df = engine.read_table("items_table")
        account_df = engine.read_table("accounts_table")
        tx_df = engine.read_table("transactions_table")
        # creating a grouped dataset
        tx_df = pd.merge(
            tx_df,
            account_df[["id", "official_name", "item_id"]],
            left_on="account_id",
            right_on="id",
            how="left",
            suffixes=[None, "_tmp"],
        )
        tx_df = tx_df.drop(columns=["id_tmp"])
        tx_df = pd.merge(
            tx_df,
            item_df[["id", "plaid_institution_id", "user_id"]],
            left_on="item_id",
            right_on="id",
            how="left",
            suffixes=[None, "_tmp"],
        )
        tx_df = tx_df.drop(columns=["id_tmp"])
        tx_df = pd.merge(
            tx_df,
            user_df[["id", "username"]],
            left_on="user_id",
            right_on="id",
            how="left",
            suffixes=[None, "_tmp"],
        )
        tx_df = tx_df.drop(columns=["id_tmp"])
        if user is not None:
            tx_df = tx_df[tx_df["username"] == user]
        tx_df = tx_df[
            [
                "id",
                "plaid_institution_id",
                "official_name",
                "date",
                "name",
                "amount",
                "category",
                "primary_category",
                "detailed_category",
                "pending",
                "type",
                "label",
            ]
        ].sort_values(by="date", ascending=False)
        tx_df["month"] = tx_df["date"].dt.strftime("%Y-%m")

        logger.info(f"Number of transactions: {len(tx_df)}")
        logger.info(
            f"Number of transactions that are pending: "
            f"{len(tx_df[tx_df['pending'] == True])}"
        )

        if cache_ttl > 0:
            with _tx_cache_lock:
                _tx_cache[cache_key] = (time.monotonic(), version, tx_df.copy())

        return tx_df

    def get_labels(self, engine: Optional[Any] = None) -> List[str]:
        """
        Get the distinct labels of the budget's non-pending transactions.

        Parameters
        ----------
        engine : SQLAlchemy engine
            The engine to connect to the database.

        Returns
        -------
        labels : list
            The sorted distinct labels.

        """
        if engine is None:
            engine = database.get_engine(self.config_path)
        return engine.get_labels(username=self.config_dict.get("user", None))

    def modify_transactions(
        self, tx_df: pd.DataFrame, columns_to_zero: Optional[List[str]] = None
    ) -> pd.DataFrame:
        """
        Modify the transactions for the budget.

        The modifications include:
          - Zero out the amount for the given columns
          - Extract the text between quotes
          - Preprocess the emoji in the text
          - Remove the pending transactions.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions for the budget.
        columns_to_zero : list
            The columns to zero out the amount for.

        Returns
        -------
        tx_df : DataFrame
            The modified transactions for the budget.

        """
        if columns_to_zero is None:
            columns_to_zero = self.zero_txs

        logger.info(f"Zeroing out amount for columns: {columns_to_zero}")
        tx_df = self.modify_zero_out_amount(tx_df, columns=columns_to_zero)
        logger.info("Extracting quoted text.")
        tx_df["name"] = tx_df["name"].apply(self.modify_extract_quoted_text)
        logger.info("Preprocessing emoji.")
        tx_df["name"] = tx_df["name"].apply(self.modify_preprocess_emoji)
        logger.info("Removing pending transactions.")
        tx_df = self.modify_remove_pending(tx_df)

        # if labels are not assigned create warning
        unassigned_labels = tx_df[tx_df["label"].isnull()]
        if len(unassigned_labels) > 0:
            logger.warning(
                f"Number of transactions without label assigned: "
                f"{len(unassigned_labels)} out of {len(tx_df)}"
            )
        else:
            logger.info(
                f"Number of transactions without label assigned: "
                f"{len(unassigned_labels)} out of {len(tx_df)}"
            )

        return tx_df

    def modify_zero_out_amount(
        self, tx_df: pd.DataFrame, columns: List[str]
    ) -> pd.DataFrame:
        """
        Zero out the amount for the given columns.

        Transactions such as transfers and credit card payments should not be
        included in the budget.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions for the budget.
        columns : list
            The columns to zero out the amount for.

        Returns
        -------
        tx_df : DataFrame
            The transactions with the amount zeroed out for the given columns.

        """
        condition = tx_df["label"].isin(columns)
        tx_df["amount"] = np.where(condition, 0, tx_df["amount"])
        return tx_df

    def modify_extract_quoted_text(self, column: str) -> str:
        """
        Extract the text between quotes.

        Parameters
        ----------
        column : str
            The column to extract the text from.

        Returns
        -------
        str
            The text between quotes.

        """
        quote_pattern = r'"([^"]*)"'
        match = re.search(quote_pattern, column)
        return match.group(1) if match else column

    def modify_preprocess_emoji(self, text: str) -> str:
        """
        Preprocess the emoji in the text.

        Parameters
        ----------
        text : str
            The text to preprocess.

        Returns
        -------
        str
            The text with the emoji preprocessed.

        """
        text_with_emoji = emoji.demojize(text, delimiters=(" ", " "))
        text_with_spaces = re.sub(
            r"(?<=\w)( :[a-zA-Z_]+:)(?=\w)", r" \1 ", text_with_emoji
        )
        return text_with_spaces

    def modify_remove_pending(self, tx_df: pd.DataFrame) -> pd.DataFrame:
        """
        Remove the pending transactions.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions for the budget.

        Returns
        -------
        tx_df : DataFrame
            The transactions with the pending transactions removed.

        """
        tx_df = tx_df[tx_df["pending"] == False]

        return tx_df

    def modify_custom_categorize(row: pd.Series) -> str:
        """
        Categorize the transaction.

        This is just used as an example of how to create a custom categorization
        function.

        Parameters
        ----------
        row : Series
            The row to categorize.

        Returns
        -------
        str
            The category of the transaction.

        """
        if "Test" in row["name"]:
            return "Test Category"
        if row["primary_category"] == "TRANSFER_OUT":
            return "Outgoing Transfer"
        if row["detailed_category"] == "TRANSFER_IN_ACCOUNT_TRANSFER":
            return "Incoming Transfer"
        return "OTHER"

    def modify_amazon_purchase_desc(
        self, tx_df: pd.DataFrame, amazon_tx: pd.DataFrame
    ) -> pd.DataFrame:
        """
        Update database with Amazon purchase descriptions.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to update.
        amazon_tx : DataFrame
            The transactions that are Amazon purchases.

        Returns
        -------
        amazon_df : DataFrame
            The transactions with the Amazon purchase descriptions updated.

        """
        # get the transactions that are from amazon
        tx_df = tx_df[tx_df["name"].str.contains("amazon", case=False)]
        amazon_tx = amazon_tx.copy()
        amazon_tx = amazon_tx[["date", "amount", "product_name"]]

        # add amazon purchase descriptions
        amazon_df = pd.merge_asof(
            tx_df.sort_values("date"),
            amazon_tx.sort_values("date"),
            on="date",
            by="amount",
            tolerance=pd.Timedelta("10d"),
            direction="nearest",
        )
        amazon_df = amazon_df.sort_values("date", ascending=False)

        # remove duplicates and remove rows with amazon description
        rows = len(amazon_df)
        amazon_df = amazon_df.drop_duplicates(keep="first")
        removed = rows - len(amazon_df)
        if removed > 0:
            logger.warning(f"there were {removed} duplicate rows.")
        amazon_df = amazon_df[
            amazon_df["product_name"].notna() & (amazon_df["product_name"] != "")
        ]

        # remove items where the amazon description has already been updated
        amazon_df = amazon_df[amazon_df["name"] != amazon_df["product_name"]]

        # update description
        logger.info(f"updated `{len(amazon_df)}` transactions.")
        amazon_df["name"] = amazon_df["product_name"]
        amazon_df = amazon_df.drop(columns=["product_name"])

        return amazon_df

    def identify_subscriptions(
        self,
        tx_df: pd.DataFrame,
        active_only: bool = True,
        as_of: Optional[Any] = None,
        active_grace: float = 1.5,
    ) -> pd.DataFrame:
        """
        Identify possible subscriptions in the transactions.

        The subscriptions are identified by the name and also the amount. If
        the amount is similar for multiple transactions, and there are at least
        a set amount of transcations, then it is likely a subscription.

        A subscription is active if its days_since_last_charge is more recent
        than the mean interval * grace.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to identify subscriptions for.
        active_only : bool
            Whether to drop subscriptions that are no longer being charged.
        as_of : str or datetime, optional
            The date to measure activity against. Defaults to the most recent
            transaction in `tx_df`.
        active_grace : float
            How many billing intervals a subscription may go unpaid before it
            counts as inactive, e.g. 1.5 lets a monthly subscription run about
            two weeks late.

        Returns
        -------
        subscriptions : DataFrame
            The subscriptions identified in the transactions.

        """
        # default values
        min_transactions = 3
        interval_std_threshold = 5
        amount_std_threshold = 0.1
        columns = [
            "Description",
            "Occurrences",
            "Mean Interval (Days)",
            "Amount Mean",
            "Amount Std Dev",
            "Last Date",
            "Last Amount",
            "Days Since Last",
            "Active",
        ]

        tx_df = tx_df.copy()
        tx_df["date"] = pd.to_datetime(tx_df["date"])
        as_of = tx_df["date"].max() if as_of is None else pd.to_datetime(as_of)

        # group data by name
        grouped_df = tx_df.groupby("name")

        # identify subscriptions
        subscriptions = []
        for name, name_df in grouped_df:
            if len(name_df) < min_transactions:
                continue

            # get_transactions returns newest first, so sort before diffing
            group = name_df.sort_values("date")

            # calculating the intervals and ensure they are regular
            intervals = group["date"].diff().dropna().dt.days
            regular = intervals.std() <= interval_std_threshold

            # calculate the amount and ensure it is consistent
            amount_mean = group["amount"].mean()
            if amount_mean == 0:
                continue
            # abs() so that a refund (negative mean) cannot flip the ratio
            # negative and pass the threshold no matter how much it varies
            relative_std = group["amount"].std() / abs(amount_mean)
            consistent_amount = relative_std <= amount_std_threshold

            if not (regular and consistent_amount):
                continue

            # a subscription in inactive if the last charge is more than
            # the mean_interval * grace
            mean_interval = intervals.mean()
            last_date = group["date"].iloc[-1]
            last_amount = group["amount"].iloc[-1]
            days_since_last = (as_of - last_date).days

            subscriptions.append(
                {
                    "Description": name,
                    "Occurrences": len(group),
                    "Mean Interval (Days)": mean_interval,
                    "Amount Mean": amount_mean,
                    "Amount Std Dev": group["amount"].std(),
                    "Last Date": last_date,
                    "Last Amount": last_amount,
                    "Days Since Last": days_since_last,
                    "Active": days_since_last <= mean_interval * active_grace,
                }
            )

        # columns are set so that a sort doesn't raise an error
        subscriptions_df = pd.DataFrame(subscriptions, columns=columns)
        if active_only:
            subscriptions_df = subscriptions_df[subscriptions_df["Active"].astype(bool)]
        subscriptions_df = subscriptions_df.sort_values(
            by="Occurrences", ascending=False
        )

        return subscriptions_df

    def budget_view(
        self,
        tx_df: pd.DataFrame,
        target_date: str,
        exclude_labels: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        Provide a view of categories and their budget status.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to view budget status for.
        target_date : str
            The date to view budget status for. Format: YYYY-MM.
        exclude_labels : list
            The labels to exclude from the budget view.

        Returns
        -------
        budget_df : DataFrame
            The budget status for each category.

        """
        budgets = self.config_dict["budgets"]
        if exclude_labels is not None:
            tx_df = tx_df[~tx_df["label"].isin(exclude_labels)]
            budgets = {k: v for k, v in budgets.items() if k not in exclude_labels}

        # grouping transactions
        grouped_transactions = (
            tx_df[tx_df["date"].dt.to_period("M") == target_date]
            .groupby("label")["amount"]
            .sum()
            .reset_index()
            .sort_values("amount", ascending=True)
        )

        # adding in the budget
        unused_keys = set(budgets.keys()) - set(grouped_transactions["label"])
        unused_keys_df = pd.DataFrame({"label": list(unused_keys)})
        grouped_transactions = pd.concat(
            [grouped_transactions, unused_keys_df], ignore_index=True
        )
        grouped_transactions = grouped_transactions.fillna(0)
        grouped_transactions["budget"] = grouped_transactions["label"].map(budgets)
        grouped_transactions["budget"] = grouped_transactions["budget"].fillna(
            float(self.config_dict["default"])
        )

        # providing a total
        totals = grouped_transactions.sum(numeric_only=True).to_frame().T
        totals["label"] = "TOTAL"
        budget_df = pd.concat([grouped_transactions, totals], ignore_index=True)

        # flipping the sign if the budget is negative and switching back
        # after the calculations
        budget_df["budget_flag"] = np.where(budget_df["budget"] < 0, -1, 1)
        for column in ["budget", "amount"]:
            budget_df[column] = budget_df[column] * budget_df["budget_flag"]
        budget_df["amount_diff"] = budget_df["budget"] - budget_df["amount"]

        # calculating the amount remaining or over budget that has been spent
        budget_df["remaining_budget"] = budget_df.apply(
            lambda row: (
                min(row["budget"], row["amount_diff"]) if row["amount_diff"] >= 0 else 0
            ),
            axis=1,
        )
        budget_df["over_budget"] = budget_df["amount_diff"].apply(
            lambda x: -x if x < 0 else 0
        )
        budget_df["amount_up_to_budget"] = budget_df.apply(
            lambda row: row["amount"] if row["amount_diff"] >= 0 else row["budget"],
            axis=1,
        )

        # flipping the sign back
        for column in [
            "amount",
            "amount_up_to_budget",
            "budget",
            "over_budget",
            "remaining_budget",
        ]:
            budget_df[column] = budget_df[column] * budget_df["budget_flag"]

        # sort values
        budget_df = budget_df.sort_values(
            by=["budget", "label"], ascending=[True, False]
        )

        return budget_df

    def display_budget_view(self, budget_df: pd.DataFrame) -> "go.Figure":
        """
        Display the budget view as a bar chart.

        Parameters
        ----------
        budget_df : DataFrame
            The budget table to visualize.

        Returns
        -------
        fig : Figure
            The budget view as a bar chart.

        """
        colors = ["blue", "red", "lightgray"]
        fig = px.bar(
            budget_df,
            x=["amount_up_to_budget", "over_budget", "remaining_budget"],
            y="label",
            orientation="h",
            title="Expenses vs. Budget by Category",
            labels={"value": "value", "label": "label"},
            color_discrete_sequence=colors,
            hover_data=["amount", "budget"],
        )

        fig.update_layout(height=600)
        return fig

    def display_income_view(self, tx_df: pd.DataFrame) -> "go.Figure":
        """
        Display the income view as a line chart.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to view income status for.

        Returns
        -------
        fig : Figure
            The budget view as a bar chart.

        """
        # calculate income, expense, net
        income_df = (
            tx_df[tx_df["label"] == "income"]
            .groupby(["month"])["amount"]
            .sum()
            .reset_index()
        )
        income_df["category"] = "income"
        expenses_df = (
            tx_df[tx_df["label"] != "income"]
            .groupby(["month"])["amount"]
            .sum()
            .reset_index()
        )
        expenses_df["category"] = "expense"
        net_df = tx_df.groupby(["month"])["amount"].sum().reset_index()
        net_df["category"] = "net"

        # group data
        grouped_data = pd.concat([income_df, expenses_df, net_df])

        # plotting
        fig = px.line(
            grouped_data,
            x="month",
            y="amount",
            color="category",
            title="Monthly Income and Expenses",
            labels={"month": "Month", "amount": "Amount", "category": "Category"},
            color_discrete_map={
                "net": "#007BFF",  # Blue
                "expense": "#ffb3b3",  # Red
                "income": "#79d2a6",  # Green
            },
        )
        fig.add_hline(y=0, line_dash="dash", line_color="gray", opacity=0.7)
        for trace in fig.data:
            if trace.name == "net":
                trace.visible = True
            else:
                trace.visible = "legendonly"

        return fig

    def display_compare_expenses_view(
        self,
        tx_df: pd.DataFrame,
        target_date: Optional[str] = None,
        avg_months: int = 12,
    ) -> "go.Figure":
        """
        Display the compare expenses view as a line chart.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to view income status for.
        target_date : str
            The date to view budget status for. Format: YYYY-MM.
        avg_months : int
            The number of months to average over for a comparison.

        Returns
        -------
        fig : Figure
            The budget view as a line chart.

        """
        if target_date is None:
            target_date = tx_df["date"].max().strftime("%Y-%m")

        # Set the current month and prior month
        current_month = target_date
        prior_month = (
            pd.to_datetime(current_month) - pd.DateOffset(months=1)
        ).strftime("%Y-%m")

        # remove income transactions
        tx_df = tx_df[~tx_df["label"].isin(["income"])].sort_values(
            by="date", ascending=True
        )

        # Filter data for the current and prior months
        current_month_data = (
            tx_df[tx_df["date"].dt.to_period("M") == current_month]
            .groupby(tx_df["date"].dt.day)["amount"]
            .sum()
            .cumsum()
            .reset_index()
        )
        prior_month_data = (
            tx_df[tx_df["date"].dt.to_period("M") == prior_month]
            .groupby(tx_df["date"].dt.day)["amount"]
            .sum()
            .cumsum()
            .reset_index()
        )
        current_month_data["name"] = "Current Month"

        lookback_data = tx_df[
            (tx_df["date"] < pd.to_datetime(current_month))
            & (
                tx_df["date"]
                >= (pd.to_datetime(current_month) - pd.DateOffset(months=avg_months))
            )
        ]
        lookback_data_sum = (
            lookback_data.groupby(lookback_data["date"])["amount"].sum().reset_index()
        )

        lookback_data_sum = (
            lookback_data_sum.groupby(lookback_data_sum["date"].dt.day)["amount"]
            .mean()
            .cumsum()
            .reset_index()
        )

        # Plotting
        fig = px.line(
            current_month_data,
            x="date",
            y="amount",
            title="Cumulative Spending Comparison",
            labels={"date": "Day", "amount": "Cumulative Spending"},
            color_discrete_sequence=["orange"],
            color="name",
        )
        fig.add_scatter(
            x=prior_month_data["date"],
            y=prior_month_data["amount"],
            mode="lines",
            name="Prior Month",
            line={"color": "peachpuff"},
        )
        fig.add_scatter(
            x=lookback_data_sum["date"],
            y=lookback_data_sum["amount"],
            mode="lines",
            name=f"Average {avg_months}-Month",
            line={"color": "gray"},
        )

        return fig

    def display_category_trend(self, tx_df: pd.DataFrame, category: str) -> "go.Figure":
        """
        Display the category trend view as a bar chart.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to view income status for.
        category : str
            The category to view the trend for.

        Returns
        -------
        fig : Figure
            The category trend view as a line chart.

        """
        # filter data for category
        category_df = tx_df[tx_df["label"] == category]
        category_df = category_df.groupby(["month"])["amount"].sum().reset_index()
        if len(category_df) == 0:
            logger.warning(f"No transactions found for category: {category}")
            return None

        # budgets
        category_budget = self.budgets.get(category, 0)
        average_budget = category_df["amount"].mean()
        twelve_month_avg = category_df["amount"].rolling(window=12).mean()

        # create bar chart
        fig = px.bar(
            category_df,
            x="month",
            y="amount",
            title=f"'{category}' Spending Trend",
            labels={"month": "Month", "amount": "Amount"},
            color_discrete_sequence=["blue"],
        )

        # add budget line
        fig.add_scatter(
            x=category_df["month"],
            y=[category_budget] * len(category_df),
            mode="lines",
            line={"color": "red", "dash": "dash"},
            name="Budget",
        )

        # add average line
        fig.add_scatter(
            x=category_df["month"],
            y=[average_budget] * len(category_df),
            mode="lines",
            line={"color": "black", "dash": "dash"},
            name="Average",
        )

        # add 12 month average line
        fig.add_scatter(
            x=category_df["month"],
            y=twelve_month_avg,
            mode="lines",
            line={"color": "green", "dash": "dash"},
            name="12-Month Average",
        )

        return fig

    def category_tx_view(
        self,
        tx_df: pd.DataFrame,
        target_date: str,
        category: str,
        columns: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        Display the transactions view as a table.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to view.
        target_date : str
            The date to view transactions for. Format: YYYY-MM.
        category : str
            The category to view transactions for.
        columns : list (optional)
            The columns to view in the table.

        Returns
        -------
        cat_tx_df : DataFrame
            The category of transactions view as a table.

        """
        if columns is None:
            columns = [
                "date",
                "amount",
                "name",
                "label",
                "official_name",
            ]

        cat_tx_df = tx_df[
            (tx_df["date"].dt.to_period("M") == target_date)
            & (tx_df["label"].str.contains(category))
        ].sort_values(by="date", ascending=False)
        cat_tx_df = cat_tx_df[columns]
        return cat_tx_df

    def update_db_column(
        self,
        tx_df: pd.DataFrame,
        engine: Optional[Any] = None,
        label_column: str = "label",
        database_column: str = "label",
    ) -> None:
        """
        Update the label in the database.

        Parameters
        ----------
        tx_df : DataFrame
            The transactions to update the label for.
        engine : SQLAlchemy engine
            The engine to connect to the database.
        label_column : str
            The column in the DataFrame that will be used to update the label.
        database_column : str
            The column in the database that will be updated.

        Returns
        -------
        None

        """
        if engine is None:
            engine = database.get_engine(self.config_path)
        logger.info(f"Updating `{database_column}` in database.")

        # filter the table
        tx_df = tx_df[[label_column, "id"]]

        tx_df = tx_df.rename(columns={label_column: database_column})
        engine.bulk_update(
            tx_df=tx_df, table_name="transactions_table", where_column="id"
        )

        logger.info(f"Rows updated: {len(tx_df)}")
