"""Tests the security of the dashboard."""

import hashlib
import inspect
import json
import time

import jwt
import pandas as pd
import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives.asymmetric import ec

from folioflex.dashboard import app as dashboard
from folioflex.dashboard.components import auth
from folioflex.integrations.plaid import database, server

PRIVATE_PAGES = ("budget", "plaid", "portfolio")
HTTPS = "https://localhost"


@pytest.fixture
def client(monkeypatch):
    """Return an anonymous client of the dashboard."""
    monkeypatch.setattr(auth, "VALID_USERNAME_PASSWORDS", {"me": "secret", "no": None})
    monkeypatch.setattr(auth, "_login_failures", {})
    return auth.server.test_client()


def login(client, username="me", password="secret"):
    """Login to the dashboard."""
    return client.post(
        "/login", data={"username": username, "password": password}, base_url=HTTPS
    )


def status(client):
    """Get the navbar status, which shows who is logged in."""
    response = client.post(
        "/_dash-update-component",
        json={
            "output": "user-auth-status.children",
            "outputs": {"id": "user-auth-status", "property": "children"},
            "inputs": [{"id": "url", "property": "pathname", "value": "/"}],
            "changedPropIds": [],
        },
        base_url=HTTPS,
    )
    assert response.status_code == 200
    return response.get_data(as_text=True)


def private_callbacks(client):
    """Get the server callbacks of the private pages."""
    client.get("/_dash-dependencies", base_url=HTTPS)  # finishes the setup
    return {
        key: value["callback"]
        for key, value in dashboard.app.callback_map.items()
        if "callback" in value
        and inspect.unwrap(value["callback"]).__module__.split(".")[-1] in PRIVATE_PAGES
    }


def test_private_callbacks_reject_anonymous(client):
    """Every callback of a private page rejects anonymous calls."""
    callbacks = private_callbacks(client)
    pages = {inspect.unwrap(c).__module__.split(".")[-1] for c in callbacks.values()}
    assert pages == set(PRIVATE_PAGES)
    unprotected = [
        k for k, c in callbacks.items() if not getattr(c, "login_required", False)
    ]
    assert unprotected == []

    dependencies = client.get("/_dash-dependencies", base_url=HTTPS).get_json()
    called = 0
    for dep in dependencies:
        if dep["output"] not in callbacks:
            continue
        names = dep["output"].strip(".").split("...")
        outputs = [
            dict(zip(("id", "property"), n.rsplit(".", 1), strict=True)) for n in names
        ]
        response = client.post(
            "/_dash-update-component",
            json={
                "output": dep["output"],
                "outputs": outputs if dep["output"].startswith("..") else outputs[0],
                "inputs": [{**i, "value": None} for i in dep["inputs"]],
                "state": [{**s, "value": None} for s in dep["state"]],
                "changedPropIds": [],
            },
            base_url=HTTPS,
        )
        assert response.status_code == 401, dep["output"]
        called += 1
    assert called == len(callbacks)


def test_plaid_routes_reject_anonymous(client, monkeypatch):
    """The plaid routes do nothing for anonymous or unsigned requests."""

    def fail(*args, **kwargs):
        raise AssertionError("should not be reached")

    monkeypatch.setattr(server, "exchange_public_token", fail)
    monkeypatch.setattr(server, "handle_plaid_webhooks", fail)
    for route in ("/plaid-exchange-token", "/plaid-webhook"):
        assert client.post(route, json={"public_token": "x"}).status_code == 401


def test_login_and_logout(client):
    """Only valid logins work, and only a post logs out."""
    for username, password in [
        ("me", "wrong"),
        ("me", ""),
        ("other", ""),
        ("no", ""),
        ("no", "None"),
    ]:
        assert "error=invalid" in login(client, username, password).location
        auth._login_failures.clear()
    assert "Logout" not in status(client)

    cookie = login(client).headers["Set-Cookie"]
    for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Expires"):
        assert flag in cookie
    assert "Logout (me)" in status(client)

    client.get("/logout", base_url=HTTPS)
    assert "Logout (me)" in status(client)
    client.post("/logout", base_url=HTTPS)
    assert "Logout" not in status(client)


def test_login_limit(client, monkeypatch):
    """Three failures lock the address, even with the right password."""
    now = time.monotonic()
    monkeypatch.setattr(auth.time, "monotonic", lambda: now)

    # a valid login resets the count
    for _ in range(2):
        login(client, password="wrong")
    assert login(client).location == "/"

    for _ in range(3):
        assert "error=invalid" in login(client, password="wrong").location
    assert "error=locked" in login(client).location

    # another address is not locked
    other = client.post(
        "/login",
        data={"username": "me", "password": "secret"},
        base_url=HTTPS,
        environ_base={"REMOTE_ADDR": "10.0.0.9"},
    )
    assert other.location == "/"

    now += auth.LOGIN_LOCK_SECONDS + 1
    assert login(client).location == "/"


def test_plaid_tiles(client, monkeypatch):
    """The plaid net is the cash minus the credit card debt."""
    update_data = next(
        inspect.unwrap(c)
        for c in private_callbacks(client).values()
        if inspect.unwrap(c).__name__ == "update_data"
    )
    accounts_df = pd.DataFrame(
        {
            "type": ["depository", "investment", "credit"],
            "current_balance": [1000, 5000, 300],
            "updated_at": pd.Timestamp("2026-01-01"),
        }
    )
    columns = update_data.__globals__["ACCOUNT_COLUMNS"]
    accounts_df = accounts_df.reindex(
        columns=[*{*accounts_df, *(c["field"] for c in columns)}]
    )
    data = (pd.DataFrame(), accounts_df)
    monkeypatch.setitem(update_data.__globals__, "get_data", lambda _: data)
    monkeypatch.setitem(update_data.__globals__, "current_user", auth.User("me"))
    monkeypatch.setitem(
        update_data.__globals__["ui"].__dict__, "grid_rows", lambda *_: []
    )
    tiles = update_data(None, None)[5:]
    assert len(tiles) == 6
    assert tiles[0] == "$1,000"
    assert tiles[2].children == "$300"
    assert tiles[4].children == "$700"


def test_login_expires(client, monkeypatch):
    """A login ends after its lifetime, or when the user is removed."""
    login(client)
    assert "Logout (me)" in status(client)
    monkeypatch.setattr(auth, "VALID_USERNAME_PASSWORDS", {})
    assert "Logout" not in status(client)

    monkeypatch.setattr(auth, "VALID_USERNAME_PASSWORDS", {"me": "secret"})
    login(client)
    with client.session_transaction(base_url=HTTPS) as session:
        session["login_at"] -= auth.SESSION_LIFETIME.total_seconds() + 1
    assert "Logout" not in status(client)


@pytest.fixture
def signing_key(monkeypatch):
    """Return a private key that is served as the plaid webhook key."""
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk = {**jwk, "alg": "ES256", "use": "sig", "kid": "kid", "expired_at": None}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"key": jwk}

    monkeypatch.setattr(server, "_webhook_keys", {})
    monkeypatch.setattr(server.requests, "post", lambda *a, **k: Response())
    return key, jwk


def sign(key, body, age=0, algorithm="ES256"):
    """Sign a webhook body like plaid."""
    claims = {
        "iat": int(time.time()) - age,
        "request_body_sha256": hashlib.sha256(body).hexdigest(),
    }
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": "kid"})


def test_verify_webhook(signing_key):
    """Only recent and unmodified webhooks signed by plaid are accepted."""
    key, _ = signing_key
    body = b'{"webhook_code": "SYNC_UPDATES_AVAILABLE"}'
    other_key = ec.generate_private_key(ec.SECP256R1())
    assert server.verify_webhook(body, sign(key, body))
    assert not server.verify_webhook(body, None)
    assert not server.verify_webhook(body, "garbage")
    assert not server.verify_webhook(body + b" ", sign(key, body))
    assert not server.verify_webhook(body, sign(key, body, age=301))
    assert not server.verify_webhook(body, sign(other_key, body))
    assert not server.verify_webhook(body, sign("x" * 32, body, algorithm="HS256"))


def test_verify_webhook_expired_key(signing_key):
    """A webhook signed with an expired key is rejected."""
    key, jwk = signing_key
    jwk["expired_at"] = 1
    assert not server.verify_webhook(b"{}", sign(key, b"{}"))


def test_signed_webhook_is_handled(client, signing_key, monkeypatch):
    """A signed webhook reaches the handler."""
    received = []
    monkeypatch.setattr(server, "handle_plaid_webhooks", received.append)
    body = json.dumps({"webhook_code": "TEST"}).encode()
    response = client.post(
        "/plaid-webhook",
        data=body,
        content_type="application/json",
        headers={"Plaid-Verification": sign(signing_key[0], body)},
    )
    assert response.status_code == 200
    assert received == [{"webhook_code": "TEST"}]


def test_update_labels_only_own_transactions():
    """Labels of another user's transactions can not be changed."""
    engine = database.Engine.__new__(database.Engine)
    engine.engine = sa.create_engine("sqlite://", poolclass=sa.pool.StaticPool)
    with engine.engine.begin() as conn:
        for statement in (
            "CREATE TABLE items_table (id INTEGER, user_id INTEGER)",
            "CREATE TABLE accounts_table (id INTEGER, item_id INTEGER)",
            "CREATE TABLE transactions_table (id INTEGER, account_id INTEGER, label)",
            "INSERT INTO items_table VALUES (1, 1), (2, 2)",
            "INSERT INTO accounts_table VALUES (10, 1), (20, 2)",
            "INSERT INTO transactions_table VALUES (100, 10, 'a'), (200, 20, 'b')",
        ):
            conn.execute(sa.text(statement))

    def labels():
        with engine.engine.connect() as conn:
            query = sa.text("SELECT label FROM transactions_table ORDER BY id")
            return list(conn.execute(query).scalars())

    engine.update_labels({100: "gas"}, user_id=1)
    assert labels() == ["gas", "b"]
    with pytest.raises(ValueError):
        engine.update_labels({100: "pets", 200: "pets"}, user_id=1)
    assert labels() == ["gas", "b"]
    engine.update_labels({100: None}, user_id=1)
    assert labels() == [None, "b"]


def test_save_labels_when_logged_in(client, monkeypatch):
    """A logged in user can save labels, for their own user id."""
    saved = []

    class FakeEngine:
        def get_user_id(self, username):
            return {"me": 7}[username]

        def update_labels(self, labels, user_id):
            saved.append((labels, user_id))

    callback = next(
        c
        for c in private_callbacks(client).values()
        if inspect.unwrap(c).__name__ == "save_labels"
    )
    save_labels = inspect.unwrap(callback)
    monkeypatch.setitem(save_labels.__globals__, "engine", FakeEngine())
    dep = next(
        d
        for d in client.get("/_dash-dependencies", base_url=HTTPS).get_json()
        if any(i["property"] == "cellValueChanged" for i in d["inputs"])
    )
    names = dep["output"].strip(".").split("...")
    change = {"colId": "label", "data": {"id": 100, "label": " gas "}}
    login(client)
    response = client.post(
        "/_dash-update-component",
        json={
            "output": dep["output"],
            "outputs": [
                dict(zip(("id", "property"), n.rsplit(".", 1), strict=True))
                for n in names
            ],
            "inputs": [{**dep["inputs"][0], "value": [change]}],
            "changedPropIds": ["plaid-tx-grid.cellValueChanged"],
        },
        base_url=HTTPS,
    )
    assert response.status_code == 200
    assert "Saved" in response.get_data(as_text=True)
    assert saved == [({100: "gas"}, 7)]


def test_labeled_subscriptions(client, monkeypatch):
    """The labeled subscriptions are of the selected year, a row per description."""
    callback = next(
        c
        for c in private_callbacks(client).values()
        if inspect.unwrap(c).__name__ == "update_labeled_subscriptions"
    )
    this_year = pd.Timestamp.now().year
    tx_df = pd.DataFrame(
        [
            (f"{this_year}-01-05", "music", 10.0, "subscription"),
            (f"{this_year}-01-20", "video", 50.0, "subscription"),
            (f"{this_year}-02-05", "music", 12.0, "subscription"),
            (f"{this_year}-02-06", "store", 99.0, "groceries"),
            ("2020-03-01", "news", 5.0, "subscription"),
        ],
        columns=["date", "name", "amount", "label"],
    ).assign(date=lambda df: pd.to_datetime(df["date"]))
    func = inspect.unwrap(callback)
    monkeypatch.setitem(func.__globals__, "get_budget", lambda: None)
    monkeypatch.setitem(func.__globals__, "get_tx", lambda _: tx_df)
    dep = next(
        d
        for d in client.get("/_dash-dependencies", base_url=HTTPS).get_json()
        if "budget-labeled-table.children" in d["output"]
    )
    names = dep["output"].strip(".").split("...")

    def rows(year):
        response = client.post(
            "/_dash-update-component",
            json={
                "output": dep["output"],
                "outputs": [
                    dict(zip(("id", "property"), n.rsplit(".", 1), strict=True))
                    for n in names
                ],
                "inputs": [
                    {**i, "value": v}
                    for i, v in zip(
                        dep["inputs"], ["subscriptions", str(year)], strict=True
                    )
                ],
                "changedPropIds": [],
            },
            base_url=HTTPS,
        )
        assert response.status_code == 200
        result = response.get_json()["response"]
        assert result["budget-labeled-year"]["data"] == [str(this_year), "2020"]
        return result["budget-labeled-table"]["children"]["props"]["rowData"]

    login(client)
    current = rows(this_year)
    assert [r["description"] for r in current] == ["video", "music"]
    assert current[1] == {
        "description": "music",
        "charges": 2,
        "average": 11.0,
        "total": 22.0,
        "last_date": f"{this_year}-02-05",
    }
    assert [r["description"] for r in rows(2020)] == ["news"]
    assert rows(2019) == []
