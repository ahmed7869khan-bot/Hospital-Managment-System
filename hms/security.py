"""Login, roles, CSRF protection, idle timeout, password rules and security headers."""
import re
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for

from .extensions import db
from .models import AuditLog, User, now

PUBLIC_ENDPOINTS = {"auth.login", "auth.setup", "auth.branding", "static", "opd.display", "opd.display_data", "family.track"}


def audit(action, entity="", entity_id=None, detail=""):
    db.session.add(AuditLog(user_id=g.user.id if g.get("user") else None, action=action, entity=entity,
                            entity_id=entity_id, detail=(detail or "")[:255], ip=(request.remote_addr or "")[:45]))


def password_problem(pw, username=""):
    """Return a message if the password is too weak, else None."""
    n = current_app.config["MIN_PASSWORD_LENGTH"]
    if len(pw) < n:
        return f"Password must be at least {n} characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "Password must contain letters and numbers."
    if username and username.lower() in pw.lower():
        return "Password must not contain the username."
    return None


def init_security(app):
    @app.before_request
    def _load_user():
        g.user = None
        uid = session.get("uid")
        if uid:
            last = session.get("last_seen")
            idle = app.config["IDLE_TIMEOUT"]
            if last and datetime.now() - datetime.fromisoformat(last) > idle:
                session.clear()
                return redirect(url_for("auth.login", timeout=1))
            user = db.session.get(User, uid)
            if user is None or not user.active:
                session.clear()
            else:
                g.user = user
                session["last_seen"] = datetime.now().isoformat(timespec="seconds")
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
            abort(400, "This form has expired. Go back, refresh the page and try again.")
        if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None or request.endpoint.startswith(("site.", "portal.")):
            return None
        if g.user is None:
            return redirect(url_for("auth.login", next=request.full_path if request.query_string else request.path))
        if g.user.must_change_password and request.endpoint not in ("auth.change_password", "auth.logout"):
            return redirect(url_for("auth.change_password"))
        return None

    @app.after_request
    def _headers(resp):
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                                   "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"  # patient data must not be cached by the browser
        if current_app.config.get("SESSION_COOKIE_SECURE") and request.is_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"  # browsers only use HTTPS from now on
        return resp


def roles_required(*roles):
    """Allow only these roles (admin is always allowed)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if g.user is None:
                return redirect(url_for("auth.login"))
            from .permissions import decide
            decision = decide(g.user, request.endpoint, request.method)  # the admin's permission matrix wins
            if decision is False:
                abort(403)
            if decision is None and roles and g.user.role not in roles and g.user.role != "admin":
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def register_failed_login(user):
    cfg = current_app.config
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= cfg["MAX_LOGIN_FAILURES"]:
        user.locked_until = now() + timedelta(minutes=cfg["LOCKOUT_MINUTES"])
        user.failed_logins = 0
