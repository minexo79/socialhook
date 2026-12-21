"""Single-admin login + CSRF protection."""
from __future__ import annotations

import hmac
import logging
import secrets
import time
from functools import wraps
from pathlib import Path

from flask import abort, current_app, redirect, request, session, url_for

log = logging.getLogger("socialhook.auth")


def ensure_secrets(app) -> None:
    data_dir: Path = app.config["DATA_DIR"]
    data_dir.mkdir(parents=True, exist_ok=True)

    if not app.config.get("SECRET_KEY"):
        f = data_dir / ".secret_key"
        if not f.exists():
            f.write_text(secrets.token_hex(32))
            f.chmod(0o600)
        app.config["SECRET_KEY"] = f.read_text().strip()

    if not app.config.get("ADMIN_PASSWORD"):
        f = data_dir / "admin_password.txt"
        if not f.exists():
            f.write_text(secrets.token_urlsafe(12))
            f.chmod(0o600)
            log.warning("ADMIN_PASSWORD not set; generated a random password and saved it to %s", f)
        app.config["ADMIN_PASSWORD"] = f.read_text().strip()


def check_login(username: str, password: str) -> bool:
    ok_user = hmac.compare_digest(username, current_app.config["ADMIN_USERNAME"])
    ok_pass = hmac.compare_digest(password, current_app.config["ADMIN_PASSWORD"])
    if not (ok_user and ok_pass):
        time.sleep(1)  # slow down brute force
        return False
    return True


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            if request.path.startswith("/api/"):
                abort(401)
            return redirect(url_for("main.login", next=request.path))
        return view(*args, **kwargs)

    return wrapper


def csrf_token() -> str:
    tok = session.get("_csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["_csrf"] = tok
    return tok


def csrf_protect() -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not sent or not hmac.compare_digest(sent, session.get("_csrf", "")):
        abort(400, "Invalid CSRF token, please reload the page")
