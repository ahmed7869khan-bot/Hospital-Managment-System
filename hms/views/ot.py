"""Operation theatre: booking, schedule board, WHO surgical safety checklist, operation note (AI draft), charges.

Rules: only admitted patients (day-care = short admission); no theatre or surgeon double-booking (an emergency may
override with a reason); surgery cannot start until Sign in and Time out are complete, and cannot be completed until
Sign out is complete; the operation note can be written during or after; charges go to the admission bill once.
"""
import json
from datetime import date, datetime, time, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import ai, family
from ..billing import bill_for_admission, charge
from ..extensions import db
from ..models import AIConsult, Admission, Service, Surgery, Theatre, User, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("ot", __name__, url_prefix="/ot")
PRIORITIES = ("Elective", "Urgent", "Emergency")
ANAESTHESIA = ("General", "Spinal", "Epidural", "Regional block", "Local", "Sedation")
SIDES = ("Not applicable", "Left", "Right", "Bilateral")
# WHO Surgical Safety Checklist (2009), adapted. Every item must be ticked to complete a step.
CHECKLIST = {
    "sign_in": ("Sign in - before induction of anaesthesia", [
        "Patient has confirmed identity, site, procedure and consent",
        "Site marked (or not applicable)",
        "Anaesthesia machine and medication check complete",
        "Pulse oximeter on the patient and working",
        "Known allergy checked",
        "Difficult airway / aspiration risk assessed; equipment and help available if needed",
        "Risk of more than 500 ml blood loss (7 ml/kg in children) assessed; IV access and fluids planned"]),
    "time_out": ("Time out - before skin incision", [
        "All team members have introduced themselves by name and role",
        "Surgeon, anaesthetist and nurse confirm patient, site and procedure",
        "Antibiotic prophylaxis given within the last 60 minutes (or not applicable)",
        "Surgeon has reviewed critical or non-routine steps, duration and expected blood loss",
        "Anaesthesia team has reviewed patient-specific concerns",
        "Nursing team has confirmed sterility and equipment issues",
        "Essential imaging displayed (or not applicable)"]),
    "sign_out": ("Sign out - before the patient leaves the theatre", [
        "Name of the procedure recorded",
        "Instrument, sponge and needle counts are correct",
        "Specimen labelled, including patient name (or no specimen)",
        "Any equipment problems recorded",
        "Surgeon, anaesthetist and nurse reviewed key concerns for recovery"]),
}
STEPS = list(CHECKLIST)


def checklist(s):
    try:
        return json.loads(s.checklist or "{}")
    except ValueError:
        return {}


def step_done(s, step):
    return bool(checklist(s).get(step, {}).get("at"))


def clashes(theatre_id, surgeon_id, start, minutes, exclude_id=None):
    end = start + timedelta(minutes=minutes)
    q = Surgery.query.filter(Surgery.status.in_(("scheduled", "in_progress")), Surgery.scheduled_at < end,
                             Surgery.scheduled_at > start - timedelta(hours=24))
    if exclude_id:
        q = q.filter(Surgery.id != exclude_id)
    out = []
    for x in q.all():
        if x.ends_at > start and (x.theatre_id == theatre_id or x.surgeon_id == surgeon_id):
            who = "theatre" if x.theatre_id == theatre_id else "surgeon"
            out.append(f"{x.scheduled_at:%H:%M}-{x.ends_at:%H:%M} {x.procedure} ({who} busy)")
    return out


@bp.route("/")
@roles_required("doctor", "nurse", "management")
def board():
    try:
        day = date.fromisoformat(request.args.get("day", ""))
    except ValueError:
        day = date.today()
    start = datetime.combine(day, time.min)
    rows = Surgery.query.filter(Surgery.scheduled_at >= start, Surgery.scheduled_at < start + timedelta(days=1)).order_by(Surgery.scheduled_at).all()
    theatres = Theatre.query.filter_by(active=True).order_by(Theatre.code).all()
    by_theatre = {t.id: [s for s in rows if s.theatre_id == t.id] for t in theatres}
    return render_template("ot_board.html", day=day, theatres=theatres, by_theatre=by_theatre, rows=rows,
                           prev_day=day - timedelta(days=1), next_day=day + timedelta(days=1), step_done=step_done, steps=STEPS)


@bp.route("/book", methods=["GET", "POST"])
@roles_required("doctor")
def book():
    f = request.form
    doctors = User.query.filter_by(role="doctor", active=True).order_by(User.name).all()
    services = Service.query.filter_by(active=True).order_by(Service.name).all()
    admitted = Admission.query.filter_by(status="admitted").order_by(Admission.admitted_at.desc()).all()
    theatres = Theatre.query.filter_by(active=True).order_by(Theatre.code).all()
    if request.method == "POST":
        a = db.session.get(Admission, f.get("admission_id", type=int) or 0)
        th = db.session.get(Theatre, f.get("theatre_id", type=int) or 0)
        surgeon = User.query.filter_by(id=f.get("surgeon_id", type=int), role="doctor", active=True).first()
        anaes = User.query.filter_by(id=f.get("anaesthetist_id", type=int), role="doctor", active=True).first() if f.get("anaesthetist_id") else None
        try:
            when = datetime.fromisoformat(f.get("scheduled_at", ""))
        except ValueError:
            when = None
        minutes = f.get("minutes", type=int) or 60
        priority = f.get("priority") if f.get("priority") in PRIORITIES else "Elective"
        error = ""
        if not a or a.status != "admitted":
            error = "Choose an admitted patient (for day-care surgery, admit the patient first)."
        elif not th or not th.active:
            error = "Choose the theatre."
        elif not surgeon:
            error = "Choose the surgeon."
        elif len(f.get("procedure", "").strip()) < 3:
            error = "Write the planned procedure."
        elif not when or not 10 <= minutes <= 1440:
            error = "Enter the date, time and expected duration (10 minutes to 24 hours)."
        elif when < now() - timedelta(minutes=30) and priority != "Emergency":
            error = "The time is in the past."
        if not error:
            busy = clashes(th.id, surgeon.id, when, minutes)
            if busy and not (priority == "Emergency" and len(f.get("override_reason", "").strip()) >= 5):
                error = "Clash: " + "; ".join(busy) + (". For an emergency, write the reason to override." if priority == "Emergency" else ".")
        if error:
            flash(error, "error")
        else:
            svc = db.session.get(Service, f.get("service_id", type=int) or 0)
            asvc = db.session.get(Service, f.get("anaesthesia_service_id", type=int) or 0)
            s = Surgery(patient_id=a.patient_id, admission_id=a.id, theatre_id=th.id, procedure=f["procedure"].strip()[:200],
                        side=f.get("side") if f.get("side") in SIDES else "", service_id=svc.id if svc else None,
                        anaesthesia_service_id=asvc.id if asvc else None, surgeon_id=surgeon.id, assistant=f.get("assistant", "")[:120],
                        anaesthetist_id=anaes.id if anaes else None,
                        anaesthesia=f.get("anaesthesia") if f.get("anaesthesia") in ANAESTHESIA else "General", priority=priority,
                        scheduled_at=when, minutes=minutes, consent=f.get("consent") == "1",
                        pre_op_diagnosis=f.get("pre_op_diagnosis", "").strip()[:255], created_by=g.user.id)
            db.session.add(s)
            db.session.flush()
            detail = f"{s.procedure} {when:%d-%m %H:%M}" + (f" OVERRIDE: {f.get('override_reason', '')[:80]}" if f.get("override_reason") else "")
            audit("book surgery", "surgery", s.id, detail)
            db.session.commit()
            flash("Surgery booked.", "ok")
            return redirect(url_for("ot.case", sid=s.id))
    return render_template("ot_book.html", f=f, doctors=doctors, services=services, admitted=admitted, theatres=theatres,
                           priorities=PRIORITIES, anaesthesia=ANAESTHESIA, sides=SIDES,
                           sel_adm=request.args.get("admission", type=int) or f.get("admission_id", type=int))


@bp.route("/<int:sid>")
@roles_required("doctor", "nurse", "management")
def case(sid):
    s = get_or_404(Surgery, sid)
    last = AIConsult.query.filter_by(admission_id=s.admission_id, purpose=f"opnote:{s.id}").order_by(AIConsult.id.desc()).first()
    draft = json.loads(last.output_json) if last and last.status == "ok" and last.output_json else None
    return render_template("ot_case.html", s=s, cl=checklist(s), CHECKLIST=CHECKLIST, steps=STEPS, step_done=step_done,
                           draft=draft, last=last, ai_ready=ai.ready(), family_on=family.enabled(),
                           family_count=len(family.active_contacts(s.admission_id)))


@bp.route("/<int:sid>/check/<step>", methods=["POST"])
@roles_required("doctor", "nurse")
def check(sid, step):
    s = get_or_404(Surgery, sid)
    if step not in CHECKLIST:
        abort(404)
    if s.status in ("completed", "cancelled"):
        flash("This surgery is closed.", "error")
        return redirect(url_for("ot.case", sid=sid))
    i = STEPS.index(step)
    if i and not step_done(s, STEPS[i - 1]):
        flash(f"Complete '{CHECKLIST[STEPS[i - 1]][0]}' first.", "error")
        return redirect(url_for("ot.case", sid=sid))
    if step_done(s, step):
        flash("This step is already signed.", "error")
        return redirect(url_for("ot.case", sid=sid))
    items = CHECKLIST[step][1]
    ticked = [n for n in range(len(items)) if request.form.get(f"i{n}") == "1"]
    if len(ticked) != len(items):
        flash("Every item must be checked and ticked. If something is not right, stop and fix it before going on.", "error")
        return redirect(url_for("ot.case", sid=sid))
    if step == "sign_in" and not s.consent:
        if request.form.get("consent") != "1":
            flash("Written informed consent is not recorded. Confirm consent is on file first.", "error")
            return redirect(url_for("ot.case", sid=sid))
        s.consent = True
    cl = checklist(s)
    cl[step] = {"by": g.user.id, "by_name": g.user.name, "at": now().isoformat(timespec="minutes"),
                "note": request.form.get("note", "").strip()[:255]}
    s.checklist = json.dumps(cl)
    audit(f"checklist {step}", "surgery", s.id)
    if step == "sign_in":  # 'shifted to OT' = Sign in complete
        family.record_surgery(s, "ot_in")
    db.session.commit()
    flash(f"{CHECKLIST[step][0].split(' - ')[0]} complete.", "ok")
    return redirect(url_for("ot.case", sid=sid))


@bp.route("/<int:sid>/status", methods=["POST"])
@roles_required("doctor", "nurse")
def status(sid):
    s = get_or_404(Surgery, sid)
    action = request.form.get("action")
    if action == "start":
        if s.status != "scheduled":
            flash("Only a scheduled surgery can start.", "error")
        elif not (step_done(s, "sign_in") and step_done(s, "time_out")):
            flash("Complete Sign in and Time out before the incision.", "error")
        else:
            s.status, s.started_at = "in_progress", now()
            audit("start surgery", "surgery", s.id)
            family.record_surgery(s, "ot_start")
    elif action == "complete":
        if s.status != "in_progress":
            flash("Only a surgery in progress can be completed.", "error")
        elif not step_done(s, "sign_out"):
            flash("Complete Sign out before the patient leaves the theatre.", "error")
        else:
            s.status, s.ended_at = "completed", now()
            if not s.charged:
                bill = bill_for_admission(s.patient_id, s.admission_id)
                for svc, label in ((s.service, "Surgery"), (s.anaesthesia_service, "Anaesthesia")):
                    if svc:
                        charge(bill, "OT", f"{label}: {svc.name} ({s.procedure})"[:255], 1, svc.price, "surgery", s.id)
                s.charged = True
            audit("complete surgery", "surgery", s.id)
            family.record_surgery(s, "ot_done")
            if not s.note_at:
                flash("Surgery completed. Write the operation note now.", "error")
    elif action == "cancel":
        reason = request.form.get("reason", "").strip()
        if s.status != "scheduled":
            flash("Only a scheduled surgery can be cancelled.", "error")
        elif len(reason) < 5:
            flash("Write why the surgery is cancelled.", "error")
        else:
            s.status, s.cancel_reason = "cancelled", reason[:255]
            audit("cancel surgery", "surgery", s.id, reason[:80])
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for("ot.case", sid=sid))


@bp.route("/<int:sid>/back", methods=["POST"])
@roles_required("doctor", "nurse")
def back_to_ward(sid):
    """Family update only: the patient is back in the ward. The surgery status does not change."""
    s = get_or_404(Surgery, sid)
    if s.status != "completed":
        flash("Only a completed surgery can record Back to ward.", "error")
    elif not family.enabled():
        flash("Family updates are switched off, so nothing was sent.", "error")
    elif s.admission is None or s.admission.status != "admitted":
        flash("The patient has been discharged, so no Back to ward update was sent.", "error")
    elif family.record_surgery(s, "back_ward") is None:
        flash("Back to ward is already recorded for this surgery.", "error")
    else:
        audit("back to ward", "surgery", s.id)
        db.session.commit()
        flash("Back to ward recorded. Families were updated.", "ok")
    return redirect(url_for("ot.case", sid=sid))


NOTE_FIELDS = ("pre_op_diagnosis", "post_op_diagnosis", "findings", "procedure_details", "implants", "complications", "specimen", "post_op_orders")


@bp.route("/<int:sid>/note", methods=["POST"])
@roles_required("doctor")
def note(sid):
    s = get_or_404(Surgery, sid)
    f = request.form
    if s.status not in ("in_progress", "completed"):
        flash("The operation note is written once the surgery has started.", "error")
        return redirect(url_for("ot.case", sid=sid))
    if len(f.get("procedure_details", "").strip()) < 10:
        flash("Describe the procedure (steps done).", "error")
        return redirect(url_for("ot.case", sid=sid) + "#note")
    for k in NOTE_FIELDS:
        v = f.get(k, "").strip()
        setattr(s, k, v[:255] if k in ("pre_op_diagnosis", "post_op_diagnosis", "implants", "complications", "specimen") else v)
    s.blood_loss_ml = f.get("blood_loss_ml", type=int)
    s.note_by, s.note_at = g.user.id, now()
    s.note_ai = s.note_ai or f.get("from_ai") == "1"
    audit("operation note", "surgery", s.id)
    db.session.commit()
    flash("Operation note saved.", "ok")
    return redirect(url_for("ot.case", sid=sid) + "#note")


@bp.route("/<int:sid>/note/ai", methods=["POST"])
@roles_required("doctor")
def draft(sid):
    from .ai import HOURLY_LIMIT
    s = get_or_404(Surgery, sid)
    points = request.form.get("points", "").strip()
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif len(points) < 10:
        flash("Write the main points of the operation first (what was found and done).", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_opnote_case(s, points)
        status_, data, request_id, error = ai.draft_opnote(case)
        db.session.add(AIConsult(patient_id=s.patient_id, admission_id=s.admission_id, purpose=f"opnote:{s.id}", requested_by=g.user.id,
                                 model=ai.current_model(), request_id=request_id, status=status_, input_json=json.dumps(case, ensure_ascii=False),
                                 output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
        audit("ai op note draft", "surgery", s.id, status_)
        db.session.commit()
        flash(error or "Draft ready below. Read and correct it, then save - nothing is saved until you do.", "error" if error else "ok")
    return redirect(url_for("ot.case", sid=sid) + "#note")
