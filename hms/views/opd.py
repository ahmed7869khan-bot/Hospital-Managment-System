"""Appointments, check-in, OPD queue and the doctor's visit screen."""
from datetime import date, datetime

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..billing import bill_for_visit, charge
from ..extensions import db
from ..models import Admission, Appointment, Item, LabOrder, LabTest, Patient, Prescription, User, Visit, now
from ..security import audit, roles_required
from ..slots import free_slots, has_schedule, leave_on
from . import get_or_404

bp = Blueprint("opd", __name__)


def _date(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


@bp.route("/appointments")
@roles_required("reception", "doctor", "nurse")
def appointments():
    d = _date(request.args.get("date")) or date.today()
    aps = Appointment.query.filter_by(date=d).order_by(Appointment.time).all()
    return render_template("appointments.html", aps=aps, d=d,
                           doctors=User.query.filter_by(role="doctor", active=True).order_by(User.name).all(),
                           patient=db.session.get(Patient, request.args.get("patient_id", type=int) or 0))


@bp.route("/appointments/slots")
@roles_required("reception")
def appointment_slots():
    """Free slots of a doctor on a date, for the booking forms (reception may still type any other time)."""
    doc = User.query.filter_by(id=request.args.get("doctor_id", type=int) or 0, role="doctor").first()
    d = _date(request.args.get("date"))
    if not doc or not d:
        return jsonify(scheduled=False, leave="", slots=[])
    lv = leave_on(doc.id, d)
    return jsonify(scheduled=has_schedule(doc.id), leave=(lv.reason or "on leave") if lv else "",
                   slots=free_slots(doc.id, d, ignore_request=request.args.get("request_id", type=int)))


@bp.route("/appointments/new", methods=["POST"])
@roles_required("reception")
def appointment_new():
    f = request.form
    d = _date(f.get("date"))
    p = db.session.get(Patient, f.get("patient_id", type=int) or 0)
    doc = User.query.filter_by(id=f.get("doctor_id", type=int), role="doctor", active=True).first()
    tm = f.get("time", "")
    if not p or not doc or not d or len(tm) != 5:
        flash("Choose a patient, a doctor, a date and a time.", "error")
    elif d < date.today():
        flash("Appointments cannot be booked in the past.", "error")
    elif leave_on(doc.id, d):
        flash(f"{doc.name} is on leave on {d:%d %b}. Choose another date or doctor.", "error")
    elif Appointment.query.filter(Appointment.doctor_id == doc.id, Appointment.date == d, Appointment.time == tm,
                                  Appointment.status != "cancelled").first():
        flash("That doctor already has an appointment at this time.", "error")
    else:
        video = f.get("mode") == "Video"
        if video and f.get("tele_consent") != "1":
            flash("For a video consultation, tick that the patient agreed to a teleconsultation.", "error")
            return redirect(request.referrer or url_for("opd.appointments"))
        import secrets
        a = Appointment(patient_id=p.id, doctor_id=doc.id, date=d, time=tm, reason=f.get("reason", "").strip(),
                        mode="Video" if video else "In person", tele_consent=video, video_room=secrets.token_urlsafe(12) if video else "")
        db.session.add(a)
        db.session.flush()
        audit("book", "appointment", a.id, "video" if video else "")
        from ..messaging import confirm_appointment
        confirm_appointment(a)
        db.session.commit()
        flash(f"{'Video consultation' if video else 'Appointment'} booked for {p.name} with {doc.name} on {d:%d %b} at {tm}."
              + (" Send the patient the video link (WhatsApp button in Appointments)." if video else ""), "ok")
    return redirect(url_for("opd.appointments", date=(d or date.today()).isoformat()))


@bp.route("/appointments/<int:aid>/checkin", methods=["POST"])
@roles_required("reception")
def checkin(aid):
    a = get_or_404(Appointment, aid)
    if a.status != "booked":
        flash("This appointment is already checked in or closed.", "error")
        return redirect(url_for("opd.appointments", date=a.date.isoformat()))
    for _attempt in range(3):  # two desks checking in at the same moment could pick the same token
        token = (db.session.query(func.max(Appointment.token)).filter_by(date=a.date, doctor_id=a.doctor_id).scalar() or 0) + 1
        a.status, a.token, a.checked_in_at = "checked_in", token, now()
        try:
            db.session.flush()
            break
        except IntegrityError:
            db.session.rollback()
            a = get_or_404(Appointment, aid)
    v = Visit(patient_id=a.patient_id, doctor_id=a.doctor_id, appointment_id=a.id)
    db.session.add(v)
    db.session.flush()
    if a.doctor.consult_fee:
        charge(bill_for_visit(v), "Consultation", f"Consultation - {a.doctor.name}", 1, a.doctor.consult_fee, "visit", v.id)
    audit("check-in", "appointment", a.id)
    db.session.commit()
    flash(f"Checked in. Token {a.token}. Consultation fee added to the bill.", "ok")
    return redirect(url_for("opd.appointments", date=a.date.isoformat()))


@bp.route("/appointments/<int:aid>/cancel", methods=["POST"])
@roles_required("reception")
def cancel(aid):
    a = get_or_404(Appointment, aid)
    if a.status == "booked":
        a.status = "cancelled"
        audit("cancel", "appointment", a.id)
        db.session.commit()
    return redirect(url_for("opd.appointments", date=a.date.isoformat()))


@bp.route("/queue")
@roles_required("doctor", "nurse")
def queue():
    q = (Appointment.query.filter(Appointment.date == date.today(), Appointment.status.in_(["checked_in", "in_consult"])))
    if g.user.role == "doctor":
        q = q.filter(Appointment.doctor_id == g.user.id)
    entries = []
    for a in q.order_by(Appointment.token).all():
        entries.append((a, Visit.query.filter_by(appointment_id=a.id).first()))
    rounds = []
    if g.user.role == "doctor":
        rounds = Admission.query.filter_by(status="admitted", doctor_id=g.user.id).all()
    return render_template("queue.html", entries=entries, rounds=rounds)


@bp.route("/visits/<int:vid>")
@roles_required("doctor", "nurse")
def visit(vid):
    v = get_or_404(Visit, vid)
    if g.user.role == "doctor" and v.appointment and v.appointment.status == "checked_in" and v.status == "open":
        v.appointment.status = "in_consult"
    audit("view", "visit", v.id)
    db.session.commit()
    return render_template(
        "visit.html", v=v, p=v.patient,
        history=Visit.query.filter(Visit.patient_id == v.patient_id, Visit.id != v.id).order_by(Visit.id.desc()).limit(5).all(),
        labs=LabOrder.query.filter_by(visit_id=v.id).order_by(LabOrder.id).all(),
        past_labs=LabOrder.query.filter(LabOrder.patient_id == v.patient_id, LabOrder.visit_id != v.id,
                                        LabOrder.status == "reported").order_by(LabOrder.id.desc()).limit(5).all(),
        rx=Prescription.query.filter_by(visit_id=v.id).all(), rx_templates=templates_for(g.user) if g.user.role in ("doctor", "admin") else [],
        tests=LabTest.query.filter_by(active=True).order_by(LabTest.name).all(),
        items=Item.query.filter_by(active=True).order_by(Item.generic).all(),
        **suggestion_context(v.patient, visit=v))


def suggestion_context(patient, visit=None, admission=None):
    """Protocol matches and the latest AI answer for the suggestions panel."""
    from .. import ai
    from .ai import latest_for
    from .protocols import match_protocols
    if admission:
        last_round = Visit.query.filter(Visit.admission_id == admission.id, Visit.diagnosis != "").order_by(Visit.started_at.desc()).first()
        text = " ".join(x for x in (admission.final_diagnosis, last_round.diagnosis if last_round else "", admission.reason) if x)
        protos = match_protocols(text, "IPD")
        apply_url = lambda pid: url_for("protocols.apply_admission", pid=pid, aid=admission.id)  # noqa: E731
        ai_url, can_order = url_for("ai.ask_admission", aid=admission.id), admission.status == "admitted"
    else:
        protos = match_protocols(visit.diagnosis, "IPD" if visit.admission_id else "OPD")
        apply_url = lambda pid: url_for("protocols.apply_visit", pid=pid, vid=visit.id)  # noqa: E731
        ai_url, can_order = url_for("ai.ask_visit", vid=visit.id), visit.status == "open"
    consult = latest_for(visit=visit, admission=admission)
    return {"protocols": protos, "apply_url": apply_url, "ai_url": ai_url, "ai_ready": ai.ready(), "consult": consult,
            "ai": ai.view_suggestions(consult, patient), "can_order": can_order and g.user.role in ("doctor", "admin")}


def _open(vid):
    v = get_or_404(Visit, vid)
    if v.status != "open":
        flash("This visit is closed.", "error")
        return None
    return v


@bp.route("/visits/<int:vid>/vitals", methods=["POST"])
@roles_required("doctor", "nurse")
def vitals(vid):
    v = _open(vid)
    if v:
        for k in ("temp", "bp", "pulse", "spo2", "weight"):
            setattr(v, k, request.form.get(k, "").strip()[:10])
        audit("vitals", "visit", v.id)
        db.session.commit()
        flash("Vitals saved.", "ok")
    return redirect(url_for("opd.visit", vid=vid))


@bp.route("/visits/<int:vid>/notes", methods=["POST"])
@roles_required("doctor")
def notes(vid):
    v = _open(vid)
    if v:
        f = request.form
        v.complaints, v.diagnosis, v.notes = f.get("complaints", ""), f.get("diagnosis", "")[:255], f.get("notes", "")
        audit("notes", "visit", v.id)
        db.session.commit()
        flash("Notes saved.", "ok")
    return redirect(url_for("opd.visit", vid=vid))


@bp.route("/visits/<int:vid>/lab", methods=["POST"])
@roles_required("doctor")
def order_lab(vid):
    v = _open(vid)
    if v:
        tests = [t for t in (db.session.get(LabTest, i) for i in request.form.getlist("test_id", type=int)) if t and t.active]
        bill = bill_for_visit(v) if tests else None
        for t in tests:
            o = LabOrder(visit_id=v.id, patient_id=v.patient_id, test_id=t.id, ordered_by=g.user.id)
            db.session.add(o)
            db.session.flush()
            charge(bill, "Lab" if t.category != "Radiology" else "Radiology", t.name, 1, t.price, "lab_order", o.id)
        audit("order tests", "visit", v.id, ", ".join(t.code for t in tests))
        db.session.commit()
        flash(f"{len(tests)} test(s) sent and added to the bill." if tests else "Pick at least one test.", "ok" if tests else "error")
    return redirect(url_for("opd.visit", vid=vid))


def allergy_warning(patient, item):
    a = (patient.allergies or "").lower()
    if not a:
        return None
    name = item.generic.lower()
    penicillins = ("amoxicillin", "ampicillin", "penicillin", "cloxacillin", "piperacillin")
    if name in a or any(w in name for w in a.replace(",", " ").split() if len(w) > 3) or ("penicillin" in a and any(x in name for x in penicillins)):
        return f"WARNING: patient has a recorded allergy ({patient.allergies}). Check before giving {item.generic}."
    return None


@bp.route("/visits/<int:vid>/rx", methods=["POST"])
@roles_required("doctor")
def prescribe(vid):
    v = _open(vid)
    if v:
        f = request.form
        item = db.session.get(Item, f.get("item_id", type=int) or 0)
        qty, days = f.get("qty", type=int) or 0, f.get("days", type=int) or 0
        if not item or qty <= 0:
            flash("Choose a medicine and a quantity.", "error")
        else:
            from ..safety import check_medicine
            warnings = check_medicine(v.patient, item)  # before adding, so the new line is not its own duplicate
            db.session.add(Prescription(visit_id=v.id, patient_id=v.patient_id, item_id=item.id, dose=f.get("dose", "")[:40],
                                        frequency=f.get("frequency", "")[:40], days=days, qty=qty))
            audit("prescribe", "visit", v.id, item.code + ("; " + " | ".join(warnings) if warnings else ""))
            db.session.commit()
            flash("Prescription sent to the pharmacy." + (" WARNING: " + " ".join(warnings) if warnings else ""),
                  "error" if warnings else "ok")
    return redirect(url_for("opd.visit", vid=vid))


@bp.route("/visits/<int:vid>/close", methods=["POST"])
@roles_required("doctor")
def close(vid):
    v = _open(vid)
    if not v:
        return redirect(url_for("opd.visit", vid=vid))
    v.status, v.closed_at = "closed", now()
    if v.appointment:
        v.appointment.status = "done"
    audit("close", "visit", v.id)
    db.session.commit()
    flash("Visit closed.", "ok")
    return redirect(url_for("opd.queue"))


@bp.route("/admissions/<int:adm_id>/round", methods=["POST"])
@roles_required("doctor")
def ward_round(adm_id):
    a = get_or_404(Admission, adm_id)
    if a.status != "admitted":
        flash("This patient is no longer admitted.", "error")
        return redirect(url_for("opd.queue"))
    v = Visit(patient_id=a.patient_id, doctor_id=g.user.id, admission_id=a.id, complaints="Ward round")
    db.session.add(v)
    db.session.flush()
    audit("ward round", "admission", a.id)
    db.session.commit()
    return redirect(url_for("opd.visit", vid=v.id))


# --------------------------------------------------------------------------- waiting-room TV (no login, secret link, no names)
def display_key():
    import secrets
    from ..models import Setting
    key = Setting.get("display_key")
    if not key:
        key = secrets.token_urlsafe(16)
        Setting.put("display_key", key)
        db.session.commit()
    return key


def _display_rows():
    from ..models import User
    today = date.today()
    rows = []
    for d in User.query.filter_by(role="doctor", active=True).order_by(User.name).all():
        appts = Appointment.query.filter(Appointment.doctor_id == d.id, Appointment.date == today,
                                         Appointment.status.in_(("checked_in", "in_consult"))).order_by(Appointment.token).all()
        serving = [a.token for a in appts if a.status == "in_consult" and a.token]
        waiting = [a.token for a in appts if a.status == "checked_in" and a.token]
        if serving or waiting:
            rows.append({"doctor": d.name, "dept": d.department.name if d.department else "", "room": d.opd_room or "",
                         "now": serving[-1] if serving else None, "next": waiting[:6], "waiting": len(waiting)})
    return rows


@bp.route("/display/<key>")
def display(key):
    import hmac
    from flask import abort
    from ..models import Setting
    if not hmac.compare_digest(key, Setting.get("display_key") or "-"):
        abort(404)
    return render_template("queue_display.html", key=key, rows=_display_rows(), lang=request.args.get("lang", "en"))


@bp.route("/display/<key>/data")
def display_data(key):
    import hmac
    from flask import abort, jsonify
    from ..models import Setting
    if not hmac.compare_digest(key, Setting.get("display_key") or "-"):
        abort(404)
    return jsonify(rows=_display_rows(), time=datetime.now().strftime("%H:%M"))


# --------------------------------------------------------------------------- doctor templates / favourites
def templates_for(user):
    from ..models import RxTemplate
    return (RxTemplate.query.filter((RxTemplate.owner_id == user.id) | (RxTemplate.shared.is_(True)))
            .order_by(RxTemplate.uses.desc(), RxTemplate.name).all())


@bp.route("/visits/<int:vid>/template/save", methods=["POST"])
@roles_required("doctor")
def template_save(vid):
    import json
    from ..models import RxTemplate
    v = get_or_404(Visit, vid)
    name = request.form.get("name", "").strip()[:120]
    rx = Prescription.query.filter(Prescription.visit_id == v.id, Prescription.status != "cancelled").all()
    tests = sorted({o.test_id for o in LabOrder.query.filter_by(visit_id=v.id)})
    if len(name) < 3:
        flash("Give the template a name, e.g. 'Viral fever - adult'.", "error")
    elif not rx and not tests and not v.diagnosis:
        flash("Write a diagnosis or add medicines / tests first, then save them as a template.", "error")
    elif RxTemplate.query.filter_by(owner_id=g.user.id, name=name).first():
        flash("You already have a template with this name.", "error")
    else:
        t = RxTemplate(name=name, owner_id=g.user.id, shared=request.form.get("shared") == "1", diagnosis=v.diagnosis or "",
                       advice=v.notes or "", tests=json.dumps(tests),
                       medicines=json.dumps([{"item_id": r.item_id, "dose": r.dose, "frequency": r.frequency, "days": r.days, "qty": r.qty}
                                             for r in rx]))
        db.session.add(t)
        audit("save template", "template", None, name)
        db.session.commit()
        flash(f"Template '{name}' saved{' and shared with all doctors' if t.shared else ''}.", "ok")
    return redirect(url_for("opd.visit", vid=vid) + "#rx")


@bp.route("/visits/<int:vid>/template/apply", methods=["POST"])
@roles_required("doctor")
def template_apply(vid):
    import json
    from ..models import RxTemplate
    from ..safety import check_medicine
    v = _open(vid)
    if not v:
        return redirect(url_for("opd.visit", vid=vid))
    t = db.session.get(RxTemplate, request.form.get("template_id", type=int) or 0)
    if not t or not (t.owner_id == g.user.id or t.shared):
        flash("Choose one of your templates.", "error")
        return redirect(url_for("opd.visit", vid=vid))
    if t.diagnosis and not v.diagnosis:
        v.diagnosis = t.diagnosis
    if t.advice and t.advice not in (v.notes or ""):
        v.notes = ((v.notes or "") + "\n" + t.advice).strip()
    warnings, added, skipped = [], 0, []
    have = {r.item_id for r in Prescription.query.filter(Prescription.visit_id == v.id, Prescription.status != "cancelled")}
    for m in json.loads(t.medicines or "[]"):
        item = db.session.get(Item, m.get("item_id") or 0)
        if not item or not item.active:
            skipped.append("a medicine that is no longer stocked")
            continue
        if item.id in have:
            continue
        warnings += check_medicine(v.patient, item)
        db.session.add(Prescription(visit_id=v.id, patient_id=v.patient_id, item_id=item.id, dose=str(m.get("dose", ""))[:40],
                                    frequency=str(m.get("frequency", ""))[:40], days=int(m.get("days") or 0), qty=max(1, int(m.get("qty") or 1))))
        added += 1
    ordered = {o.test_id for o in LabOrder.query.filter_by(visit_id=v.id)}
    tests = [x for x in (db.session.get(LabTest, i) for i in json.loads(t.tests or "[]")) if x and x.active and x.id not in ordered]
    if tests:
        bill = bill_for_visit(v)
        for x in tests:
            o = LabOrder(visit_id=v.id, patient_id=v.patient_id, test_id=x.id, ordered_by=g.user.id)
            db.session.add(o)
            db.session.flush()
            charge(bill, "Lab" if x.category != "Radiology" else "Radiology", x.name, 1, x.price, "lab_order", o.id)
    t.uses = (t.uses or 0) + 1
    audit("apply template", "visit", v.id, t.name + ("; " + " | ".join(warnings) if warnings else ""))
    db.session.commit()
    msg = f"Template '{t.name}': {added} medicine(s) and {len(tests)} test(s) added. Check doses for this patient."
    if skipped:
        msg += " Skipped " + ", ".join(sorted(set(skipped))) + "."
    if warnings:
        msg += " WARNING: " + " ".join(dict.fromkeys(warnings))
    flash(msg, "error" if warnings else "ok")
    return redirect(url_for("opd.visit", vid=vid) + "#rx")


@bp.route("/templates", methods=["GET", "POST"])
@roles_required("doctor")
def templates():
    import json
    from ..models import RxTemplate
    if request.method == "POST":
        t = get_or_404(RxTemplate, request.form.get("template_id", type=int) or 0)
        if t.owner_id != g.user.id and g.user.role != "admin":
            flash("You can only change your own templates.", "error")
        elif request.form.get("action") == "delete":
            audit("delete template", "template", t.id, t.name)
            db.session.delete(t)
            db.session.commit()
            flash("Template deleted.", "ok")
        elif request.form.get("action") == "share":
            t.shared = not t.shared
            audit("share template" if t.shared else "unshare template", "template", t.id, t.name)
            db.session.commit()
        return redirect(url_for("opd.templates"))
    rows = []
    for t in templates_for(g.user):
        meds = [(db.session.get(Item, m.get("item_id") or 0), m) for m in json.loads(t.medicines or "[]")]
        tests = [db.session.get(LabTest, i) for i in json.loads(t.tests or "[]")]
        rows.append((t, meds, [x for x in tests if x]))
    return render_template("rx_templates.html", rows=rows)



def wa_link(phone, text):
    """WhatsApp click-to-chat link (opens WhatsApp on the staff PC / phone with the message ready)."""
    import re
    from urllib.parse import quote
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    return f"https://wa.me/{digits}?text={quote(text)}" if len(digits) >= 11 else ""


@bp.app_template_global()
def video_invite(a):
    from ..models import Setting
    hosp = Setting.get("hospital_name") or "Hospital"
    text = (f"{hosp}: your video consultation with {a.doctor.name} is on {a.date:%d %b %Y} at {a.time}. "
            f"Join from your phone at that time: {a.video_url} (allow camera and microphone). Keep your old reports ready.")
    return wa_link(a.patient.phone, text)
