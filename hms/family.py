"""Family tracker: status-only updates to consented attendants, and the no-login timeline link.

All rules live here. Hooks in the IPD, OT, ward and billing screens call record() / record_surgery() before their own
commit. Nothing clinical is ever put in a message or on the tracker page: only the time, a status label, the ward/bed
or theatre name, the hospital name and phone, the visiting hours and the link.
"""
import re
import secrets
from datetime import timedelta

from flask import current_app, g, url_for

from . import messaging
from .extensions import db
from .models import Admission, FamilyContact, Setting, TrackerEvent, now

AFTER_DISCHARGE = ("discharge_start", "ready_home")  # the only updates sent once the patient is discharged
LINK_HOURS = 24  # the tracker link works while the patient is admitted and for 24 hours after discharge
BAD_LINK_LIMIT = 30  # wrong / expired / removed links per IP address per hour (stops link guessing)
LINK_VIEW_LIMIT = 60  # views of one attendant's own link per hour; families behind one proxy or Wi-Fi do not block each other

# kind -> (English label, Urdu label). The kind is also the name of its message template.
EVENTS = {
    "admitted": ("Admitted", "داخل کیا گیا"),
    "ot_in": ("Shifted to theatre", "آپریشن تھیٹر منتقل"),
    "ot_start": ("Surgery started", "آپریشن شروع ہوا"),
    "ot_done": ("Surgery completed", "آپریشن مکمل ہوا"),
    "back_ward": ("Back to ward", "واپس وارڈ میں"),
    "transfer": ("Moved to another bed", "دوسرے بستر پر منتقل"),
    "discharge_start": ("Discharge started", "ڈسچارج کا عمل شروع"),
    "ready_home": ("Ready to go home", "گھر جانے کے لیے تیار"),
}
WELCOME_EN = ("{hospital}: Dear {name}, you will now get updates about {patient_first}. Current place: {place}. "
              "Visiting hours: {visiting}. Timeline: {link} Help: {phone}")
WELCOME_UR = ("{hospital}: محترم {name}، آپ کو {patient_first} کے بارے میں اپ ڈیٹس ملتی رہیں گی۔ موجودہ جگہ: {place}۔ "
              "ملاقات کے اوقات: {visiting}۔ تفصیل: {link} مدد: {phone}")
EVENT_EN = "{hospital}: Dear {name}, {patient_first}: {status} at {time} ({place}). Visiting hours: {visiting}. Updates: {link} Help: {phone}"
EVENT_UR = "{hospital}: محترم {name}، {patient_first}: {status} ({time}) - {place}۔ ملاقات: {visiting}۔ تفصیل: {link} مدد: {phone}"
# template key -> (English default, Urdu default); the admin can replace either in Settings > Family updates
DEFAULTS = {"welcome": (WELCOME_EN, WELCOME_UR), **{k: (EVENT_EN, EVENT_UR) for k in EVENTS}}


def enabled():
    """Tracker on for this hospital, and the Inpatient module (which it belongs to) is not switched off."""
    return Setting.get("family_tracker") == "on" and "ipd" not in (current_app.config.get("DISABLED_MODULES") or ())


def visiting_hours():
    return Setting.get("fam_visiting").strip() or "ask at the reception"


def normalise_mobile(raw):
    """The 10-digit mobile, or "" if it is not one. Accepts the usual ways staff type it: 98xxxxxxxx, 098xxxxxxxx,
    +91 98xxxxxxxx, 91 98xxxxxxxx and 0091 98xxxxxxxx. WhatsApp links and SMS need the plain 10 digits."""
    digits = re.sub(r"\D", "", raw or "")
    for prefix in ("0091", "91", "0"):
        if len(digits) == 10 + len(prefix) and digits.startswith(prefix):
            digits = digits[len(prefix):]
            break
    return digits if len(digits) == 10 and digits[0] in "6789" else ""  # Indian mobiles start with 6, 7, 8 or 9


def location_of(admission):
    b = admission.bed
    return f"{b.ward}, bed {b.bed_no}" if b else ""


def template_for(key, lang="en"):
    if lang == "ur":
        return Setting.get(f"fam_tpl_{key}_ur").strip() or DEFAULTS[key][1]
    return Setting.get(f"fam_tpl_{key}").strip() or DEFAULTS[key][0]


def _fill(text, rtl=False, **vals):
    """Fill the placeholders. Unknown placeholders are removed, and the text is kept inside the outbox size limit.
    In an Urdu (right-to-left) text each value is wrapped in Unicode isolates (FSI ... PDI), so English names, times,
    bed numbers, links and phone numbers keep their own reading order on the phone, and the text starts with a
    right-to-left mark (RLM) so the phone lays out the whole message right to left even when it begins with an English value."""
    vals = {"hospital": Setting.get("hospital_name") or "Hospital", "phone": Setting.get("hospital_phone") or "", **vals}
    for k, v in vals.items():
        v = str(v)
        text = text.replace("{" + k + "}", f"⁨{v}⁩" if rtl and v else v)
    text = re.sub(r"\{[a-z_]+\}", "", text)
    return (("‏" + text) if rtl else text)[:640]


def track_url(contact):
    """The link families open. Uses Settings > Family updates > public web address when set, so the link works outside
    the hospital even when the staff member opened the HMS by a local address (e.g. http://192.168.1.10:8000)."""
    base = Setting.get("fam_public_url").strip().rstrip("/")
    if base:
        return base + url_for("family.track", token=contact.token)
    return url_for("family.track", token=contact.token, _external=True)


def dlt_template_id(key, lang="en"):
    """The DLT template ID registered for this family text ("" when the hospital has not registered it)."""
    return Setting.get(f"sms_tpl_id_fam_{key}" + ("_ur" if lang == "ur" else "")).strip()


def _send(contact, admission, key, event=None):
    """Queue one status-only message for one attendant (dedupe per attendant and per event is done by messaging.queue)."""
    lang = "ur" if contact.lang == "ur" else "en"
    first = admission.patient.name.split()[0] if admission.patient.name else ""
    if event is None:  # welcome message when an attendant is added
        text = _fill(template_for(key, lang), rtl=lang == "ur", name=contact.name, patient_first=first, place=location_of(admission),
                     visiting=visiting_hours(), link=track_url(contact))
        ref_id = 0
    else:
        label = EVENTS[key][1 if lang == "ur" else 0]
        text = _fill(template_for(key, lang), rtl=lang == "ur", name=contact.name, patient_first=first, status=label, place=event.location,
                     time=f"{event.at:%d %b %H:%M}", visiting=visiting_hours(), link=track_url(contact))
        ref_id = event.id
    return messaging.queue(admission.patient, "family", text, ref_type=f"fam{contact.id}", ref_id=ref_id, to=contact.phone,
                           template_id=dlt_template_id(key, lang))


def record(admission, kind, location="", surgery=None, ref=""):
    """Store a tracker event once, and queue one message per active attendant. Returns the event, or None when the
    tracker is off or the event was already recorded. The caller commits the session."""
    if admission is None or kind not in EVENTS or not enabled():
        return None
    if admission.status != "admitted" and (kind not in AFTER_DISCHARGE or not link_open(admission)):
        return None  # the patient has gone home; late news (after the link has closed) is not sent
    surgery_id = surgery.id if surgery is not None else None
    if TrackerEvent.query.filter_by(admission_id=admission.id, kind=kind, surgery_id=surgery_id, ref=ref).first():
        return None
    ev = TrackerEvent(admission_id=admission.id, surgery_id=surgery_id, kind=kind, location=(location or location_of(admission))[:120],
                      at=now(), created_by=g.user.id if g.get("user") else None, ref=ref)
    db.session.add(ev)
    db.session.flush()
    for contact in active_contacts(admission.id):
        _send(contact, admission, kind, ev)
    return ev


def record_surgery(surgery, kind):
    """Theatre events name the theatre; 'back to ward' names the bed the patient returns to."""
    admission = db.session.get(Admission, surgery.admission_id)
    location = "" if kind == "back_ward" or surgery.theatre is None else surgery.theatre.name
    return record(admission, kind, location, surgery=surgery)


def active_contacts(admission_id):
    return FamilyContact.query.filter_by(admission_id=admission_id, active=True).order_by(FamilyContact.id).all()


def add_contact(admission, name, phone, relation, lang, consent_by, consent_name, added_by_id):
    """Save an attendant with their consent and queue the welcome message. The caller commits."""
    contact = FamilyContact(patient_id=admission.patient_id, admission_id=admission.id, name=name, phone=phone, relation=relation,
                            lang="ur" if lang == "ur" else "en", consent_by=consent_by, consent_name=consent_name,
                            token=secrets.token_urlsafe(16), active=True, added_by=added_by_id, added_at=now())
    db.session.add(contact)
    db.session.flush()
    _send(contact, admission, "welcome")
    return contact


def timeline(admission_id):
    return TrackerEvent.query.filter_by(admission_id=admission_id).order_by(TrackerEvent.at, TrackerEvent.id).all()


def link_open(admission):
    """The link works while the patient is in hospital and for 24 hours after discharge."""
    if admission.status == "admitted":
        return True
    return admission.discharged_at is not None and now() - admission.discharged_at < timedelta(hours=LINK_HOURS)
