"""Authorization component."""

import datetime
import hmac
import secrets
import threading
import time
from functools import wraps

import dash
from dash import Input, Output, callback
from flask import Flask, abort, jsonify, make_response, redirect, request, session
from flask_login import LoginManager, UserMixin, current_user, login_user, logout_user
from werkzeug.middleware.proxy_fix import ProxyFix

from folioflex.utils import config_helper, custom_logger

logger = custom_logger.setup_logging(__name__)

#   _                _
#  | |    ___   __ _(_)_ __
#  | |   / _ \ / _` | | '_ \
#  | |__| (_) | (_| | | | | |
#  |_____\___/ \__, |_|_| |_|
#              |___/

# server setup
server = Flask(__name__)

# login parameters
restricted_page = {
    "/budget": True,
    "/portfolio": True,
    "/personal": True,
    "/plaid": True,
}
VALID_USERNAME_PASSWORDS = config_helper.USERNAME_PASSWORDS or {}
SESSION_LIFETIME = datetime.timedelta(hours=config_helper.SESSION_HOURS)

# wrong guesses allowed per address before its logins are locked, and for how long
MAX_LOGIN_FAILURES = 3
LOGIN_LOCK_SECONDS = 15 * 60
_login_failures: dict[str, tuple[int, float]] = {}
_login_lock = threading.Lock()

if not config_helper.SECRET_KEY:
    logger.warning("No secret key is configured, logins will not survive a restart.")

# login information
server.config.update(
    SECRET_KEY=config_helper.SECRET_KEY or secrets.token_hex(32),
    SESSION_COOKIE_SECURE=config_helper.COOKIE_SECURE,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=SESSION_LIFETIME,
)

# forwarded headers can be forged, so only trust them when behind a known proxy
if config_helper.PROXY_HOPS:
    hops = config_helper.PROXY_HOPS
    server.wsgi_app = ProxyFix(server.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

login_manager = LoginManager()
login_manager.init_app(server)
login_manager.login_view = "/login"


class User(UserMixin):
    """User class for flask login."""

    def __init__(self, username):
        self.id = username


@login_manager.user_loader
def load_user(username):
    """Reload the user from the session, unless removed or the login expired."""
    age = time.time() - session.get("login_at", 0)
    if (
        username not in VALID_USERNAME_PASSWORDS
        or age > SESSION_LIFETIME.total_seconds()
    ):
        return None
    return User(username)


def require_login(func):
    """
    Reject anonymous calls of a callback or route with a 401.

    Hiding a page's layout does not protect its data, since callbacks can be called
    directly. Every server callback of a private page needs this, placed below the
    `@callback` or `@server.route` decorator.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(make_response(jsonify({"error": "Login required"}), 401))
        return func(*args, **kwargs)

    wrapper.login_required = True
    return wrapper


def valid_login(username: str, password: str) -> bool:
    """Check the username and password, taking the same time for any mismatch."""
    expected = VALID_USERNAME_PASSWORDS.get(username)
    matches = hmac.compare_digest(str(expected or "").encode(), password.encode())
    return bool(expected) and matches


def start_login_attempt(address: str) -> bool:
    """
    Count a login attempt, returning whether the address may still guess.

    The attempt is counted before the password is checked, so that guesses sent at
    the same time can't get past the limit. A valid login clears the count.
    """
    now = time.monotonic()
    with _login_lock:
        for key, (_, last) in list(_login_failures.items()):
            if now - last > LOGIN_LOCK_SECONDS:
                del _login_failures[key]
        count = _login_failures.get(address, (0, now))[0]
        if count >= MAX_LOGIN_FAILURES:
            return False
        _login_failures[address] = (count + 1, now)
        return True


@server.route("/login", methods=["POST"])
def login_button_click():
    """Login button click event."""
    username = request.form["username"]
    password = request.form["password"]
    address = request.remote_addr or "unknown"
    if not start_login_attempt(address):
        logger.warning(f"Login locked after too many failures from {address}")
        return redirect("/login?error=locked")
    if valid_login(username, password):
        with _login_lock:
            _login_failures.pop(address, None)
        login_user(User(username))
        session.permanent = True
        session["login_at"] = time.time()
        # redirect to page user was trying to access when logged in
        url = session.get("url")
        if url:
            session["url"] = None
            return redirect(url)
        return redirect("/")
    return redirect("/login?error=invalid")


@server.route("/logout", methods=["POST"])
def logout_button_click():
    """Logout button click event."""
    logout_user()
    session.clear()
    return redirect("/logout")


#    ____      _ _ _                _
#   / ___|__ _| | | |__   __ _  ___| | _____
#  | |   / _` | | | '_ \ / _` |/ __| |/ / __|
#  | |__| (_| | | | |_) | (_| | (__|   <\__ \
#   \____\__,_|_|_|_.__/ \__,_|\___|_|\_\___/


@callback(
    Output("url", "pathname"),
    Input("url", "pathname"),
)
def verify_login(path):
    """Update the authentication status header."""
    if path in restricted_page and not current_user.is_authenticated:
        session["url"] = path
        return "/login"
    else:
        return dash.no_update
