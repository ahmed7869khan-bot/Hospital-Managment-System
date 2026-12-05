"""Log in / out, first-run setup, password change."""
import secrets

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for

from ..extensions import db
from ..models import Setting, User, now
from ..security import audit, password_problem, register_failed_login

bp = Blueprint("auth", __name__)


def _no_users():
    return db.session.query(User.id).first() is None


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    """First start only: name the hospital and create the first admin account."""
    if not _no_users():
        return redirect(url_for("auth.login"))
    f = request.form
    if request.method == "POST":
        username = f.get("username", "").strip().lower()
        problem = password_problem(f.get("password", ""), username)
        if not f.get("hospital_name", "").strip() or not username or not f.get("name", "").strip():
            flash("Hospital name, your name and a username are required.", "error")
        elif problem:
            flash(problem, "error")
        elif f.get("password") != f.get("password2"):
            flash("The two passwords do not match.", "error")
        else:
            Setting.put("hospital_name", f["hospital_name"].strip())
            for key in ("hospital_address", "hospital_phone", "hospital_gstin"):
                Setting.put(key, f.get(key, "").strip())
            u = User(username=username, name=f["name"].strip(), role="admin", must_change_password=False)
            u.set_password(f["password"])
            db.session.add(u)
            db.session.commit()
            flash("Setup complete. Log in with your new admin account.", "ok")
            return redirect(url_for("auth.login"))
    return render_template("setup.html", f=f)


def site_info():
    """Text and pictures for the public login page, all editable by the admin in Settings."""
    from .printing import image_path
    get = Setting.get
    return {"phone": get("hospital_phone"), "email": get("hospital_email"), "address": get("hospital_address"),
            "eyebrow": get("login_eyebrow") or "Hospital Center",
            "title": get("login_title") or "Healthcare for Family’s Health",
            "lead": get("login_lead") or "One connected system for appointments, doctors, lab, pharmacy, billing and beds, so every patient gets faster, safer care.",
            "hours": get("hospital_open_hours") or "Mon - Sat: 8:00am to 8:00pm\nEmergency: 24 x 7",
            "services": get("hospital_services") or "OPD and inpatient care\nLab, pharmacy and emergency",
            "has_logo": image_path("logo") is not None, "has_hero": image_path("hero") is not None,
            "picture": get("login_picture") or "photo_checkup"}


@bp.route("/branding/<kind>")
def branding(kind):
    """Logo and login-page photo. Public, because they appear before anyone logs in."""
    from flask import abort, send_file
    from .printing import image_path
    if kind not in ("logo", "hero"):
        abort(404)
    p = image_path(kind)
    if not p:
        abort(404)
    resp = send_file(p, max_age=300)
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@bp.route("/login", methods=["GET", "POST"])
def login():
    if _no_users():
        return redirect(url_for("auth.setup"))
    if request.args.get("timeout"):
        flash("You were logged out after a period of no activity.", "error")
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        u = User.query.filter_by(username=username).first()
        if u and u.locked_until and u.locked_until > now():
            flash(f"Too many wrong passwords. Try again after {u.locked_until:%H:%M}, or ask the admin to unlock you.", "error")
        elif u and u.active and u.check_password(request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["uid"] = u.id
            session["csrf"] = secrets.token_hex(16)
            u.failed_logins, u.locked_until, u.last_login = 0, None, now()
            g.user = u
            audit("login", "user", u.id)
            db.session.commit()
            from .. import HOME
            nxt = request.args.get("next", "")
            if u.must_change_password:
                return redirect(url_for("auth.change_password"))
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for(HOME[u.role]))
        else:
            if u:
                register_failed_login(u)
                g.user = None
                db.session.add(u)
                from ..models import AuditLog
                db.session.add(AuditLog(user_id=u.id, action="failed login", entity="user", entity_id=u.id, ip=request.remote_addr or ""))
                db.session.commit()
            flash("Wrong username or password.", "error")
    return render_template("login.html", site=site_info())


@bp.route("/logout", methods=["POST"])
def logout():
    if g.get("user"):
        audit("logout", "user", g.user.id)
        db.session.commit()
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/change-password", methods=["GET", "POST"])
def change_password():
    if request.method == "POST":
        f = request.form
        problem = password_problem(f.get("new", ""), g.user.username)
        if not g.user.check_password(f.get("current", "")):
            flash("Your current password is wrong.", "error")
        elif problem:
            flash(problem, "error")
        elif f.get("new") != f.get("new2"):
            flash("The two new passwords do not match.", "error")
        elif f.get("new") == f.get("current"):
            flash("Choose a password different from the current one.", "error")
        else:
            g.user.set_password(f["new"])
            g.user.must_change_password = False
            audit("change password", "user", g.user.id)
            db.session.commit()
            flash("Password changed.", "ok")
            from .. import HOME
            return redirect(url_for(HOME[g.user.role]))
    return render_template("change_password.html", min_len=current_app.config["MIN_PASSWORD_LENGTH"])
