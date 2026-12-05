"""Inpatient care: ward view, inpatient chart, medication orders, dose recording (MAR), vitals, nursing notes, transfers."""
from datetime import datetime, time, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from .. import family
from ..billing import bill_for_admission
from ..extensions import db
from ..ipd_schedule import FREQUENCIES, ROUTES, dose_rows, doses_per_day, shift_now, vital_alerts
from ..models import (Admission, Bed, BedStay, Item, LabOrder, MedAdministration, MedicationOrder, NursingNote,
                      Prescription, VitalSign, Visit, now)
from ..security import audit, roles_required
from . import get_or_404
from .opd import suggestion_context

bp = Blueprint("ward", __name__, url_prefix="/ipd")
IPD_ORDERS = "Inpatient medication orders"  # marker for the visit that carries an admission's pharmacy requests
CLINICAL = ("doctor", "nurse")


def _day_window(day):
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1) - timedelta(seconds=1)


def _refresh_orders(orders, at):
    """Mark finished courses as completed."""
    for o in orders:
        if o.status == "active" and o.end_at and o.end_at < at:
            o.status = "completed"


def _active_admission(aid):
    a = get_or_404(Admission, aid)
    if a.status != "admitted":
        flash("This patient has been discharged. The chart is read-only.", "error")
        return None
    return a


@bp.route("/ward")
@roles_required(*CLINICAL)
def ward():
    t = now()
    s, e = _day_window(t.date())
    rows = []
    for a in Admission.query.filter_by(status="admitted").all():
        orders = MedicationOrder.query.filter_by(admission_id=a.id, status="active").all()
        overdue = due = 0
        for o in orders:
            for _dt, _rec, state in dose_rows(o, s, e, t):
                overdue += state == "overdue"
                due += state == "due"
        last_v = VitalSign.query.filter_by(admission_id=a.id).order_by(VitalSign.taken_at.desc(), VitalSign.id.desc()).first()
        crit = LabOrder.query.join(Visit, Visit.id == LabOrder.visit_id).filter(
            Visit.admission_id == a.id, LabOrder.flag == "Critical").count()
        rows.append({"a": a, "due": due, "overdue": overdue, "last_v": last_v, "critical": crit})
    rows.sort(key=lambda r: (r["a"].bed.ward, r["a"].bed.bed_no))
    if g.user.role == "doctor" and request.args.get("mine", "1") == "1":
        rows = [r for r in rows if r["a"].doctor_id == g.user.id] or rows
    return render_template("ward.html", rows=rows, shift=shift_now(t))


@bp.route("/<int:aid>")
@roles_required(*CLINICAL)
def chart(aid):
    a = get_or_404(Admission, aid)
    t = now()
    try:
        day = datetime.strptime(request.args.get("day", ""), "%Y-%m-%d").date()
    except ValueError:
        day = t.date()
    s, e = _day_window(day)
    orders = MedicationOrder.query.filter_by(admission_id=a.id).order_by(MedicationOrder.id).all()
    _refresh_orders(orders, t)
    mar = [(o, dose_rows(o, s, e, t)) for o in orders if o.status != "stopped" or (o.stopped_at and o.stopped_at >= s)]
    prn = [o for o in orders if o.frequency in ("SOS", "STAT")]
    vitals = VitalSign.query.filter_by(admission_id=a.id).order_by(VitalSign.taken_at.desc(), VitalSign.id.desc()).limit(40).all()
    visits = Visit.query.filter(Visit.admission_id == a.id, Visit.complaints != IPD_ORDERS).order_by(Visit.started_at.desc()).all()
    vids = [v.id for v in Visit.query.filter_by(admission_id=a.id).all()]
    labs = LabOrder.query.filter(LabOrder.visit_id.in_(vids)).order_by(LabOrder.id.desc()).all() if vids else []
    audit("view", "inpatient chart", a.id)
    db.session.commit()
    return render_template(
        "ipd_chart.html", a=a, day=day, prev_day=day - timedelta(days=1), next_day=day + timedelta(days=1), is_today=day == t.date(),
        orders=orders, mar=mar, prn=prn, vitals=vitals, trend=list(reversed(vitals[:20])), visits=visits, labs=labs,
        notes=NursingNote.query.filter_by(admission_id=a.id).order_by(NursingNote.written_at.desc(), NursingNote.id.desc()).limit(30).all(),
        handover=_handover_draft(a), family_on=family.enabled(), family_contacts=family.active_contacts(a.id),
        stays=BedStay.query.filter_by(admission_id=a.id).order_by(BedStay.start_at).all(),
        bill=bill_for_admission(a.patient_id, a.id), items=Item.query.filter_by(active=True).order_by(Item.generic).all(),
        free_beds=Bed.query.filter_by(status="free", active=True).order_by(Bed.ward, Bed.bed_no).all(),
        frequencies=FREQUENCIES, routes=ROUTES, shift=shift_now(t), now=t, **suggestion_context(a.patient, admission=a))


def _orders_visit(a):
    v = Visit.query.filter_by(admission_id=a.id, complaints=IPD_ORDERS).first()
    if v is None:
        v = Visit(patient_id=a.patient_id, doctor_id=a.doctor_id, admission_id=a.id, complaints=IPD_ORDERS)
        db.session.add(v)
        db.session.flush()
    return v


@bp.route("/<int:aid>/orders", methods=["POST"])
@roles_required("doctor")
def new_order(aid):
    a = _active_admission(aid)
    if not a:
        return redirect(url_for("ward.chart", aid=aid))
    f = request.form
    item = db.session.get(Item, f.get("item_id", type=int) or 0)
    freq, route, dose = f.get("frequency", ""), f.get("route", "Oral"), f.get("dose", "").strip()
    days = f.get("days", type=int) or 0
    if not item or freq not in FREQUENCIES or route not in ROUTES or not dose:
        flash("Choose a medicine, dose, route and frequency.", "error")
        return redirect(url_for("ward.chart", aid=aid))
    if freq not in ("STAT", "SOS") and not 1 <= days <= 90:
        flash("Enter the number of days (1-90).", "error")
        return redirect(url_for("ward.chart", aid=aid))
    from ..safety import check_medicine
    warnings = check_medicine(a.patient, item)  # before adding, so the new order is not its own duplicate
    start = now()
    qty = doses_per_day(freq) * days if freq not in ("STAT", "SOS") else max(1, f.get("qty", type=int) or 1)
    rx = Prescription(visit_id=_orders_visit(a).id, patient_id=a.patient_id, item_id=item.id, dose=dose,
                      frequency=FREQUENCIES[freq][0], days=days, qty=qty)
    db.session.add(rx)
    db.session.flush()
    o = MedicationOrder(admission_id=a.id, item_id=item.id, dose=dose, route=route, frequency=freq,
                        instructions=f.get("instructions", "").strip()[:255], start_at=start,
                        end_at=start + timedelta(days=days) if days else None, ordered_by=g.user.id, prescription_id=rx.id)
    db.session.add(o)
    db.session.flush()
    audit("medication order", "admission", a.id, f"{item.code} {dose} {route} {freq} x{days}d" + ("; " + " | ".join(warnings) if warnings else ""))
    db.session.commit()
    flash(f"Order added: {item.label} {dose} {route} {FREQUENCIES[freq][0]}. Sent to pharmacy ({qty})."
          + (" WARNING: " + " ".join(warnings) if warnings else ""), "error" if warnings else "ok")
    return redirect(url_for("ward.chart", aid=aid))


@bp.route("/orders/<int:oid>/stop", methods=["POST"])
@roles_required("doctor")
def stop_order(oid):
    o = get_or_404(MedicationOrder, oid)
    if o.status == "active":
        o.status, o.stopped_at, o.stopped_by = "stopped", now(), g.user.id
        rx = db.session.get(Prescription, o.prescription_id) if o.prescription_id else None
        if rx and rx.status == "pending":
            rx.status = "cancelled"  # pharmacy no longer needs to send it
        audit("stop order", "medication order", o.id)
        db.session.commit()
        flash(f"Stopped {o.item.label}.", "ok")
    return redirect(url_for("ward.chart", aid=o.admission_id))


@bp.route("/orders/<int:oid>/dose", methods=["POST"])
@roles_required(*CLINICAL)
def record_dose(oid):
    o = get_or_404(MedicationOrder, oid)
    f = request.form
    status = f.get("status")
    if o.admission.status != "admitted" or status not in ("given", "held", "refused"):
        abort(400)
    if o.status != "active":
        flash("This order is not active.", "error")
        return redirect(url_for("ward.chart", aid=o.admission_id))
    sched = None
    if f.get("scheduled_at"):
        try:
            sched = datetime.fromisoformat(f["scheduled_at"])
        except ValueError:
            abort(400)
    note = f.get("note", "").strip()[:255]
    if status in ("held", "refused") and not note:
        flash("Write the reason when a dose is held or refused.", "error")
        return redirect(url_for("ward.chart", aid=o.admission_id))
    db.session.add(MedAdministration(order_id=o.id, scheduled_at=sched, status=status, given_by=g.user.id, note=note))
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("This dose was already recorded by someone else.", "error")
        return redirect(url_for("ward.chart", aid=o.admission_id))
    if o.frequency == "STAT" and status == "given":
        o.status = "completed"
    audit(f"dose {status}", "medication order", o.id, sched.isoformat(sep=" ", timespec="minutes") if sched else "as needed")
    db.session.commit()
    flash(f"{o.item.label}: dose marked {status}.", "ok")
    return redirect(url_for("ward.chart", aid=o.admission_id, day=(sched or now()).date().isoformat()))


def _int(v, lo, hi):
    if v in (None, ""):
        return None
    n = int(float(v))
    if not lo <= n <= hi:
        raise ValueError
    return n


@bp.route("/<int:aid>/vitals", methods=["POST"])
@roles_required(*CLINICAL)
def vitals(aid):
    a = _active_admission(aid)
    if not a:
        return redirect(url_for("ward.chart", aid=aid))
    f = request.form
    try:
        temp = f.get("temp", "").strip()
        v = VitalSign(admission_id=a.id, recorded_by=g.user.id, note=f.get("note", "").strip()[:255],
                      temp=round(float(temp), 1) if temp else None, pulse=_int(f.get("pulse"), 20, 250),
                      bp_sys=_int(f.get("bp_sys"), 40, 300), bp_dia=_int(f.get("bp_dia"), 20, 200), rr=_int(f.get("rr"), 4, 80),
                      spo2=_int(f.get("spo2"), 40, 100), pain=_int(f.get("pain"), 0, 10), sugar=_int(f.get("sugar"), 10, 900),
                      intake_ml=_int(f.get("intake_ml"), 0, 20000), output_ml=_int(f.get("output_ml"), 0, 20000))
        if v.temp is not None and not 85 <= v.temp <= 110:
            raise ValueError
    except ValueError:
        flash("A value is out of the possible range. Check the numbers (temperature in °F).", "error")
        return redirect(url_for("ward.chart", aid=aid))
    if all(getattr(v, k) is None for k in ("temp", "pulse", "bp_sys", "rr", "spo2", "pain", "sugar", "intake_ml", "output_ml")):
        flash("Enter at least one reading.", "error")
        return redirect(url_for("ward.chart", aid=aid))
    from ..safety import NEWS2_ACTION, news2
    v.avpu = f.get("avpu", "A") if f.get("avpu", "A") in ("A", "C", "V", "P", "U") else "A"
    v.on_oxygen = f.get("on_oxygen") == "1"
    score, level, _parts = news2(v)
    v.news2 = score
    alerts = [x for x in (vital_alerts(v), f"NEWS2 {score} ({level})" if level in ("low-medium", "medium", "high") else "",
                          "New confusion / reduced consciousness" if v.avpu != "A" else "") if x]
    v.abnormal = ", ".join(alerts)[:255]
    db.session.add(v)
    audit("vitals", "admission", a.id, v.abnormal)
    db.session.commit()
    if v.abnormal:
        action = " " + NEWS2_ACTION[level] if level in ("low-medium", "medium", "high") else ""
        flash("ALERT - inform the doctor: " + v.abnormal + "." + action, "error")
    else:
        flash("Vitals saved." + (f" NEWS2 score {score} (low)." if score is not None else ""), "ok")
    return redirect(url_for("ward.chart", aid=aid))


@bp.route("/<int:aid>/notes", methods=["POST"])
@roles_required(*CLINICAL)
def note(aid):
    a = _active_admission(aid)
    if not a:
        return redirect(url_for("ward.chart", aid=aid))
    text, shift = request.form.get("note", "").strip(), request.form.get("shift", "")
    if not text or shift not in ("Morning", "Evening", "Night"):
        flash("Write the note and choose the shift.", "error")
    else:
        db.session.add(NursingNote(admission_id=a.id, shift=shift, note=text, written_by=g.user.id, ai=request.form.get("from_ai") == "1"))
        audit("nursing note", "admission", a.id)
        db.session.commit()
        flash("Note saved.", "ok")
    return redirect(url_for("ward.chart", aid=aid))


@bp.route("/<int:aid>/handover/ai", methods=["POST"])
@roles_required(*CLINICAL)
def handover_ai(aid):
    import json
    from .. import ai
    from ..models import AIConsult
    from .ai import HOURLY_LIMIT
    a = _active_admission(aid)
    if not a:
        return redirect(url_for("ward.chart", aid=aid))
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    hours = request.form.get("hours", type=int) or 12
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_handover_case(a, hours=max(4, min(hours, 24)))
        status, data, request_id, error = ai.draft_handover(case)
        db.session.add(AIConsult(patient_id=a.patient_id, admission_id=a.id, purpose="handover", requested_by=g.user.id, model=ai.current_model(),
                                 request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False, default=str),
                                 output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
        audit("ai handover draft", "admission", a.id, status)
        db.session.commit()
        if error:
            flash(error, "error")
        else:
            flash("SBAR handover drafted below. Check it against the chart, correct it, then save it as the shift note.", "ok")
            return redirect(url_for("ward.chart", aid=aid, handover=1) + "#notes")
    return redirect(url_for("ward.chart", aid=aid) + "#notes")


@bp.route("/<int:aid>/transfer", methods=["POST"])
@roles_required("doctor", "nurse", "reception")
def transfer(aid):
    a = _active_admission(aid)
    if not a:
        return redirect(url_for("ward.chart", aid=aid))
    new_id = request.form.get("bed_id", type=int)
    taken = Bed.query.filter_by(id=new_id, status="free", active=True).update({Bed.status: "occupied"}, synchronize_session=False)
    if not taken:
        db.session.rollback()
        flash("That bed is no longer free. Choose another.", "error")
        return redirect(url_for("ward.chart", aid=aid))
    t = now()
    old_bed = a.bed
    stay = BedStay.query.filter_by(admission_id=a.id, end_at=None).first()
    if stay:
        stay.end_at = t
    new_bed = db.session.get(Bed, new_id)
    new_stay = BedStay(admission_id=a.id, bed_id=new_bed.id, start_at=t, rate=new_bed.daily_rate or 0)
    db.session.add(new_stay)
    db.session.flush()
    family.record(a, "transfer", f"{new_bed.ward}, bed {new_bed.bed_no}", ref=str(new_stay.id))
    old_bed.status = "cleaning"
    a.bed_id = new_bed.id
    audit("transfer", "admission", a.id, f"{old_bed.bed_no} -> {new_bed.bed_no}")
    db.session.commit()
    flash(f"Moved from {old_bed.bed_no} to {new_bed.bed_no}. Bed charges follow each bed's own rate.", "ok")
    return redirect(url_for("ward.chart", aid=aid))


def _latest_vitals(aid):
    return VitalSign.query.filter_by(admission_id=aid).order_by(VitalSign.taken_at.desc(), VitalSign.id.desc()).first()


def _critical_unacknowledged():
    since = now() - timedelta(days=14)
    return LabOrder.query.filter(LabOrder.flag == "Critical", LabOrder.acknowledged_at.is_(None),
                                 LabOrder.status.in_(("resulted", "reported")),
                                 db.func.coalesce(LabOrder.result_at, LabOrder.reported_at) >= since).order_by(LabOrder.id.desc()).all()


def _handover_draft(a):
    """The latest AI handover draft by this user in the last hour, shown when ?handover=1."""
    import json
    from ..models import AIConsult
    if request.args.get("handover") != "1":
        return ""
    c = (AIConsult.query.filter(AIConsult.admission_id == a.id, AIConsult.purpose == "handover", AIConsult.requested_by == g.user.id,
                                AIConsult.status == "ok", AIConsult.requested_at >= now() - timedelta(hours=1))
         .order_by(AIConsult.id.desc()).first())
    from .. import ai
    return ai.handover_text(json.loads(c.output_json)) if c and c.output_json else ""


def alert_count():
    """Number shown next to 'Alerts' in the menu: critical results not yet seen + inpatients with NEWS2 >= 5."""
    n = len(_critical_unacknowledged())
    for a in Admission.query.filter_by(status="admitted").all():
        v = _latest_vitals(a.id)
        if v and v.news2 is not None and v.news2 >= 5:
            n += 1
    return n


@bp.route("/alerts")
@roles_required(*CLINICAL)
def alerts():
    from ..safety import NEWS2_ACTION
    t = now()
    s, e = _day_window(t.date())
    patients = []
    for a in Admission.query.filter_by(status="admitted").all():
        v = _latest_vitals(a.id)
        overdue = sum(1 for o in MedicationOrder.query.filter_by(admission_id=a.id, status="active").all()
                      for _dt, _r, state in dose_rows(o, s, e, t) if state == "overdue")
        news = v.news2 if v else None
        level = None if news is None else ("high" if news >= 7 else "medium" if news >= 5 else None)
        stale = v is None or (t - v.taken_at) > timedelta(hours=12)
        if level or (v and v.abnormal) or overdue or stale:
            patients.append({"a": a, "v": v, "news": news, "level": level, "overdue": overdue, "stale": stale,
                             "action": NEWS2_ACTION.get(level, "")})
    patients.sort(key=lambda r: (-(r["news"] or 0), -r["overdue"]))
    return render_template("alerts.html", patients=patients, critical=_critical_unacknowledged())


@bp.route("/lab/<int:oid>/acknowledge", methods=["POST"])
@roles_required("doctor")
def acknowledge(oid):
    o = get_or_404(LabOrder, oid)
    if o.flag == "Critical" and o.acknowledged_at is None:
        o.acknowledged_by, o.acknowledged_at = g.user.id, now()
        audit("acknowledge critical", "lab_order", o.id)
        db.session.commit()
        flash(f"Critical {o.test.name} for {o.patient.name} acknowledged.", "ok")
    return redirect(request.referrer or url_for("ward.alerts"))
