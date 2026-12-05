"""Voice commands: turn a spoken sentence into the HMS page to open.

Understood INSIDE the HMS with simple rules (English plus common Hindi / Urdu words) - nothing is sent to an AI service,
so patient names stay in the hospital. (The browser's speech recognition itself is online - see Settings > Voice.)

Examples: "today's appointments", "tomorrow's appointments", "my queue", "new patient", "stock forecast",
"open Ramesh Kumar", "Ramesh lab report", "UH 0000012 prescription", "9811111111 bill".
Only pages the user may open are offered; every page still checks permission itself.
"""
import re
from datetime import date, timedelta

from flask import g, url_for

from .models import Bill, LabOrder, Patient, Visit

# words that may be heard -> normalised English keyword
SYNONYMS = {
    "अपॉइंटमेंट": "appointments", "अपोइंटमेंट": "appointments", "اپائنٹمنٹ": "appointments", "appointment": "appointments",
    "रिपोर्ट": "report", "رپورٹ": "report", "जांच": "report", "जाँच": "report", "ٹیسٹ": "report",
    "पर्ची": "prescription", "दवाई": "prescription", "دوائی": "prescription", "نسخہ": "prescription", "nuskha": "prescription",
    "बिल": "bill", "بل": "bill", "मरीज": "patient", "मरीज़": "patient", "مریض": "patient", "नया": "new", "نیا": "new",
    "आज": "today", "آج": "today", "कल": "tomorrow", "کل": "tomorrow", "खोलो": "open", "کھولو": "open", "दिखाओ": "show",
    "دکھاؤ": "show", "स्टॉक": "stock", "اسٹاک": "stock", "वार्ड": "ward", "وارڈ": "ward", "लैब": "lab", "لیب": "lab",
}
FILLER = {"open", "show", "find", "search", "for", "the", "of", "me", "please", "patient", "patients", "a", "an", "go", "to",
          "page", "ka", "ki", "ke", "का", "की", "के", "کا", "کی", "کے", "latest", "last", "recent", "his", "her"}

# (words that must all appear, endpoint, extra url args) - first match wins; filtered by what the user may open
PAGES = [
    ({"stock", "forecast"}, "pharmacy.forecast", {}),
    ({"forecast"}, "pharmacy.forecast", {}),
    ({"new", "patient"}, "patients.new", {}),
    ({"register"}, "patients.new", {}),
    ({"tomorrow", "appointments"}, "opd.appointments", {"tomorrow": True}),
    ({"appointments"}, "opd.appointments", {}),
    ({"queue"}, "opd.queue", {}),
    ({"clinical", "lead"}, "clinical.desk", {}),
    ({"alerts"}, "ward.alerts", {}),
    ({"ward"}, "ward.ward", {}),
    ({"beds"}, "ipd.beds", {}),
    ({"bed"}, "ipd.beds", {}),
    ({"theatre"}, "ot.board", {}),
    ({"ot"}, "ot.board", {}),
    ({"stock"}, "pharmacy.stock", {}),
    ({"pharmacy"}, "pharmacy.index", {}),
    ({"lab"}, "lab.worklist", {}),
    ({"approvals"}, "billing.approvals", {}),
    ({"billing"}, "billing.index", {}),
    ({"bills"}, "billing.index", {}),
    ({"insurance"}, "insurance.index", {}),
    ({"claims"}, "insurance.index", {}),
    ({"inbox"}, "inbox.requests", {}),
    ({"messages"}, "messages.outbox", {}),
    ({"protocols"}, "protocols.index", {}),
    ({"settings"}, "admin.settings", {}),
    ({"users"}, "admin.users", {}),
    ({"abdm"}, "admin.abdm_page", {}),
    ({"help"}, "main.help", {}),
    ({"dashboard"}, "main.dashboard", {}),
    ({"home"}, "main.home", {}),
]
TARGETS = {"report": "report", "reports": "report", "prescription": "prescription", "rx": "prescription",
           "bill": "bill", "visit": "visit", "visits": "visit"}
PATIENT_ROLES = ("reception", "doctor", "nurse", "billing", "lab", "pharmacy", "admin")


def allowed_endpoints(user):
    """The menu pages this user may open (same rule as the side menu)."""
    from flask import current_app

    from . import NAV, toggle_of
    from .permissions import decide
    out = {"main.home", "main.help"}
    for e, _label, roles in NAV:
        if toggle_of(e) in (current_app.config.get("DISABLED_MODULES") or ()):
            continue
        d = decide(user, e, "GET")
        if user.role == "admin" or d is True or (d is None and user.role in roles):
            out.add(e)
    if user.role in ("reception", "admin"):
        out.add("patients.new")
    return out


def _words(text):
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"'s\b", "", text)
    text = re.sub(r"[!-/:-@\[-`{-~।॥،؛؟“”‘]", " ", text)  # punctuation only (keeps Hindi / Urdu vowel signs)
    return [SYNONYMS.get(w, w) for w in text.split()]


def _find_patients(words):
    joined = " ".join(words)
    m = re.search(r"\bu\s*h\s*((?:\d\s*){1,10})", joined)  # "uh12", "u h 1 2", "UH0000012"
    if m:
        uhid = "UH" + re.sub(r"\s", "", m.group(1)).zfill(7)
        return Patient.query.filter(Patient.uhid == uhid).all(), uhid
    digits = re.sub(r"\D", "", joined)
    if len(digits) >= 10:
        mob = digits[-10:]
        return [p for p in Patient.query.filter(Patient.phone.like(f"%{mob}")).all()], mob
    name = [w for w in words if w not in FILLER and w not in TARGETS and not w.isdigit()]
    if not name:
        return None, ""
    q = Patient.query
    for w in name:
        q = q.filter(Patient.name.ilike(f"%{w}%"))
    return q.order_by(Patient.id.desc()).limit(20).all(), " ".join(name)


def interpret(text, user=None):
    """Returns {"url": ..., "say": ...} (url may be None when nothing fits)."""
    user = user or g.user
    words = _words(text)
    if not words:
        return {"url": None, "say": "I did not hear anything. Try again."}
    allowed = allowed_endpoints(user)
    target = next((TARGETS[w] for w in words if w in TARGETS), None)
    wordset = set(words)
    # 1. a menu page ("today's appointments", "stock forecast") - only when no patient document is asked for
    if not target:
        for need, ep, extra in PAGES:
            if need <= wordset and ep in allowed:
                args = {}
                if extra.get("tomorrow"):
                    args["date"] = (date.today() + timedelta(days=1)).isoformat()
                return {"url": url_for(ep, **args), "say": f"Opening {ep.split('.')[-1].replace('_', ' ')}."}
    # 2. a patient (by UHID, mobile or name), optionally with a document
    if user.role not in PATIENT_ROLES:
        return {"url": None, "say": "I did not understand. Try a page name, for example 'billing' or 'stock forecast'."}
    found, said = _find_patients(words)
    if found is None:
        return {"url": None, "say": "Say the patient's name, UHID or mobile number."}
    if not found:
        return {"url": url_for("patients.index", q=said), "say": f"No patient found for '{said}'."}
    if len(found) > 1:
        return {"url": url_for("patients.index", q=said), "say": f"{len(found)} patients match '{said}'. Choose one."}
    p = found[0]
    if target == "report":
        o = LabOrder.query.filter_by(patient_id=p.id, status="reported").order_by(LabOrder.id.desc()).first()
        if o and o.visit_id:
            return {"url": url_for("print.lab_report", vid=o.visit_id), "say": f"Latest lab report of {p.name}."}
        return {"url": url_for("patients.detail", pid=p.id), "say": f"{p.name} has no signed-off lab report yet."}
    if target == "prescription":
        v = Visit.query.filter_by(patient_id=p.id).order_by(Visit.id.desc()).first()
        if v:
            return {"url": url_for("print.prescription", vid=v.id), "say": f"Latest prescription of {p.name}."}
        return {"url": url_for("patients.detail", pid=p.id), "say": f"{p.name} has no visit yet."}
    if target == "visit" and user.role in ("doctor", "nurse", "admin"):
        v = Visit.query.filter_by(patient_id=p.id).order_by(Visit.id.desc()).first()
        if v:
            return {"url": url_for("opd.visit", vid=v.id), "say": f"Latest visit of {p.name}."}
    if target == "bill" and "billing.index" in allowed:
        b = Bill.query.filter(Bill.patient_id == p.id, Bill.status != "cancelled").order_by(Bill.id.desc()).first()
        if b:
            return {"url": url_for("billing.bill", bid=b.id), "say": f"Latest bill of {p.name}."}
    return {"url": url_for("patients.detail", pid=p.id), "say": f"Opening {p.name}."}
