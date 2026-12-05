"""Platform console (/platform): for the group / platform administrator only - separate login from every hospital.
Create hospitals, set their web addresses, switch modules on or off, deactivate a hospital, back up and restore-drill."""
import os
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from markupsafe import Markup, escape

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_FAILS = 5


def create_console(dispatcher):
    from .. import TOGGLE_MODULES, THEMES
    from . import provision
    reg = dispatcher.registry
    app = Flask("hms_platform", static_folder=os.path.join(HERE, "static"), template_folder=os.path.join(HERE, "templates", "platform"))
    key_path = os.path.join(reg.base, "console_secret")
    if not os.path.exists(key_path):
        with open(key_path, "w", encoding="utf-8") as fh:
            fh.write(secrets.token_hex(32))
    with open(key_path, encoding="utf-8") as fh:
        app.secret_key = fh.read().strip()
    app.config.update(SESSION_COOKIE_NAME="hms_platform", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("HMS_HTTPS") == "1", PERMANENT_SESSION_LIFETIME=timedelta(hours=4))

    @app.before_request
    def _guard():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
            abort(400, "This form has expired. Refresh the page and try again.")
        last = session.get("seen")
        if session.get("user") and last and datetime.now() - datetime.fromisoformat(last) > timedelta(minutes=30):
            session.clear()
        if session.get("user"):
            session["seen"] = datetime.now().isoformat(timespec="seconds")

    @app.after_request
    def _headers(resp):
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def _ctx():
        token = session.get("csrf", "")
        return {"csrf": lambda: Markup(f'<input type="hidden" name="csrf" value="{escape(token)}">'), "me": session.get("user"),
                "modules": TOGGLE_MODULES}

    def login_required(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not session.get("user"):
                return redirect(url_for("login"))
            return fn(*a, **kw)
        return wrapper

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if reg.admin_count() == 0:
            return render_template("message.html", text="No platform administrator yet. On the server run:  python manage.py platform-admin")
        if request.method == "POST":
            fails = session.get("fails", 0)
            locked = session.get("locked_until")
            if locked and datetime.now() < datetime.fromisoformat(locked):
                flash("Too many wrong passwords. Wait 15 minutes.", "error")
            elif reg.check_admin(request.form.get("username"), request.form.get("password")):
                user = request.form["username"].strip().lower()
                session.clear()
                session["user"], session["csrf"] = user, secrets.token_hex(16)
                session["seen"] = datetime.now().isoformat(timespec="seconds")
                reg.log(user, "login")
                return redirect(url_for("index"))
            else:
                session["fails"] = fails + 1
                if fails + 1 >= MAX_FAILS:
                    session["locked_until"] = (datetime.now() + timedelta(minutes=15)).isoformat()
                    session["fails"] = 0
                reg.log((request.form.get("username") or "")[:40], "failed login", request.remote_addr or "")
                flash("Wrong username or password.", "error")
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/")
    @login_required
    def index():
        rows = []
        for h in reg.hospitals():
            stats = {}
            try:
                from ..models import Patient, User
                with dispatcher.app_for(h["code"]).app_context():
                    stats = {"patients": Patient.query.count(), "users": User.query.filter_by(active=True).count()}
            except Exception as exc:  # show the problem, do not break the console
                stats = {"error": str(exc)[:120]}
            rows.append((h, stats))
        return render_template("index.html", rows=rows, log=reg.recent_log(), themes=THEMES)

    @app.route("/new", methods=["POST"])
    @login_required
    def new():
        f = request.form
        code = f.get("code", "").strip().lower()
        hosts = [x for x in f.get("hosts", "").replace(" ", ",").split(",") if x]
        taken = [x for x in hosts if reg.host_taken(x)]
        if taken:
            flash(f"Address already used by another hospital: {', '.join(taken)}", "error")
            return redirect(url_for("index"))
        if len(f.get("name", "").strip()) < 3:
            flash("Write the hospital's name.", "error")
            return redirect(url_for("index"))
        try:
            h, pw = provision(reg, code, f["name"], hosts=hosts, admin_username=f.get("admin_username", "admin"),
                              admin_name=f.get("admin_name", "Administrator"), theme=f.get("theme", "blue"))
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("index"))
        reg.log(session["user"], "create hospital", code)
        return render_template("created.html", h=h, pw=pw, username=f.get("admin_username", "admin").strip().lower() or "admin")

    @app.route("/h/<code>", methods=["GET", "POST"])
    @login_required
    def edit(code):
        h = reg.get(code) or abort(404)
        if request.method == "POST":
            f = request.form
            action = f.get("action")
            if action == "save":
                hosts = [x for x in f.get("hosts", "").replace(" ", ",").split(",") if x]
                taken = [x for x in hosts if reg.host_taken(x, except_code=code)]
                if taken:
                    flash(f"Address already used by another hospital: {', '.join(taken)}", "error")
                    return redirect(url_for("edit", code=code))
                off = [m for m in TOGGLE_MODULES if f.get(f"m_{m}") != "1"]
                active = f.get("active") == "1"
                if h["is_default"] and not active:
                    flash("The default hospital cannot be deactivated. Make another hospital the default first.", "error")
                    return redirect(url_for("edit", code=code))
                reg.update(code, name=f.get("name", h["name"]).strip()[:120] or h["name"], hosts=hosts, disabled_modules=off,
                           active=active, **({"is_default": True} if f.get("is_default") == "1" else {}))
                dispatcher.reload(code)
                reg.log(session["user"], "edit hospital", f"{code} off={','.join(off)} active={active}")
                flash("Saved. Changes apply now.", "ok")
            elif action in ("backup", "drill"):
                from ..backup import run_backup
                from ..golive import restore_drill, save_drill
                happ = dispatcher.app_for(code)
                try:
                    if action == "backup":
                        path = run_backup(happ)
                        flash(f"Backup saved: {path}", "ok")
                    else:
                        with happ.app_context():
                            result = restore_drill(happ)
                            save_drill(result)
                        flash("Restore drill passed." if result["ok"] else "Restore drill FAILED - open the hospital's Go-live checklist.",
                              "ok" if result["ok"] else "error")
                    reg.log(session["user"], action, code)
                except Exception as exc:
                    flash(f"{action} failed: {exc}", "error")
            return redirect(url_for("edit", code=code))
        return render_template("edit.html", h=h)

    return app
