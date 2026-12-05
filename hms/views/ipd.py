"""Bed board, admission and discharge."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from .. import family
from ..billing import bill_for_admission, charge
from ..extensions import db
from ..models import Admission, Bed, BedStay, MedicationOrder, Patient, User, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("ipd", __name__)


@bp.route("/beds")
@roles_required("reception", "doctor", "nurse", "management")
def beds():
    all_beds = Bed.query.filter_by(active=True).order_by(Bed.ward, Bed.bed_no).all()
    current = {a.bed_id: a for a in Admission.query.filter_by(status="admitted").all()}
    wards = {}
    for b in all_beds:
        wards.setdefault(b.ward, []).append(b)
    admitted_ids = {a.patient_id for a in current.values()}
    q = request.args.get("q", "").strip()
    pats = []
    if q:
        pats = [p for p in Patient.query.filter((Patient.name.ilike(f"%{q}%")) | (Patient.uhid.ilike(f"%{q}%"))).limit(20) if p.id not in admitted_ids]
    return render_template("beds.html", wards=wards, current=current, pats=pats, q=q,
                           free=[b for b in all_beds if b.status == "free"],
                           doctors=User.query.filter_by(role="doctor", active=True).order_by(User.name).all())


@bp.route("/admit", methods=["POST"])
@roles_required("reception", "doctor")
def admit():
    f = request.form
    p = db.session.get(Patient, f.get("patient_id", type=int) or 0)
    doc = User.query.filter_by(id=f.get("doctor_id", type=int), role="doctor", active=True).first()
    bed_id = f.get("bed_id", type=int)
    if not p or not doc or not bed_id:
        flash("Choose a patient, a free bed and a doctor.", "error")
        return redirect(url_for("ipd.beds"))
    if Admission.query.filter_by(patient_id=p.id, status="admitted").first():
        flash("This patient is already admitted.", "error")
        return redirect(url_for("ipd.beds"))
    taken = Bed.query.filter_by(id=bed_id, status="free").update({Bed.status: "occupied"}, synchronize_session=False)
    if not taken:
        db.session.rollback()
        flash("That bed was just taken. Choose another.", "error")
        return redirect(url_for("ipd.beds"))
    a = Admission(patient_id=p.id, bed_id=bed_id, doctor_id=doc.id, reason=f.get("reason", "").strip()[:255])
    db.session.add(a)
    db.session.flush()
    db.session.add(BedStay(admission_id=a.id, bed_id=bed_id, start_at=a.admitted_at, rate=db.session.get(Bed, bed_id).daily_rate or 0))
    bill_for_admission(p.id, a.id)
    family.record(a, "admitted")
    audit("admit", "admission", a.id)
    db.session.commit()
    bed = db.session.get(Bed, bed_id)
    if not bed.daily_rate:
        flash(f"{p.name} admitted to bed {bed.bed_no}. WARNING: this bed has no daily rate, so bed days will bill Rs 0. "
              "Ask the admin to set it under Master data > Beds.", "error")
    else:
        flash(f"{p.name} admitted to bed {bed.bed_no}.", "ok")
    return redirect(url_for("ipd.beds"))


@bp.route("/admissions/<int:aid>/discharge", methods=["POST"])
@roles_required("doctor", "reception")
def discharge(aid):
    a = get_or_404(Admission, aid)
    if a.status != "admitted":
        flash("Already discharged.", "error")
        return redirect(url_for("ipd.beds"))
    t = now()
    bill = bill_for_admission(a.patient_id, a.id)
    days = bill_bed_days(a, bill, t)
    stopped = MedicationOrder.query.filter_by(admission_id=a.id, status="active").update(
        {MedicationOrder.status: "stopped", MedicationOrder.stopped_at: t}, synchronize_session=False)
    a.status, a.discharged_at = "discharged", t
    a.bed.status = "cleaning"
    audit("discharge", "admission", a.id, f"{days} bed days, {stopped} orders stopped")
    db.session.commit()
    flash(f"Discharged. {days} bed day(s) added to the final bill. Bed {a.bed.bed_no} marked for cleaning."
          + (f" {stopped} active medicine order(s) stopped." if stopped else ""), "ok")
    return redirect(url_for("billing.bill", bid=bill.id))


def bill_bed_days(a, bill, at):
    """Bill each bed the patient used at that bed's rate. Days are counted by midnights; a stay
    shorter than a day still bills one day (on the last bed)."""
    stays = BedStay.query.filter_by(admission_id=a.id).order_by(BedStay.start_at).all()
    if not stays:  # admissions created before bed stays existed
        stays = [BedStay(admission_id=a.id, bed_id=a.bed_id, start_at=a.admitted_at, rate=a.bed.daily_rate or 0)]
        db.session.add(stays[0])
        db.session.flush()
    stays[-1].end_at = stays[-1].end_at or at
    counted = [(s, (s.end_at.date() - s.start_at.date()).days) for s in stays]
    if sum(d for _s, d in counted) == 0:
        counted[-1] = (stays[-1], 1)
    total = 0
    for s, d in counted:
        if d > 0:
            charge(bill, "Bed", f"Bed {s.bed.bed_no} ({s.bed.bed_class}) x {d} day(s)", d, s.rate, "bed_stay", s.id)
            total += d
    return total


SUMMARY_FIELDS = ("final_diagnosis", "hospital_course", "discharge_condition", "discharge_meds", "discharge_advice", "follow_up")


@bp.route("/admissions/<int:aid>/summary", methods=["GET", "POST"])
@roles_required("doctor", "nurse", "reception", "billing")
def summary(aid):
    """Doctors write the discharge summary; others can open it to print."""
    from flask import g
    from ..models import LabOrder, Prescription, Visit
    a = get_or_404(Admission, aid)
    if request.method == "POST":
        if g.user.role not in ("doctor", "admin"):
            from flask import abort
            abort(403)
        first_save = a.summary_at is None
        for field in SUMMARY_FIELDS:
            value = request.form.get(field, "").strip()
            setattr(a, field, value[:255] if field in ("discharge_condition", "follow_up") else value)
        a.summary_by, a.summary_at = g.user.id, now()
        if first_save:  # 'discharge started' is the first save of the summary
            family.record(a, "discharge_start")
        a.summary_ai = a.summary_ai or request.form.get("from_ai") == "1"
        audit("discharge summary", "admission", a.id)
        db.session.commit()
        flash("Discharge summary saved.", "ok")
        return redirect(url_for("ipd.summary", aid=a.id))
    vids = [v.id for v in Visit.query.filter_by(admission_id=a.id).all()]
    rx = Prescription.query.filter(Prescription.visit_id.in_(vids), Prescription.status != "cancelled").all() if vids else []
    labs = LabOrder.query.filter(LabOrder.visit_id.in_(vids), LabOrder.status == "reported").all() if vids else []
    from .ward import IPD_ORDERS
    notes = Visit.query.filter(Visit.admission_id == a.id, Visit.complaints != IPD_ORDERS).order_by(Visit.started_at).all()
    import json
    from .. import ai
    from ..models import AIConsult
    last = AIConsult.query.filter_by(admission_id=a.id, purpose="discharge").order_by(AIConsult.id.desc()).first()
    draft = json.loads(last.output_json) if last and last.status == "ok" and last.output_json else None
    use = draft if draft and request.args.get("use") == "ai" else None
    return render_template("discharge_summary.html", a=a, rx=rx, labs=labs, notes=notes, draft=draft, use=use, last=last,
                           ai_ready=ai.ready())


@bp.route("/admissions/<int:aid>/summary/ai", methods=["POST"])
@roles_required("doctor")
def summary_ai(aid):
    import json
    from datetime import timedelta
    from flask import g
    from .. import ai
    from ..models import AIConsult
    from .ai import HOURLY_LIMIT
    a = get_or_404(Admission, aid)
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_discharge_case(a)
        status, data, request_id, error = ai.draft_discharge(case)
        db.session.add(AIConsult(patient_id=a.patient_id, admission_id=a.id, purpose="discharge", requested_by=g.user.id, model=ai.current_model(),
                                 request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False, default=str),
                                 output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
        audit("ai discharge draft", "admission", a.id, status)
        db.session.commit()
        if error:
            flash(error, "error")
        else:
            flash("Draft ready and filled in below. Check every line, correct it, then save - nothing is saved until you do.", "ok")
            return redirect(url_for("ipd.summary", aid=a.id, use="ai"))
    return redirect(url_for("ipd.summary", aid=a.id))


@bp.route("/beds/<int:bid>/ready", methods=["POST"])
@roles_required("nurse", "reception")
def bed_ready(bid):
    b = get_or_404(Bed, bid)
    if b.status == "cleaning":
        b.status = "free"
        audit("bed ready", "bed", b.id)
        db.session.commit()
    return redirect(url_for("ipd.beds"))
