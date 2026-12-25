"""Plaid dashboard."""

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import pandas as pd
from dash import (
    Input,
    Output,
    Patch,
    State,
    callback,
    clientside_callback,
    dcc,
    html,
)
from flask import jsonify, request
from flask_login import current_user

from folioflex.budget import budget, models
from folioflex.dashboard.components import ui
from folioflex.dashboard.components.auth import require_login
from folioflex.integrations import plaid
from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)

dash.register_page(__name__, path="/plaid", title="folioflex - Plaid", order=6)

engine = plaid.database.Engine(config_path="config.yml")

ACCOUNT_TYPES = {
    "depository": "Cash",
    "investment": "Investments",
    "credit": "Credit cards",
    "loan": "Loans",
}

#   ____        _
#  |  _ \  __ _| |_ __ _
#  | | | |/ _` | __/ _` |
#  | |_| | (_| | || (_| |
#  |____/ \__,_|\__\__,_|


def account_label(row) -> str:
    """Get the display name of an account, e.g. Checking ••1234."""
    name = row.get("name") or row.get("official_name") or f"Account {row['id']}"
    mask = row.get("mask")
    return f"{name} ••{mask}" if mask else name


def get_data(username: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Get the transactions and accounts of a user ready for display."""
    user_id = engine.get_user_id(username=username)
    tx_df = engine.get_user_transactions(user_id)
    accounts_df = engine.get_user_accounts(user_id)

    if not accounts_df.empty:
        accounts_df = accounts_df.assign(
            account=accounts_df.apply(account_label, axis=1),
            type_label=accounts_df["type"]
            .map(ACCOUNT_TYPES)
            .fillna(accounts_df["type"].str.title()),
            current_balance=pd.to_numeric(accounts_df["current_balance"]),
            available_balance=pd.to_numeric(accounts_df["available_balance"]),
        )
    if not tx_df.empty:
        names = (
            accounts_df.set_index("id")["account"]
            if not accounts_df.empty
            else pd.Series(dtype=str)
        )
        tx_df = tx_df.assign(
            amount=pd.to_numeric(tx_df["amount"]),
            account=tx_df["account_id"].map(names),
        )
    return tx_df, accounts_df


def balances(accounts_df: pd.DataFrame) -> dict[str, tuple[float, int]]:
    """Get the total balance and number of accounts of each account type."""
    totals = {}
    for account_type in ("depository", "credit"):
        rows = accounts_df[accounts_df["type"] == account_type]
        totals[account_type] = (rows["current_balance"].sum(), len(rows))
    return totals


#   _____     _     _
#  |_   _|_ _| |__ | | ___  ___
#    | |/ _` | '_ \| |/ _ \/ __|
#    | | (_| | |_) | |  __/\__ \
#    |_|\__,_|_.__/|_|\___||___/

TX_COLUMNS = [
    ui.text_col("date", "Date", minWidth=110, sort="desc"),
    ui.text_col("name", "Description", minWidth=280, flex=3),
    ui.text_col("account", "Account", minWidth=180, flex=2),
    {
        **ui.money_col("amount", "Amount", decimals=2),
        # plaid amounts are positive for money out, so money in is green
        "cellStyle": {
            "styleConditions": [
                {"condition": "params.value < 0", "style": {"color": ui.POSITIVE_COLOR}}
            ]
        },
    },
    {
        **ui.text_col("label", "Label ✎", minWidth=150, editable=True),
        "cellStyle": {
            "styleConditions": [
                {
                    "condition": "params.value == null || params.value === ''",
                    "style": {"backgroundColor": "#fff8e1"},
                }
            ],
            "defaultStyle": {"fontWeight": "500"},
        },
    },
    ui.text_col("account_owner", "Owner", minWidth=100),
    {"field": "id", "hide": True},
]

ACCOUNT_COLUMNS = [
    ui.text_col("account", "Account", minWidth=200, flex=2),
    ui.text_col("type_label", "Type", minWidth=110),
    ui.text_col("subtype", "Subtype", minWidth=120),
    ui.money_col("current_balance", "Balance", decimals=2),
    ui.money_col("available_balance", "Available", decimals=2),
    {
        **ui.text_col("item_status", "Connection", minWidth=120),
        "valueFormatter": {
            "function": (
                "params.value === 'good' ? '✔ Connected' : "
                "(params.value ? '⚠ ' + params.value : '')"
            )
        },
        "cellStyle": {
            "styleConditions": [
                {
                    "condition": "params.value === 'good'",
                    "style": {"color": ui.POSITIVE_COLOR},
                },
                {
                    "condition": "params.value && params.value !== 'good'",
                    "style": {"color": ui.NEGATIVE_COLOR, "fontWeight": "bold"},
                },
            ]
        },
    },
    ui.text_col("updated_at", "Updated", minWidth=160),
]


def transactions_grid():
    """Create the empty transactions grid, filled by a callback."""
    grid = ui.ag_grid(
        "plaid-tx-grid",
        pd.DataFrame(),
        TX_COLUMNS,
        page_size=50,
        getRowId="params.data.id",
    )
    grid.dashGridOptions = {
        **grid.dashGridOptions,
        "stopEditingWhenCellsLoseFocus": True,
        "singleClickEdit": False,
    }
    grid.defaultColDef = {**grid.defaultColDef, "floatingFilter": True}
    return grid


#   _                            _
#  | |    __ _ _   _  ___  _   _| |_
#  | |   / _` | | | |/ _ \| | | | __|
#  | |__| (_| | |_| | (_) | |_| | |_
#  |_____\__,_|\__, |\___/ \__,_|\__|
#              |___/


def layout():
    """Create layout for the Plaid dashboard."""
    if not current_user.is_authenticated:
        return dbc.Container(
            dbc.Alert(
                ["Please ", dcc.Link("log in", href="/login"), " to continue."],
                color="info",
                className="mt-4",
            )
        )

    transactions_header = dbc.Row(
        [
            dbc.Col(
                dbc.Input(
                    id="plaid-search",
                    placeholder="Search transactions…",
                    type="search",
                    debounce=0.3,
                    size="sm",
                ),
                width="auto",
            ),
            dbc.Col(
                dmc.Select(
                    id="plaid-label-filter",
                    data=[{"label": "All labels", "value": "all"}],
                    value="all",
                    size="xs",
                    searchable=True,
                    allowDeselect=False,
                    w=180,
                ),
                width="auto",
            ),
            dbc.Col(
                dbc.Button(
                    [
                        "Auto-label ",
                        dbc.Badge(
                            id="plaid-unlabeled", color="light", text_color="dark"
                        ),
                    ],
                    id="plaid-autolabel",
                    color="secondary",
                    size="sm",
                    title="Predict labels for unlabeled transactions",
                ),
                width="auto",
            ),
            dbc.Col(
                dbc.Button("Refresh", id="plaid-refresh", color="primary", size="sm"),
                width="auto",
            ),
        ],
        className="g-2",
        align="center",
    )

    return dbc.Container(
        [
            dcc.Store(id="plaid-token", storage_type="memory"),
            dcc.Store(id="plaid-reload", data=0),
            html.Div(id="plaid-handler-div"),
            dbc.Toast(
                id="plaid-toast",
                is_open=False,
                duration=4000,
                dismissable=True,
                style={
                    "position": "fixed",
                    "top": 66,
                    "right": 10,
                    "width": 350,
                    "zIndex": 2000,
                },
            ),
            html.H2("Plaid", className="text-center my-4"),
            html.Div(id="plaid-alert"),
            dbc.Row(
                [
                    ui.stat_tile("plaid-cash", "Cash", lg=4),
                    ui.stat_tile("plaid-credit", "Credit card debt", lg=4),
                    ui.stat_tile("plaid-net", "Net", xs=12, lg=4),
                ]
            ),
            ui.card(
                "Transactions",
                [
                    html.Small(
                        "Double-click a label to edit it; changes save automatically. "
                        "Unlabeled transactions are highlighted.",
                        className="text-muted d-block mb-2",
                    ),
                    ui.skeleton(transactions_grid(), height=600),
                ],
                header_right=transactions_header,
            ),
            ui.card(
                "Accounts",
                ui.skeleton(
                    ui.ag_grid("plaid-accounts-grid", pd.DataFrame(), ACCOUNT_COLUMNS),
                    height=300,
                ),
                header_right=dbc.Button(
                    "+ Link account", id="plaid-button", color="primary", size="sm"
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


def _toast(message: str, header: str, icon: str = "success") -> tuple:
    """Get the toast outputs."""
    return True, message, header, icon


TOAST_OUTPUTS = [
    Output("plaid-toast", "is_open", allow_duplicate=True),
    Output("plaid-toast", "children", allow_duplicate=True),
    Output("plaid-toast", "header", allow_duplicate=True),
    Output("plaid-toast", "icon", allow_duplicate=True),
]


@callback(
    [
        Output("plaid-tx-grid", "rowData"),
        Output("plaid-accounts-grid", "rowData"),
        Output("plaid-label-filter", "data"),
        Output("plaid-unlabeled", "children"),
        Output("plaid-alert", "children"),
        *[
            Output(f"plaid-{tile}{part}", "children")
            for tile in ("cash", "credit", "net")
            for part in ("", "-sub")
        ],
    ],
    [Input("plaid-refresh", "n_clicks"), Input("plaid-reload", "data")],
)
@require_login
def update_data(_refresh, _reload):
    """Load the transactions, accounts, and balances of the user."""
    tx_df, accounts_df = get_data(current_user.get_id())

    if tx_df.empty and accounts_df.empty:
        alert = dbc.Alert(
            "No linked accounts yet. Use “+ Link account” below to connect a bank.",
            color="info",
        )
        return [[], [], dash.no_update, "0", alert, *["-", ""] * 3]

    labels = sorted(tx_df["label"].dropna().unique()) if not tx_df.empty else []
    unlabeled = int(tx_df["label"].isna().sum()) if not tx_df.empty else 0
    label_options = [
        {"label": "All labels", "value": "all"},
        {"label": f"Unlabeled ({unlabeled})", "value": "null"},
        *[{"label": label, "value": label} for label in labels],
    ]

    totals = balances(accounts_df)
    cash, credit = (totals[t][0] for t in ("depository", "credit"))
    net = cash - credit
    updated = pd.to_datetime(accounts_df["updated_at"]).max()

    def count(account_type):
        n = totals[account_type][1]
        return f"{n} account{'s' if n != 1 else ''}"

    tiles = [
        ui.money(cash),
        count("depository"),
        ui.colored(ui.money(credit), -credit) if credit else ui.money(0),
        count("credit"),
        ui.colored(ui.money(net), net),
        f"as of {updated:%b %d, %H:%M}" if pd.notna(updated) else "",
    ]
    accounts_df = accounts_df.sort_values(
        ["type", "current_balance"], ascending=[True, False]
    )
    return [
        ui.grid_rows(tx_df, TX_COLUMNS),
        ui.grid_rows(accounts_df, ACCOUNT_COLUMNS),
        label_options,
        str(unlabeled),
        None,
        *tiles,
    ]


@callback(
    Output("plaid-tx-grid", "dashGridOptions"),
    Input("plaid-search", "value"),
    prevent_initial_call=True,
)
@require_login
def search_transactions(text):
    """Filter the transactions to rows matching the search text."""
    options = Patch()
    options["quickFilterText"] = text or ""
    return options


@callback(
    Output("plaid-tx-grid", "filterModel"),
    Input("plaid-label-filter", "value"),
    prevent_initial_call=True,
)
@require_login
def filter_label(label):
    """Filter the transactions to a label, or to unlabeled ones."""
    if not label or label == "all":
        return {}
    if label == "null":
        return {"label": {"filterType": "text", "type": "blank"}}
    return {"label": {"filterType": "text", "type": "equals", "filter": label}}


@callback(
    TOAST_OUTPUTS,
    Input("plaid-tx-grid", "cellValueChanged"),
    prevent_initial_call=True,
)
@require_login
def save_labels(changes):
    """Save edited labels to the database."""
    if not changes:
        raise dash.exceptions.PreventUpdate
    rows = [change["data"] for change in changes if change.get("colId") == "label"]
    if not rows:
        raise dash.exceptions.PreventUpdate
    label_df = pd.DataFrame(
        [
            {"id": row["id"], "label": (row.get("label") or "").strip() or None}
            for row in rows
        ]
    )
    try:
        engine.update_labels(
            labels=dict(zip(label_df["id"], label_df["label"], strict=True)),
            user_id=engine.get_user_id(current_user.get_id()),
        )
    except Exception as e:
        logger.error(f"error updating labels: {e!s}")
        return _toast("The label could not be saved.", "Save failed", "danger")
    logger.info(f"updated labels for {len(label_df)} transaction(s)")
    label = label_df["label"].iloc[0]
    message = f"Labeled as “{label}”." if label else "Label cleared."
    return _toast(message, "Saved")


@callback(
    [*TOAST_OUTPUTS, Output("plaid-reload", "data", allow_duplicate=True)],
    Input("plaid-autolabel", "n_clicks"),
    State("plaid-reload", "data"),
    running=[(Output("plaid-autolabel", "disabled"), True, False)],
    prevent_initial_call=True,
)
@require_login
def autolabel(_n_clicks, reload):
    """Predict labels for the unlabeled transactions with the trained model."""
    bdgt = budget.Budget(config_path="config.yml", budget=current_user.get_id())
    budget_df = bdgt.get_transactions()
    train_df = budget_df[~budget_df["label"].isna()]
    unlabeled_df = budget_df[budget_df["label"].isna()]
    if unlabeled_df.empty:
        return [
            *_toast("Every transaction already has a label.", "Auto-label"),
            dash.no_update,
        ]

    try:
        model = models.Classifier(train_df=train_df)
        model.load_model(model_name=bdgt.model)
        predict_df = model.predict_labels(
            unlabeled_df=unlabeled_df, components=model.components
        )
        bdgt.update_db_column(
            tx_df=predict_df, label_column="predicted_label", database_column="label"
        )
    except Exception as e:
        logger.error(f"error predicting labels: {e!s}")
        return [
            *_toast("The labels could not be predicted.", "Auto-label", "danger"),
            dash.no_update,
        ]

    message = f"Labeled {len(predict_df)} transaction(s)."
    return [*_toast(message, "Auto-label"), (reload or 0) + 1]


#   ____  _       _     _   _     _       _
#  |  _ \| | __ _(_) __| | | |   (_)_ __ | | __
#  | |_) | |/ _` | |/ _` | | |   | | '_ \| |/ /
#  |  __/| | (_| | | (_| | | |___| | | | |   <
#  |_|   |_|\__,_|_|\__,_| |_____|_|_| |_|_|\_\


@callback(
    [Output("plaid-token", "data"), *TOAST_OUTPUTS],
    Input("plaid-button", "n_clicks"),
    prevent_initial_call=True,
)
@require_login
def get_link_token(n_clicks):
    """Get Plaid Link token."""
    if not n_clicks:
        raise dash.exceptions.PreventUpdate

    username = current_user.get_id()
    response = plaid.server.create_link_token(username=username)
    if response.status_code == 200:
        return [response.json()["link_token"], *[dash.no_update] * 4]
    logger.warning(f"Failed to get link token with user `{username}`")
    return [
        dash.no_update,
        *_toast("Could not start Plaid Link.", "Link failed", "danger"),
    ]


# clientside backend to use javascript to handle plaid-link
# html.script and callback did not work from my experience
clientside_callback(
    """
    function(token) {
        if (!token) return;

        function toast(message, header, icon) {
            dash_clientside.set_props("plaid-toast", {
                is_open: true, children: message, header: header, icon: icon
            });
        }

        function initializePlaid() {
            const handler = window.Plaid.create({
                token: token,
                onSuccess: function(public_token, metadata) {
                    const bank = (metadata.institution || {}).name || "your bank";
                    toast("Linking " + bank + "…", "Plaid", "info");
                    fetch("/plaid-exchange-token", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            public_token: public_token,
                            metadata: metadata
                        })
                    })
                    .then(response => response.json()
                        .then(data => [response.ok, data]))
                    .then(([ok, data]) => {
                        if (ok) {
                            toast("Linked " + bank + ".", "Plaid", "success");
                            dash_clientside.set_props(
                                "plaid-reload", {data: Date.now()}
                            );
                        } else {
                            toast(data.error || "Linking failed.", "Plaid", "danger");
                        }
                    })
                    .catch(error => toast(
                        "Linking failed: " + error, "Plaid", "danger"
                    ));
                },
                onExit: function(err, metadata) {
                    if (!err) return;
                    const message = err.display_message || err.error_message
                        || "Plaid Link closed with an error.";
                    toast(message, "Plaid", "danger");
                }
            });

            handler.open();
        }

        // load the plaid script the first time
        if (window.Plaid) {
            initializePlaid();
        } else {
            const script = document.createElement('script');
            script.src = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";
            script.onload = initializePlaid;
            document.head.appendChild(script);
        }
        return;
    }
    """,
    Output("plaid-handler-div", "children"),
    Input("plaid-token", "data"),
    prevent_initial_call=True,
)

#   ____             _
#  |  _ \ ___  _   _| |_ ___  ___
#  | |_) / _ \| | | | __/ _ \/ __|
#  |  _ < (_) | |_| | ||  __/\__ \
#  |_| \_\___/ \__,_|\__\___||___/


@dash.get_app().server.route("/plaid-webhook", methods=["POST"])
def receive_plaid_webhook():
    """Receive Plaid webhooks."""
    # plaid can't login, so check that the request was signed by plaid instead
    if not plaid.server.verify_webhook(
        body=request.get_data(), token=request.headers.get("Plaid-Verification")
    ):
        return jsonify({"error": "Webhook could not be verified"}), 401

    if not request.is_json:
        return jsonify({"error": "Content type must be application/json"}), 400

    webhook_data = request.get_json()
    response = plaid.server.handle_plaid_webhooks(webhook_data)

    logger.info(response)

    return jsonify({"status": "success"}), 200


@dash.get_app().server.route("/plaid-exchange-token", methods=["POST"])
@require_login
def exchange_token():
    """Exchange public token for access token."""
    if not request.is_json:
        return jsonify({"error": "Content type must be application/json"}), 400

    token_data = request.get_json()
    public_token = token_data.get("public_token")
    token_metadata = token_data.get("metadata")

    if not public_token:
        logger.error("No public token provided")
        return jsonify({"error": "No public token provided"}), 400

    response = plaid.server.exchange_public_token(public_token=public_token)

    # perform checks
    # check if public token was exchanged
    if response.status_code != 200:
        return jsonify({"error": "Failed to exchange token"}), response.status_code

    exchange_data = response.json()
    access_token = exchange_data.get("access_token")
    user_id = engine.get_user_id(current_user.get_id())

    # check if user already had item
    plaid_item_id = exchange_data.get("item_id")
    check_item = engine.get_item_info(plaid_item_id=plaid_item_id)
    if check_item:
        logger.info(f"User already had item: {plaid_item_id}")
        return jsonify({"error": "User already had item"}), 400

    # add item to database
    try:
        institution_id = token_metadata.get("institution").get("institution_id")
        engine.add_item(
            user_id=user_id,
            item_id=plaid_item_id,
            access_token=access_token,
            institution_id=institution_id,
        )
    except Exception as e:
        logger.error(f"Failed to add Plaid item to database: {e!s}")
        return jsonify({"error": "Failed to add Plaid item"}), 500

    # add accounts to database
    try:
        accounts = plaid.server.get_accounts(access_token=access_token)
        formatted_accounts = plaid.server.format_accounts(accounts=accounts)
        engine.add_accounts(accounts=formatted_accounts)
    except Exception as e:
        logger.error(f"Failed to add Plaid accounts to database: {e!s}")
        return jsonify({"error": "Failed to add Plaid accounts"}), 500

    # sync transactions
    plaid.server.handle_plaid_webhooks(
        webhook_data={
            "webhook_code": "SYNC_UPDATES_AVAILABLE",
            "item_id": plaid_item_id,
        }
    )

    return jsonify(response.json())
