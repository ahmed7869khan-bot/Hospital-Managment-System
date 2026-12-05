"""Family tracker: staff add and remove attendants on an admission, and the public no-login timeline link."""
import hmac
from datetime import timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import family
from ..extensions import db
from ..i18n import tl
from ..models import Admission, AuditLog, FamilyContact, Message, Setting, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("family", __name__)
REFUSED, VIEWED = "tracker link refused", "tracker link viewed"


@bp.route("/ipd/<int:aid>/family", methods=["POST"])
@roles_required("reception", "doctor", "nurse")
def update(aid):
    a = get_or_404(Admission, aid)
    f = request.form
    if f.get("action") == "remove":
        c = db.session.get(FamilyContact, f.get("contact_id", type=int) or 0)
        if not c or c.admission_id != a.id or not c.active:
            flash("That attendant is not on this admission.", "error")
        else:
            c.active, c.removed_at = False, now()
            Message.query.filter_by(ref_type=f"fam{c.id}", status="queued").update({Message.status: "cancelled"}, synchronize_session=False)
            audit("family attendant removed", "admission", a.id)
            db.session.commit()
            flash(f"{c.name} removed. They will get no more updates, and their link no longer works.", "ok")
    elif not family.enabled():
        flash("Family updates are switched off (Settings > Family updates).", "error")
    elif a.status != "admitted":
        flash("This patient has been discharged. Attendants can no longer be added.", "error")
    else:
        name = f.get("name", "").strip()[:120]
        digits = family.normalise_mobile(f.get("phone", ""))
        consent_by = f.get("consent_by")
        consent_name = f.get("consent_name", "").strip()[:120]
        error = ""
        if len(name) < 2:
            error = "Write the attendant's name."
        elif not digits:
            error = "Enter a valid 10-digit mobile number."
        elif FamilyContact.query.filter_by(admission_id=a.id, phone=digits, active=True).first():
            error = "This mobile number already gets updates for this patient."
        elif f.get("consent") != "1" or consent_by not in ("patient", "next_of_kin") or len(consent_name) < 2:
            error = "Record the consent: who gave it (patient or next of kin), their name, and tick the box."
        if error:
            flash(error, "error")
        else:
            relation = f.get("relation", "").strip()[:40]
            contact = family.add_contact(a, name, digits, relation, f.get("lang"), consent_by, consent_name, g.user.id)
            audit("family attendant added", "admission", a.id, f"{consent_by}, {relation}")
            welcome = Message.query.filter_by(kind="family", ref_type=f"fam{contact.id}", ref_id=0).first()
            db.session.commit()
            if welcome:
                flash(f"{name} added. The welcome message is queued or already sent (see Patient messages).", "ok")
            else:
                flash(f"{name} added, but no welcome message was queued because the patient has opted out of messages.", "ok")
    return redirect(url_for("ward.chart", aid=aid) + "#family")


def _too_many():
    return render_template("message.html", title="Too many requests", text="Please wait an hour and try again."), 429


@bp.route("/track/<token>")
def track(token):
    """Timeline for an attendant. Public, no login. Only the time, status, place and visiting hours are shown."""
    hour_ago = now() - timedelta(hours=1)
    if not family.enabled():
        return render_template("family_track.html", state="off", lang="en", tr=lambda s: tl(s, "en"),
                               hospital_name=Setting.get("hospital_name") or "Hospital")
    c = FamilyContact.query.filter_by(token=token).first()
    a = db.session.get(Admission, c.admission_id) if c else None
    if c is None or a is None or not hmac.compare_digest(c.token, token) or not c.active or not family.link_open(a):
        # Only links that do not work count against the address (stops link guessing). A working link is never
        # blocked here, so families behind one proxy or hospital Wi-Fi are not shut out by old or wrong links.
        ip = (request.remote_addr or "")[:45]
        refused = AuditLog.query.filter(AuditLog.ip == ip, AuditLog.action == REFUSED, AuditLog.at >= hour_ago).count()
        if refused >= family.BAD_LINK_LIMIT:
            return _too_many()
        audit(REFUSED, "family", None)
        db.session.commit()
        return render_template("message.html", title="Not found", text="That link is not valid any more."), 404
    views = AuditLog.query.filter(AuditLog.action == VIEWED, AuditLog.entity == "family_contact", AuditLog.entity_id == c.id,
                                  AuditLog.at >= hour_ago).count()
    if views >= family.LINK_VIEW_LIMIT:  # limit per attendant link, not per address
        return _too_many()
    audit(VIEWED, "family_contact", c.id, f"admission {a.id}")
    db.session.commit()
    lang = "ur" if c.lang == "ur" else "en"
    events = [{"at": e.at, "label": family.EVENTS[e.kind][1 if lang == "ur" else 0], "location": e.location}
              for e in family.timeline(a.id)]
    return render_template("family_track.html", state="ok", lang=lang, tr=lambda s: tl(s, lang), events=events,
                           first=a.patient.name.split()[0] if a.patient.name else "", place=family.location_of(a),
                           visiting=family.visiting_hours(), hospital_name=Setting.get("hospital_name") or "Hospital",
                           phone=Setting.get("hospital_phone") or "")
