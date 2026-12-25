"""Database helper functions for folioflex."""

from functools import lru_cache, wraps

import pandas as pd
import sqlalchemy as sa

from folioflex.utils import config_helper, custom_logger

pd.options.display.float_format = "{:,.2f}".format

logger = custom_logger.setup_logging(__name__)


# incremented on every write through an Engine in this process, so caches of
# database reads can tell when their data is stale
_data_version = 0


def data_version() -> int:
    """
    Get the current data version of this process.

    Returns
    -------
    int
        a counter incremented after every write made through an Engine

    """
    return _data_version


def _writes(method):
    """Mark an Engine method as a write so caches know the data changed."""

    @wraps(method)
    def wrapper(*args, **kwargs):
        global _data_version  # noqa: PLW0603
        try:
            return method(*args, **kwargs)
        finally:
            _data_version += 1

    return wrapper


@lru_cache(maxsize=None)
def get_engine(config_path: str) -> "Engine":
    """
    Get a shared engine for a config path.

    Creating an Engine creates a new connection pool, so long running processes
    such as the dashboard should reuse one engine instead of creating one per request.

    Parameters
    ----------
    config_path : str
        the location of the config file

    Returns
    -------
    Engine
        the shared engine for the config path

    """
    return Engine(config_path)


class Engine:
    """
    A class to create an engine.

    Parameters
    ----------
    config_path : str
       the location of the config file

    """

    def __init__(self, config_path):
        self.config_path = config_path
        self.engine = self._create_engine()
        self.metadata = sa.MetaData()

    def create_table(self, table_name, columns):
        """
        Create a table in the database.

        Parameters
        ----------
        table_name : str
           The name of the table to create.
        columns : list
            A list of SQLAlchemy Column objects defining the table structure.

         example:
         --------
         table_name = 'ffx_assets'
         columns = [
            Column('date', Date),
            Column('asset', String),
            Column('value', Float),
            Column('params', String)
         ]
         engine.create_table(table_name, columns)

        """
        inspector = sa.inspect(self.engine)
        if not inspector.has_table(table_name):
            table = sa.Table(table_name, self.metadata, *columns)
            try:
                table.create(self.engine)
                logger.info(f"Table '{table_name}' created successfully.")
            except sa.exc.SQLAlchemyError as e:
                logger.error(
                    f"An error occurred while creating table '{table_name}': {e}"
                )
        else:
            logger.info(f"Table '{table_name}' already exists.")

    def drop_table(self, table_name):
        """
        Drop a table from the database.

        Parameters
        ----------
        table_name : str
            The name of the table to drop.

        """
        inspector = sa.inspect(self.engine)
        if inspector.has_table(table_name):
            table = sa.Table(table_name, self.metadata, autoload_with=self.engine)
            try:
                table.drop(self.engine)
                logger.info(f"Table '{table_name}' dropped successfully.")
            except sa.exc.SQLAlchemyError as e:
                logger.error(
                    f"An error occurred while dropping table '{table_name}': {e}"
                )
        else:
            logger.info(f"Table '{table_name}' does not exist.")

    def table_exists(self, table_name):
        """
        Check if a table exists in the database.

        Parameters
        ----------
        table_name : str
            The name of the table to check.

        Returns
        -------
        bool
            True if the table exists, False otherwise.

        """
        inspector = sa.inspect(self.engine)
        return inspector.has_table(table_name)

    def read_table(self, table_name):
        """
        Read a table from the database.

        Parameters
        ----------
        table_name : str
              The name of the table to read.

        Returns
        -------
        DataFrame
              The table as a DataFrame.

        """
        if self.table_exists(table_name):
            return pd.read_sql_table(table_name, self.engine)
        else:
            logger.error(f"Table '{table_name}' does not exist.")
            return pd.DataFrame()

    @_writes
    def write_table(
        self, df, table_name, if_exists="append", avoid_dups=None, **kwargs
    ):
        """
        Write a DataFrame to a table in the database.

        Parameters
        ----------
        df : DataFrame
            The DataFrame to write to the table.
        table_name : str
            The name of the table to write to.
        if_exists : str, default 'replace'
            What to do if the table already exists.
            Options are: 'fail', 'replace', 'append'.
        avoid_dups : list, optional
            A list of columns to check for duplicates before inserting.
        kwargs : dict
            Additional keyword arguments to pass to the DataFrame.to_sql method.


        """
        new_df = df
        if avoid_dups:
            existing_df = pd.read_sql_table(table_name, self.engine)
            existing_df["date"] = existing_df["date"].dt.date
            merged_df = df.merge(
                existing_df[avoid_dups], on=avoid_dups, how="left", indicator=True
            )
            new_df = merged_df[merged_df["_merge"] == "left_only"].drop(
                columns=["_merge"]
            )
        if not new_df.empty:
            new_df.to_sql(
                table_name, self.engine, if_exists=if_exists, index=False, **kwargs
            )
            logger.info(f"Inserted {len(new_df)} new rows into table '{table_name}'.")
        else:
            logger.warning(
                "No new rows to insert; all rows already exist in the table."
            )

    @_writes
    def bulk_update(self, tx_df, table_name, where_column):
        """
        Perform a bulk update on the specified table.

        Parameters
        ----------
        tx_df : DataFrame
            The DataFrame containing the data to update.
        table_name : str
            The name of the table to update.
        where_column : str
            The column to use as the WHERE clause.

        """
        logger.debug(
            f"Updating table '{table_name}' on column '{f'b_{where_column}'}'."
        )
        # get table and valid columns then filter
        table = sa.Table(
            table_name, self.metadata, autoload_with=self.engine, schema="public"
        )
        valid_columns = {c.name for c in table.columns}
        tx_df = tx_df.loc[:, tx_df.columns.isin(valid_columns)]
        bind_where_column = f"bind_{where_column}"
        tx_df = tx_df.rename(columns={where_column: bind_where_column})

        # create the update statement
        update_stmt = table.update().where(
            table.c[where_column] == sa.bindparam(bind_where_column)
        )
        tx_dict = tx_df.to_dict(orient="records")

        # execute the update
        with self.engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(update_stmt, tx_dict)
                trans.commit()
            except Exception as e:
                trans.rollback()
                raise e

    @_writes
    def update_labels(self, labels: dict[int, str | None], user_id: int) -> None:
        """
        Update the labels of a user's transactions.

        Nothing is updated when any of the transactions is not the user's.

        Parameters
        ----------
        labels : dict
            The label of each transaction id, None clears the label.
        user_id : int
            The id of the user that owns the transactions.

        """
        query = sa.text(
            """
            UPDATE transactions_table
            SET label = :label
            WHERE id = :id
              AND account_id IN (
                SELECT a.id
                FROM accounts_table a
                JOIN items_table i ON a.item_id = i.id
                WHERE i.user_id = :user_id
              )
            """
        )
        with self.engine.begin() as conn:
            for tx_id, label in labels.items():
                result = conn.execute(
                    query, {"id": int(tx_id), "label": label, "user_id": user_id}
                )
                if result.rowcount != 1:
                    raise ValueError(f"transaction {tx_id} not found for the user")

    def get_user_id(self, username: str) -> int:
        """
        Get the user id for a username.

        Parameters
        ----------
        username : str
            The username.

        Returns
        -------
        user_id : int
            The user id.

        """
        query = "SELECT id FROM users WHERE username = :username"
        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"username": username})
            user_id = result.fetchone()[0]
        return user_id

    def get_item_info(self, plaid_item_id: str) -> dict:
        """
        Get information about an item.

        Parameters
        ----------
        plaid_item_id : str
            The plaid item id.

        Returns
        -------
        item : dict
            The item for the plaid item id.

        """
        logger.debug(f"Getting plaid item for plaid_item_id `{plaid_item_id}`")
        query = "SELECT * FROM items WHERE plaid_item_id = :plaid_item_id"
        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"plaid_item_id": plaid_item_id})
            item = dict(result.mappings().fetchone() or {})
        return item

    def get_account_info(self, plaid_account_id: str) -> dict:
        """
        Get information about an account.

        Parameters
        ----------
        plaid_account_id : str
            The plaid account id.

        Returns
        -------
        account : dict
            The account for the plaid account id.

        """
        logger.debug(f"Getting plaid account for plaid_account_id `{plaid_account_id}`")
        query = "SELECT * FROM accounts WHERE plaid_account_id = :plaid_account_id"
        with self.engine.connect() as conn:
            result = conn.execute(
                sa.text(query), {"plaid_account_id": plaid_account_id}
            )
            account = dict(result.mappings().fetchone() or {})
        return account

    def get_account_balance(self, subtype: str, username: str | None = None) -> float:
        """
        Get the total current balance of accounts of a subtype.

        Parameters
        ----------
        subtype : str
            The account subtype, e.g. 'checking' or 'credit card'.
        username : str, optional
            The username to filter the accounts by.

        Returns
        -------
        balance : float
            The summed current balance of the accounts.

        """
        query = """
            SELECT COALESCE(SUM(a.current_balance), 0)
            FROM accounts_table a
            JOIN items_table i ON a.item_id = i.id
            JOIN users_table u ON i.user_id = u.id
            WHERE a.subtype = :subtype
              AND (CAST(:username AS text) IS NULL OR u.username = :username)
        """
        with self.engine.connect() as conn:
            balance = conn.execute(
                sa.text(query), {"subtype": subtype, "username": username}
            ).scalar()
        return float(balance)

    def get_labels(self, username: str | None = None) -> list[str]:
        """
        Get the distinct labels of the non-pending transactions.

        Parameters
        ----------
        username : str, optional
            The username to filter the transactions by.

        Returns
        -------
        labels : list
            The sorted distinct labels.

        """
        query = """
            SELECT DISTINCT t.label
            FROM transactions_table t
            JOIN accounts_table a ON t.account_id = a.id
            JOIN items_table i ON a.item_id = i.id
            JOIN users_table u ON i.user_id = u.id
            WHERE t.label IS NOT NULL
              AND NOT t.pending
              AND (CAST(:username AS text) IS NULL OR u.username = :username)
            ORDER BY t.label
        """
        with self.engine.connect() as conn:
            labels = conn.execute(sa.text(query), {"username": username}).scalars()
            return list(labels)

    def get_user_accounts(self, user_id: int) -> pd.DataFrame:
        """
        Get plaid accounts for a user.

        Parameters
        ----------
        user_id : int
            The id of the user.

        Returns
        -------
        plaid_accounts : pd.DataFrame
            The plaid accounts.

        """
        logger.debug(f"Getting plaid accounts for user `{user_id}`")
        query = """
            SELECT
                a.item_id,
                a.id,
                a.name,
                a.official_name,
                a.mask,
                a.current_balance,
                a.available_balance,
                a.type,
                a.subtype,
                i.status AS item_status,
                a.updated_at
            FROM accounts a
            JOIN items i ON a.item_id = i.id
            WHERE a.user_id = :user_id
            ORDER BY a.updated_at DESC, a.id DESC
        """

        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"user_id": user_id})
            plaid_accounts = pd.DataFrame(result.fetchall())
            if not plaid_accounts.empty:
                plaid_accounts["updated_at"] = pd.to_datetime(
                    plaid_accounts["updated_at"]
                ).dt.strftime("%Y-%m-%d %H:%M:%S")

        return plaid_accounts

    def get_item_accounts(self, item_id: int) -> pd.DataFrame:
        """
        Get plaid accounts for an item.

        Parameters
        ----------
        item_id : int
            The id of the item.

        Returns
        -------
        plaid_accounts : pd.DataFrame
            The plaid accounts.

        """
        logger.debug(f"Getting plaid accounts for item `{item_id}`")
        query = """
            SELECT
                a.item_id,
                a.id,
                a.official_name,
                a.current_balance,
                a.type,
                a.updated_at,
                a.plaid_account_id
            FROM accounts a
            JOIN items i ON a.item_id = i.id
            WHERE a.item_id = :item_id
            ORDER BY a.updated_at DESC, a.id DESC
        """

        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"item_id": item_id})
            plaid_accounts = pd.DataFrame(result.fetchall())

        return plaid_accounts

    def get_user_transactions(self, user_id: int) -> pd.DataFrame:
        """
        Get plaid transactions for a user.

        Avoiding the pending transactions as this is used in the budget app.

        Parameters
        ----------
        user_id : int
            The id of the user.

        Returns
        -------
        plaid_transactions : pd.DataFrame
            The plaid transactions.

        """
        logger.debug(f"Getting plaid transactions for user `{user_id}`")
        query = """
            SELECT
                t.date,
                t.name,
                t.account_id,
                t.amount,
                t.label,
                t.account_owner,
                t.id
            FROM transactions t
            JOIN accounts a ON t.account_id = a.id
            JOIN items i ON a.item_id = i.id
            WHERE t.user_id = :user_id
                AND t.pending = False
            ORDER BY t.date DESC, t.id DESC
        """

        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"user_id": user_id})
            plaid_transactions = pd.DataFrame(result.fetchall())
            if not plaid_transactions.empty:
                plaid_transactions["date"] = pd.to_datetime(
                    plaid_transactions["date"]
                ).dt.strftime("%Y-%m-%d")

        return plaid_transactions

    def get_item_transactions(self, item_id: int) -> pd.DataFrame:
        """
        Get plaid transactions for an item.

        Parameters
        ----------
        item_id : int
            The id of the item.

        Returns
        -------
        plaid_transactions : pd.DataFrame
            The plaid transactions.

        """
        logger.debug(f"Getting plaid transactions for item `{item_id}`")
        query = """
            SELECT
                t.date,
                t.name,
                t.account_id,
                t.amount,
                t.label,
                t.account_owner,
                t.id,
                t.plaid_transaction_id
            FROM transactions t
            JOIN accounts a ON t.account_id = a.id
            JOIN items i ON a.item_id = i.id
            WHERE t.item_id = :item_id
            ORDER BY t.date DESC, t.id DESC
        """

        with self.engine.connect() as conn:
            result = conn.execute(sa.text(query), {"item_id": item_id})
            plaid_transactions = pd.DataFrame(result.fetchall())

        return plaid_transactions

    @_writes
    def add_item(
        self, item_id: str, user_id: int, access_token: str, institution_id: str
    ) -> None:
        """
        Add an item to the database.

        Parameters
        ----------
        item_id : str
            The id of the item.
        user_id : int
            The id of the user.
        access_token : str
            The access token for the item.
        institution_id : str
            The id of the institution.

        """
        status = "good"
        query = """
        INSERT INTO items_table (
            plaid_item_id,
            user_id,
            plaid_access_token,
            plaid_institution_id,
            status
        ) VALUES (
            :item_id,
            :user_id,
            :access_token,
            :institution_id,
            :status
        )
        """
        logger.info(f"Adding item: {item_id}")
        with self.engine.connect() as conn:
            try:
                conn.execute(
                    sa.text(query),
                    {
                        "item_id": item_id,
                        "user_id": user_id,
                        "access_token": access_token,
                        "institution_id": institution_id,
                        "status": status,
                    },
                )
                conn.commit()
            except sa.exc.SQLAlchemyError as e:
                conn.rollback()
                logger.error(f"Error executing add item query: {e!s}")
                raise

    @_writes
    def add_accounts(self, accounts: list[dict]) -> None:
        """
        Add accounts to the database.

        Parameters
        ----------
        accounts : list[dict]
            List of accounts.

        """
        for account in accounts:
            account["item_id"] = self.get_item_info(account["item_id"])["id"]

        query = """
        INSERT INTO accounts_table (
            item_id,
            plaid_account_id,
            name,
            mask,
            official_name,
            current_balance,
            available_balance,
            iso_currency_code,
            unofficial_currency_code,
            type,
            subtype
        ) VALUES (
            :item_id,
            :plaid_account_id,
            :name,
            :mask,
            :official_name,
            :current_balance,
            :available_balance,
            :iso_currency_code,
            :unofficial_currency_code,
            :type,
            :subtype
        )
        ON CONFLICT (plaid_account_id) DO UPDATE SET
            current_balance = :current_balance,
            available_balance = :available_balance
        """
        logger.info(f"Adding/Updating `{len(accounts)}` accounts")
        try:
            with self.engine.connect() as conn:
                try:
                    conn.execute(sa.text(query), accounts)
                    conn.commit()
                except sa.exc.SQLAlchemyError as e:
                    conn.rollback()
                    logger.error(f"Error executing account query: {e!s}")
                    raise
        except Exception as e:
            logger.error(f"Unexpected error in add_accounts: {e!s}")
            raise

    @_writes
    def add_transactions(self, transactions: list) -> None:
        """
        Add or update transactions in the database.

        Parameters
        ----------
        transactions : list
            List of transactions

        """
        for transaction in transactions:
            transaction["account_id"] = self.get_account_info(
                transaction["account_id"]
            )["id"]

        query = """
            INSERT INTO transactions_table
                (
                    account_id,
                    plaid_transaction_id,
                    plaid_category_id,
                    category,
                    subcategory,
                    type,
                    name,
                    amount,
                    iso_currency_code,
                    unofficial_currency_code,
                    date,
                    pending,
                    primary_category,
                    detailed_category,
                    confidence_level,
                    account_owner
                )
            VALUES
                (
                    :account_id,
                    :plaid_transaction_id,
                    :plaid_category_id,
                    :category,
                    :subcategory,
                    :type,
                    :name,
                    :amount,
                    :iso_currency_code,
                    :unofficial_currency_code,
                    :date,
                    :pending,
                    :primary_category,
                    :detailed_category,
                    :confidence_level,
                    :account_owner
                )
            ON CONFLICT (plaid_transaction_id) DO UPDATE SET
                plaid_category_id = EXCLUDED.plaid_category_id,
                category = EXCLUDED.category,
                subcategory = EXCLUDED.subcategory,
                type = EXCLUDED.type,
                name = EXCLUDED.name,
                amount = EXCLUDED.amount,
                iso_currency_code = EXCLUDED.iso_currency_code,
                unofficial_currency_code = EXCLUDED.unofficial_currency_code,
                date = EXCLUDED.date,
                pending = EXCLUDED.pending,
                primary_category = EXCLUDED.primary_category,
                detailed_category = EXCLUDED.detailed_category,
                confidence_level = EXCLUDED.confidence_level,
                account_owner = EXCLUDED.account_owner
        """
        try:
            with self.engine.connect() as conn:
                try:
                    conn.execute(sa.text(query), transactions)
                    conn.commit()
                except sa.exc.SQLAlchemyError as e:
                    conn.rollback()
                    logger.error(f"Error executing transaction query: {e!s}")
                    raise
        except Exception as e:
            logger.error(f"Unexpected error in add_transactions: {e!s}")
            raise

    @_writes
    def delete_item(self, plaid_item_id: str) -> None:
        """
        Delete item from the database.

        Parameters
        ----------
        plaid_item_id : str
            Plaid item id.

        """
        logger.info(f"Deleting item {plaid_item_id}")
        query = "DELETE FROM items_table WHERE plaid_item_id = :plaid_item_id"
        with self.engine.connect() as conn:
            try:
                conn.execute(sa.text(query), {"plaid_item_id": plaid_item_id})
                conn.commit()
            except sa.exc.SQLAlchemyError as e:
                conn.rollback()
                logger.error(f"Error executing delete item query: {e!s}")
                raise

    @_writes
    def delete_accounts(self, plaid_account_ids: list) -> None:
        """
        Delete accounts from the database.

        Parameters
        ----------
        plaid_account_ids : list
            List of plaid account ids.

        """
        logger.info(f"Deleting {len(plaid_account_ids)} accounts")
        query = """
            DELETE FROM accounts_table
            WHERE plaid_account_id = ANY(:plaid_account_ids)
        """
        with self.engine.connect() as conn:
            try:
                conn.execute(sa.text(query), {"plaid_account_ids": plaid_account_ids})
                conn.commit()
            except sa.exc.SQLAlchemyError as e:
                conn.rollback()
                logger.error(f"Error executing delete accounts query: {e!s}")
                raise

    @_writes
    def delete_transactions(self, plaid_transaction_ids: list) -> None:
        """
        Delete transactions from the database.

        Parameters
        ----------
        plaid_transaction_ids : list
            List of plaid transaction ids.

        """
        logger.info(f"Deleting {len(plaid_transaction_ids)} transactions")
        query = """
            DELETE FROM transactions_table
            WHERE plaid_transaction_id = ANY(:plaid_transaction_ids)
        """
        with self.engine.connect() as conn:
            try:
                conn.execute(
                    sa.text(query), {"plaid_transaction_ids": plaid_transaction_ids}
                )
                conn.commit()
            except sa.exc.SQLAlchemyError as e:
                conn.rollback()
                logger.error(f"Error executing delete transactions query: {e!s}")
                raise

    def update_item_cursor(self, item_id: str, cursor: str) -> None:
        """
        Update the cursor for an item.

        Parameters
        ----------
        item_id : str
            The id of the item.
        cursor : str
            The cursor for the item.

        """
        query = """
            UPDATE items
            SET transactions_cursor = :cursor
            WHERE plaid_item_id = :item_id
        """
        with self.engine.connect() as conn:
            try:
                conn.execute(sa.text(query), {"item_id": item_id, "cursor": cursor})
                conn.commit()
            except sa.exc.SQLAlchemyError as e:
                conn.rollback()
                logger.error(f"Error executing update cursor query: {e!s}")
                raise

    def close(self):
        """
        Close the connection to the database.

        Returns
        -------
        None

        """
        self.engine.dispose()

    def _create_engine(self):
        """
        Create an engine.

        Returns
        -------
        engine : SQLAlchemy engine
           The engine to connect to the database.

        """
        # get the database config values
        config_path = self.config_path
        database_dict = config_helper.get_config_options(config_path, "config").get(
            "database", None
        )
        if database_dict is None:
            raise ValueError("Database configuration is missing.")
        db_user = database_dict.get("db_user", None)
        db_pass = database_dict.get("db_pass", None)
        db_host = database_dict.get("db_host", None)
        db_name = database_dict.get("db_name", None)
        db_port = database_dict.get("db_port", None)

        config_values = {
            "db_user": db_user,
            "db_pass": db_pass,
            "db_host": db_host,
            "db_name": db_name,
            "db_port": db_port,
        }
        missing_values = [key for key, value in config_values.items() if value is None]
        if missing_values:
            raise ValueError(
                f"The following configuration values are missing: "
                f"{', '.join(missing_values)}"
            )

        # create the engine
        engine = sa.create_engine(
            f"postgresql+psycopg://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}",
            pool_pre_ping=True,  # Enables connection health checks
            pool_recycle=3600,  # Recycle connections after 1 hour
            pool_size=3,  # Maximum number of connections to keep
            max_overflow=3,  # Maximum number of connections beyond pool_size
        )
        logger.info(f"Connected to database: {db_name}")

        return engine
