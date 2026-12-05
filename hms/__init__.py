"""Hospital Management System - application factory."""
import warnings
from datetime import date, datetime
from decimal import Decimal

from flask import Flask, g, render_template, request, session
from markupsafe import Markup, escape
from sqlalchemy import exc as sa_exc

from .config import Config
from .extensions import db, migrate

# SQLite stores decimals as text; values are rounded to 2 places in billing.money(), so this warning is expected.
warnings.filterwarnings("ignore", category=sa_exc.SAWarning, message=".*Decimal objects natively.*")

NAV = [  # (endpoint, label, roles that see it; admin sees everything)
    ("main.dashboard", "Dashboard", {"management"}),
    ("opd.appointments", "Appointments", {"reception", "doctor", "nurse"}),
    ("opd.queue", "OPD queue", {"doctor", "nurse"}),
    ("inbox.requests", "Online requests", {"reception"}),
    ("messages.outbox", "Patient messages", {"reception"}),
    ("patients.index", "Patients", {"reception", "doctor", "nurse", "billing", "lab", "pharmacy"}),
    ("ai.index", "AI Assistant", {"doctor", "management"}),
    ("ai.feedback", "Website message themes (AI)", {"management"}),
    ("pharmacy.forecast", "Stock forecast", {"pharmacy", "management"}),
    ("ward.alerts", "Alerts", {"doctor", "nurse"}),
    ("ward.ward", "Ward (IPD)", {"doctor", "nurse"}),
    ("protocols.index", "Disease protocols", {"doctor", "nurse"}),
    ("clinical.desk", "Clinical lead desk", {"doctor", "management"}),
    ("ot.board", "Operation theatre", {"doctor", "nurse", "management"}),
    ("ipd.beds", "Beds & wards", {"reception", "doctor", "nurse", "management"}),
    ("lab.worklist", "Lab", {"lab", "doctor"}),
    ("pharmacy.index", "Pharmacy", {"pharmacy"}),
    ("pharmacy.stock", "Pharmacy stock", {"management"}),
    ("billing.index", "Billing", {"billing", "reception", "management"}),
    ("billing.approvals", "Bill approvals", {"management"}),
    ("insurance.index", "Insurance claims", {"billing", "management"}),
    ("admin.users", "Users", set()),
    ("admin.masters", "Master data", set()),
    ("admin.import_data", "Import Excel", set()),
    ("admin.settings", "Settings", set()),
    ("admin.permissions", "Permissions", set()),
    ("admin.go_live", "Go-live checklist", set()),
    ("admin.abdm_page", "ABDM readiness", set()),
    ("admin.audit_log", "Audit log", {"management"}),
    ("main.help", "Help", {"management", "reception", "doctor", "nurse", "lab", "pharmacy", "billing"}),
]
# Modules a hospital can switch off (multi-hospital platform). Core modules (patients, OPD, billing, admin) always stay on.
TOGGLE_MODULES = {"website": "Public website", "ipd": "Inpatient (admissions, ward, beds)", "ot": "Operation theatre",
                  "lab": "Lab and imaging", "pharmacy": "Pharmacy and stock", "insurance": "Insurance / TPA desk",
                  "ai": "AI assistant", "protocols": "Disease protocols"}
_BP_TOGGLE = {"site": "website", "inbox": "website", "ipd": "ipd", "ward": "ipd", "family": "ipd", "ot": "ot", "lab": "lab", "pharmacy": "pharmacy",
              "insurance": "insurance", "ai": "ai", "protocols": "protocols"}
_PRINT_TOGGLE = {"lab_report": "lab", "discharge": "ipd", "op_note": "ot", "pharmacy_invoice": "pharmacy", "purchase_order": "pharmacy"}


def toggle_of(endpoint):
    if not endpoint or "." not in endpoint:
        return None
    bp, name = endpoint.split(".", 1)
    return _PRINT_TOGGLE.get(name) if bp == "print" else _BP_TOGGLE.get(bp)


THEMES = {"blue": "Medical blue", "teal": "Teal", "green": "Green", "purple": "Purple", "maroon": "Maroon"}
HOME = {"admin": "main.dashboard", "management": "main.dashboard", "reception": "opd.appointments", "doctor": "opd.queue",
        "nurse": "opd.queue", "lab": "lab.worklist", "pharmacy": "pharmacy.index", "billing": "billing.index"}


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config(overrides))
    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)

    from . import models  # noqa: F401  (register tables)
    from .security import init_security
    init_security(app)

    @app.before_request
    def _module_switch():
        """A module switched off for this hospital (platform console) is not reachable at all."""
        from flask import abort, redirect, url_for
        off = app.config.get("DISABLED_MODULES") or ()
        mod = toggle_of(request.endpoint)
        if mod and mod in off:
            if request.endpoint == "site.index":
                return redirect(url_for("auth.login"))
            abort(404)

    from .views import admin, ai, auth, billing, cards, clinical, family, voice, icd, insurance, ipd, lab, main, messages, opd, ot, patients, pharmacy, portal, printing, protocols, site, ward
    for bp in (auth.bp, main.bp, patients.bp, opd.bp, lab.bp, pharmacy.bp, ipd.bp, billing.bp, admin.bp, printing.bp, ward.bp, protocols.bp, ai.bp, site.bp, site.inbox, icd.bp, ot.bp, insurance.bp, cards.bp, messages.bp, portal.bp, clinical.bp, voice.bp, family.bp):
        app.register_blueprint(bp)

    @app.template_filter("inr")
    def inr(v):
        v = Decimal(str(v or 0))
        return "₹" + (f"{v:,.0f}" if v == v.to_integral_value() else f"{v:,.2f}")

    @app.template_filter("qty")
    def qty(v):
        v = Decimal(str(v or 0)).normalize()
        return f"{v:f}"

    @app.template_filter("dt")
    def dt(v):
        return v.strftime("%d %b %Y %H:%M") if v else ""

    @app.template_filter("d")
    def d(v):
        return v.strftime("%d %b %Y") if v else ""

    @app.context_processor
    def inject():
        from .models import Setting
        user = g.get("user")
        from .permissions import decide
        nav = []
        for e, l, roles in NAV:
            if not user:
                break
            if toggle_of(e) in (app.config.get("DISABLED_MODULES") or ()):
                continue
            d = decide(user, e, "GET")
            if user.role == "admin" or d is True or (d is None and user.role in roles):
                nav.append((e, l))
        if user and user.role in ("doctor", "nurse", "admin") and request.endpoint != "static":
            try:
                from .views.ward import alert_count
                n = alert_count()
                nav = [(e, f"{l} ({n})" if e == "ward.alerts" and n else l) for e, l in nav]
            except Exception:  # never let the badge break a page
                pass
        try:
            hospital = Setting.get("hospital_name", "Hospital")
            theme = Setting.get("theme", "blue")
        except Exception:  # database not created yet
            hospital, theme = "Hospital", "blue"
        if theme not in THEMES:
            theme = "blue"
        token = session.get("csrf", "")
        from .permissions import can
        try:
            voice = user is not None and Setting.get("voice_enabled") == "1"  # voice search + commands: all staff
            voice_lang = Setting.get("voice_lang") or "en-IN"
        except Exception:
            voice, voice_lang = False, "en-IN"
        try:
            from . import ai as _ai
            ai_tidy = user is not None and user.role in ("doctor", "nurse") and _ai.ready()
        except Exception:
            ai_tidy = False
        return {"me": user, "nav": nav, "can": can, "voice": voice, "voice_lang": voice_lang, "ai_tidy": ai_tidy, "csrf_token": token, "today": date.today(), "now_dt": datetime.now(), "hospital_name": hospital, "theme": theme,
                "csrf": lambda: Markup(f'<input type="hidden" name="csrf" value="{escape(token)}">')}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("message.html", title="Not allowed", text="Your role cannot open this page."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("message.html", title="Not found", text="That record does not exist."), 404

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("message.html", title="Please try again", text=getattr(e, "description", "Bad request.")), 400

    from .cli import register_cli
    register_cli(app)
    return app
