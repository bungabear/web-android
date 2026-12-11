"""Password login and persistent, sliding sessions for the phone proxy."""

import hmac
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import abort, g, jsonify, redirect, render_template, request, url_for


COOKIE = "phone_session"
LIFETIME = 3 * 24 * 60 * 60
DESTINATIONS = {"control", "screen", "hierarchy", "current_app", "audio", "window_size"}


def install_auth(app, password, scope):
    folder = Path(app.instance_path)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "sessions.sqlite3", check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("CREATE TABLE IF NOT EXISTS sessions (id BLOB PRIMARY KEY, expires INTEGER NOT NULL)")
    lock = threading.Lock()
    password_bytes = password.encode()
    namespace = scope.encode() + b"\0" + password_bytes

    def session_id(token):
        # Bind each random session to this device and the current server password.
        return hmac.digest(token.encode("ascii"), namespace, "sha256")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        dest = request.args.get("next", "control")
        destination = url_for(dest if dest in DESTINATIONS else "control")
        if request.method in {"GET", "HEAD"}:
            if g.session_token:
                return redirect(destination)
            return render_template("login.html", destination=destination)
        body = request.get_json()
        supplied = body.get("password") if isinstance(body, dict) else None
        if not isinstance(supplied, str) or not hmac.compare_digest(supplied.encode(), password_bytes):
            return jsonify(error="비밀번호가 올바르지 않습니다."), 401
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        with lock, db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            if g.session_token:
                db.execute("DELETE FROM sessions WHERE id = ?", (session_id(g.session_token),))
            db.execute("INSERT INTO sessions VALUES (?, ?)", (session_id(token), now + LIFETIME))
        g.session_token = token
        return "", 204

    @app.post("/logout")
    def logout():
        with lock, db:
            db.execute("DELETE FROM sessions WHERE id = ?", (session_id(g.session_token),))
        g.session_token = None
        g.clear_cookie = True
        return "", 204

    @app.before_request
    def authenticate():
        g.session_token = None
        if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
            abort(403)
        token = request.cookies.get(COOKIE, "")
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            key = session_id(token)
            now = int(time.time())
            with lock, db:
                row = db.execute("SELECT expires FROM sessions WHERE id = ?", (key,)).fetchone()
                if row and row[0] > now:
                    if row[0] < now + LIFETIME:
                        db.execute("UPDATE sessions SET expires = ? WHERE id = ?", (now + LIFETIME, key))
                    g.session_token = token
                elif row:
                    db.execute("DELETE FROM sessions WHERE id = ?", (key,))
        public = request.endpoint in {"guide", "static", "login"}
        if not public and not g.session_token:
            if request.endpoint == "control" or (request.endpoint in DESTINATIONS and
                    request.headers.get("Sec-Fetch-Mode") == "navigate"):
                return redirect(url_for("login", next=request.endpoint))
            return jsonify(error="로그인이 필요합니다."), 401
        if request.method == "POST" and not request.is_json:
            abort(415)

    @app.after_request
    def refresh_cookie(response):
        token = g.get("session_token")
        if token or g.get("clear_cookie"):
            local = urlsplit(request.host_url).hostname in {"localhost", "127.0.0.1", "::1"}
            response.set_cookie(COOKIE, token or "", max_age=LIFETIME if token else 0,
                                httponly=True, secure=request.is_secure or not local,
                                samesite="Lax", path="/")
        return response

    def session_active(token):
        with lock:
            row = db.execute("SELECT expires FROM sessions WHERE id = ?", (session_id(token),)).fetchone()
        return row is not None and row[0] > time.time()

    return session_active
