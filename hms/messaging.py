"""Patient messages: booking confirmation, reminder the day before, report ready.

Every message goes into the Outbox (table `messages`). If an SMS provider is set up (Settings > Patient messages, with
SMS_API_KEY in .env and DLT-approved templates), it is sent automatically. Otherwise staff send it from the Outbox with
WhatsApp (one click opens WhatsApp with the text ready). Patients who opted out (Edit patient) get nothing.
Messages never contain diagnoses or results - only times and "your report is ready".
"""
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import date, timedelta

from .extensions import db
from .models import Appointment, Message, Patient, Setting, now

KINDS = {"confirm": "Booking confirmation", "reminder": "Reminder (day before)", "report": "Report ready", "custom": "Other",
         "family": "Family update"}
DEFAULTS = {
    "confirm": "{hospital}: Dear {name}, your appointment with {doctor} is booked for {date} at {time}. "
               "Please come 15 minutes early with old reports. Call {phone} to change it.",
    "reminder": "{hospital}: Reminder - {name}, your appointment with {doctor} is tomorrow, {date} at {time}. Call {phone} if you cannot come.",
    "report": "{hospital}: Dear {name}, your test report is ready. Please collect it from the hospital or ask your doctor. Help: {phone}",
}


def template(kind):
    return Setting.get(f"msg_tpl_{kind}") or DEFAULTS.get(kind, "")


def render(kind, **vals):
    vals.setdefault("hospital", Setting.get("hospital_name") or "Hospital")
    vals.setdefault("phone", Setting.get("hospital_phone") or "")
    text = template(kind)
    for k, v in vals.items():
        text = text.replace("{" + k + "}", str(v))
    return re.sub(r"\{[a-z_]+\}", "", text)[:640]


def wa_link(phone, text):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    return f"https://wa.me/{digits}?text={urllib.parse.quote(text)}" if len(digits) >= 11 else ""


def provider_ready():
    return Setting.get("sms_provider") == "http" and bool(Setting.get("sms_url")) and bool(os.environ.get("SMS_API_KEY"))


def send_sms(msg, template_id=None):
    """Send through the hospital's HTTP SMS gateway (any Indian DLT gateway with a URL API). Returns (ok, ref_or_error).
    `template_id` is the DLT template ID of this exact text; without it the ID set for the message kind is used."""
    url_tpl = Setting.get("sms_url")
    values = {"key": os.environ.get("SMS_API_KEY", ""), "sender": Setting.get("sms_sender") or "", "to": re.sub(r"\D", "", msg.to)[-10:],
              "to91": "91" + re.sub(r"\D", "", msg.to)[-10:], "text": msg.text, "template_id": template_id if template_id is not None else (Setting.get(f"sms_tpl_id_{msg.kind}") or "")}
    url = url_tpl
    for k, v in values.items():
        url = url.replace("{" + k + "}", urllib.parse.quote(v))
    if not url.startswith("https://"):
        return False, "The SMS gateway address must start with https://"
    try:
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": "HMS"})
        with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310 (https only, admin-configured)
            body = resp.read(300).decode("utf-8", "replace")
            if 200 <= resp.status < 300 and "error" not in body.lower():
                return True, body[:80]
            return False, f"HTTP {resp.status}: {body[:150]}"
    except Exception as exc:  # network / provider error: keep the message for manual sending
        return False, str(exc)[:200]


def queue(patient, kind, text, ref_type="", ref_id=None, user_id=None, to=None, template_id=None):
    """Add a message unless the patient opted out, has no mobile, or the same message was already made.
    `to` sends to another number (a family attendant) instead of the patient's own phone. `template_id` is the DLT
    template ID of this text; an empty one means the text is not registered, so it is not tried by SMS (operators
    refuse it) and waits in the Outbox for WhatsApp."""
    if patient is None:
        return None
    number = patient.phone if to is None else to
    if not patient.messages_ok or len(re.sub(r"\D", "", number or "")) < 10:
        return None
    if ref_type and Message.query.filter_by(kind=kind, ref_type=ref_type, ref_id=ref_id).filter(Message.status != "cancelled").first():
        return None
    m = Message(patient_id=patient.id, to=number, kind=kind, text=text, ref_type=ref_type, ref_id=ref_id)
    db.session.add(m)
    if provider_ready() and template_id == "":
        m.status, m.error = "queued", "No DLT template ID for this text (Settings > Family updates): send it by WhatsApp"
    elif provider_ready():
        ok, info = send_sms(m, template_id)
        m.channel = "sms"
        if ok:
            m.status, m.sent_at, m.provider_ref = "sent", now(), info
        else:
            m.status, m.error = "queued", info  # stays in the Outbox for WhatsApp
    return m


def appointment_vals(a):
    return {"name": a.patient.name.split()[0] if a.patient.name else "", "doctor": a.doctor.name, "date": f"{a.date:%d %b %Y}", "time": a.time}


def confirm_appointment(a):
    if a.mode == "Video":
        return None  # the video invitation (with the link) is sent from Appointments
    return queue(a.patient, "confirm", render("confirm", **appointment_vals(a)), "appointment", a.id)


def queue_reminders(day=None):
    """Reminders for everyone booked on `day` (default tomorrow). Safe to run more than once."""
    day = day or date.today() + timedelta(days=1)
    n = 0
    for a in Appointment.query.filter_by(date=day, status="booked").all():
        if queue(a.patient, "reminder", render("reminder", **appointment_vals(a)), "appointment", a.id):
            n += 1
    return n


def report_ready(visit):
    p = db.session.get(Patient, visit.patient_id)
    return queue(p, "report", render("report", name=p.name.split()[0] if p.name else ""), "visit", visit.id)


def stats():
    return {k: Message.query.filter_by(status=k).count() for k in ("queued", "sent", "failed")}


def as_json(m):
    return json.dumps({"id": m.id, "to": m.to, "kind": m.kind, "status": m.status})
