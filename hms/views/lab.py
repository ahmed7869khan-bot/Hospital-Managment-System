"""Lab and radiology worklist.

Workflow: ordered -> collected (sample number) -> resulted (entered by the technician; preliminary)
-> reported (signed off by a pathologist / radiologist marked as 'lab signatory'). Only signed-off reports print.
After sign-off a result can only be changed by a signatory, with a reason; the old value is kept (amend_log).
Critical values alert the doctors as soon as they are entered, before sign-off.
"""
import json
import re
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import ai
from ..extensions import db
from ..models import AIConsult, LabOrder, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("lab", __name__, url_prefix="/lab")
FLAGS = ("", "High", "Low", "Critical")
REJECT_REASONS = ("Haemolysed", "Clotted", "Insufficient sample", "Wrong tube / container", "Unlabelled or mislabelled", "Other")


def is_signatory(user):
    return bool(user and (user.role == "admin" or user.lab_signatory))


def auto_flag(result, normal_range):
    """High / Low from a numeric result and a 'low - high' normal range. Returns None when it cannot tell."""
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)\s*", normal_range or "")
    r = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*", (result or "").replace(",", ""))
    if not m or not r:
        return None
    low, high, val = float(m.group(1)), float(m.group(2)), float(r.group(1))
    return "Low" if val < low else "High" if val > high else ""


def _report_message(o):
    """'Your report is ready' once every test of an OPD visit is signed off (inpatients get results on the ward)."""
    from ..messaging import report_ready
    db.session.flush()
    v = o.visit
    if v and not v.admission_id and not LabOrder.query.filter(LabOrder.visit_id == v.id, LabOrder.status != "reported").count():
        report_ready(v)


@bp.route("/")
@roles_required("lab", "doctor")
def worklist():
    base = LabOrder.query
    return render_template("lab.html", signatory=is_signatory(g.user), reasons=REJECT_REASONS,
                           to_collect=base.filter_by(status="ordered").order_by(LabOrder.id).all(),
                           to_enter=base.filter_by(status="collected").order_by(LabOrder.collected_at).all(),
                           to_sign=base.filter_by(status="resulted").order_by(LabOrder.result_at).all(),
                           done=base.filter_by(status="reported").order_by(LabOrder.reported_at.desc()).limit(20).all())


@bp.route("/<int:oid>/collect", methods=["POST"])
@roles_required("lab")
def collect(oid):
    o = get_or_404(LabOrder, oid)
    if o.status == "ordered":
        t = now()
        o.status, o.collected_at, o.collected_by = "collected", t, g.user.id
        o.sample_no = f"S{t:%y%m%d}-{o.id:05d}"
        audit("collect sample", "lab_order", o.id, o.sample_no)
        db.session.commit()
        flash(f"Sample number {o.sample_no} - write it on the tube / request form.", "ok")
    return redirect(url_for("lab.worklist"))


@bp.route("/<int:oid>/reject", methods=["POST"])
@roles_required("lab")
def reject(oid):
    o = get_or_404(LabOrder, oid)
    reason = request.form.get("reason", "")
    if o.status != "collected":
        flash("Only a collected sample can be rejected.", "error")
    elif reason not in REJECT_REASONS:
        flash("Choose why the sample is rejected.", "error")
    else:
        o.status, o.rejected_reason, o.collected_at, o.sample_no = "ordered", reason, None, ""
        audit("reject sample", "lab_order", o.id, reason)
        db.session.commit()
        flash(f"Sample rejected ({reason}). The order is back in 'To collect' - collect a new sample.", "ok")
    return redirect(url_for("lab.worklist"))


@bp.route("/<int:oid>/report", methods=["POST"])
@roles_required("lab")
def report(oid):
    """Enter (or correct, before sign-off) the result. A signatory can sign off in the same step."""
    o = get_or_404(LabOrder, oid)
    result, flag = request.form.get("result", "").strip(), request.form.get("flag", "auto")
    if flag == "auto":
        flag = auto_flag(result, o.test.normal_range) or ""
    if o.status not in ("collected", "resulted"):
        flash("Mark the sample collected before entering the report.", "error")
        return redirect(url_for("lab.worklist"))
    if not result or flag not in FLAGS:
        flash("Enter a result first.", "error")
        return redirect(url_for("lab.worklist"))
    o.result, o.flag, o.result_at, o.result_by = result[:4000], flag, now(), g.user.id
    o.status = "resulted"
    audit("enter result", "lab_order", o.id, flag)
    msg = "Result saved. It waits for sign-off by the pathologist / radiologist before it can be printed."
    if request.form.get("sign") == "1" and is_signatory(g.user):
        o.status, o.reported_at, o.reported_by = "reported", now(), g.user.id
        audit("sign off report", "lab_order", o.id, flag)
        _report_message(o)
        msg = "Report signed off. It is final and can be printed."
    db.session.commit()
    if flag == "Critical":
        msg += " CRITICAL value: inform the doctor by phone now."
    flash(msg, "error" if flag == "Critical" else "ok")
    return redirect(url_for("lab.worklist"))


@bp.route("/<int:oid>/sign", methods=["POST"])
@roles_required("lab", "doctor")
def sign(oid):
    o = get_or_404(LabOrder, oid)
    if not is_signatory(g.user):
        abort(403)
    if o.status != "resulted":
        flash("Only an entered result can be signed off.", "error")
        return redirect(url_for("lab.worklist"))
    if request.form.get("action") == "back":
        note = request.form.get("note", "").strip()
        if not note:
            flash("Write why the result goes back (e.g. repeat the test).", "error")
            return redirect(url_for("lab.worklist"))
        o.status, o.verify_note = "collected", note[:255]
        audit("send back result", "lab_order", o.id, note[:100])
        flash("Sent back to the technician.", "ok")
    else:
        o.status, o.reported_at, o.reported_by, o.verify_note = "reported", now(), g.user.id, request.form.get("note", "").strip()[:255]
        audit("sign off report", "lab_order", o.id, o.flag)
        _report_message(o)
        flash(f"{o.test.name} for {o.patient.name} signed off.", "ok")
    db.session.commit()
    return redirect(url_for("lab.worklist"))


@bp.route("/<int:oid>/amend", methods=["POST"])
@roles_required("lab", "doctor")
def amend(oid):
    o = get_or_404(LabOrder, oid)
    if not is_signatory(g.user):
        abort(403)
    result, flag, reason = request.form.get("result", "").strip(), request.form.get("flag", ""), request.form.get("reason", "").strip()
    if o.status != "reported":
        flash("Only a signed-off report is amended. Before sign-off just correct the result.", "error")
    elif not result or flag not in FLAGS or len(reason) < 5:
        flash("Enter the corrected result and the reason for the change.", "error")
    elif result == o.result and flag == o.flag:
        flash("Nothing changed.", "error")
    else:
        t = now()
        entry = f"{t:%d-%m-%Y %H:%M} by {g.user.name}: '{o.result}' {o.flag or 'Normal'} -> '{result}' {flag or 'Normal'}. Reason: {reason[:200]}"
        o.amend_log = ((o.amend_log or "") + "\n" + entry).strip()
        o.result, o.flag, o.amended_at, o.reported_at, o.reported_by = result[:4000], flag, t, t, g.user.id
        if flag == "Critical":
            o.acknowledged_at = o.acknowledged_by = None  # a new critical value must be acknowledged again
        audit("amend report", "lab_order", o.id, reason[:100])
        db.session.commit()
        flash("Report amended. The printed report shows that it was amended. Tell the doctor about the change.", "ok")
    return redirect(request.referrer or url_for("lab.worklist"))


# --------------------------------------------------------------------------- AI explains an abnormal result (doctor only)
@bp.route("/<int:oid>/explain", methods=["GET", "POST"])
@roles_required("doctor")
def explain(oid):
    from .ai import HOURLY_LIMIT
    o = get_or_404(LabOrder, oid)
    if o.status not in ("resulted", "reported") or not o.result:
        abort(404)
    if request.method == "POST":
        recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
        if not ai.ready():
            flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
        elif recent >= HOURLY_LIMIT:
            flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached. Try again later.", "error")
        else:
            case = ai.build_lab_case(o)
            status, text, request_id, error = ai.explain_lab(case)
            db.session.add(AIConsult(patient_id=o.patient_id, lab_order_id=o.id, requested_by=g.user.id, model=ai.current_model(),
                                     request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False),
                                     output_json=json.dumps({"explanation": text}, ensure_ascii=False) if text else "", error=error[:255]))
            audit("ai explain lab", "lab_order", o.id, status)
            db.session.commit()
            if error:
                flash(error, "error")
        return redirect(url_for("lab.explain", oid=o.id))
    last = AIConsult.query.filter_by(lab_order_id=o.id).order_by(AIConsult.id.desc()).first()
    explanation = json.loads(last.output_json).get("explanation", "") if last and last.status == "ok" and last.output_json else ""
    return render_template("lab_explain.html", o=o, last=last, explanation=explanation, ready=ai.ready())
