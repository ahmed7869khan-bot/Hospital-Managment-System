"""Coded diagnoses (ICD-10): search, add / remove on a visit or admission, AI code suggestions, code-list import."""
import json
from datetime import timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import ai, icd
from ..extensions import db
from ..models import AIConsult, Admission, Diagnosis, IcdCode, Visit, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("icd", __name__)


@bp.route("/icd/search")
@roles_required("doctor", "nurse", "billing", "reception")
def search():
    return jsonify([{"id": x.id, "code": x.code, "title": x.title} for x in icd.search(request.args.get("q", ""))])


def _target(kind, ident):
    """(visit, admission, back_url) for a diagnosis list; doctors may change a visit only while it is open."""
    if kind == "visit":
        v = get_or_404(Visit, ident)
        if v.status != "open":
            flash("This visit is closed.", "error")
            return None, None, url_for("opd.visit", vid=v.id)
        return v, None, url_for("opd.visit", vid=v.id)
    a = get_or_404(Admission, ident)
    return None, a, url_for("ipd.summary", aid=a.id)


@bp.route("/<kind>/<int:ident>/dx", methods=["POST"])
@roles_required("doctor")
def add(kind, ident):
    if kind not in ("visit", "admission"):
        abort(404)
    v, a, back = _target(kind, ident)
    if not (v or a):
        return redirect(back)
    code = icd.find(request.form.get("code", "").split(" ")[0])
    if code is None:
        flash("That code is not in the hospital's code list. Search and pick a code from the list.", "error")
        return redirect(back + "#dx")
    d = icd.add_diagnosis((v or a).patient_id, code, visit=v, admission=a, via="ai" if request.form.get("via") == "ai" else "doctor")
    if d is None:
        flash(f"{code.code} is already added.", "error")
    else:
        audit("add diagnosis", kind, ident, code.code)
        db.session.commit()
        flash(f"Added {code.code} {code.title}.", "ok")
    return redirect(back + "#dx")


@bp.route("/dx/<int:did>/<action>", methods=["POST"])
@roles_required("doctor")
def change(did, action):
    d = get_or_404(Diagnosis, did)
    kind, ident = ("visit", d.visit_id) if d.visit_id else ("admission", d.admission_id)
    v, a, back = _target(kind, ident)
    if not (v or a):
        return redirect(back)
    siblings = Diagnosis.query.filter_by(visit_id=d.visit_id) if d.visit_id else Diagnosis.query.filter_by(admission_id=d.admission_id)
    if action == "remove":
        was_primary = d.is_primary
        db.session.delete(d)
        db.session.flush()
        if was_primary:
            nxt = siblings.order_by(Diagnosis.id).first()
            if nxt:
                nxt.is_primary = True
        audit("remove diagnosis", kind, ident, d.code)
    elif action == "primary":
        for x in siblings:
            x.is_primary = x.id == d.id
        audit("primary diagnosis", kind, ident, d.code)
    else:
        abort(404)
    db.session.commit()
    return redirect(back + "#dx")


@bp.route("/<kind>/<int:ident>/dx/ai", methods=["POST"])
@roles_required("doctor")
def suggest(kind, ident):
    from .ai import HOURLY_LIMIT
    if kind not in ("visit", "admission"):
        abort(404)
    v, a, back = _target(kind, ident)
    if not (v or a):
        return redirect(back)
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_icd_case(v, a)
        if not case["diagnosis_text"] and not case["complaints"]:
            flash("Write the diagnosis or complaints first, then ask for codes.", "error")
            return redirect(back + "#dx")
        status, data, request_id, error = ai.suggest_icd(case)
        db.session.add(AIConsult(patient_id=(v or a).patient_id, visit_id=v.id if v else None, admission_id=a.id if a else None,
                                 purpose="icd", requested_by=g.user.id, model=ai.current_model(), request_id=request_id, status=status,
                                 input_json=json.dumps(case, ensure_ascii=False),
                                 output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
        audit("ai icd suggest", kind, ident, status)
        db.session.commit()
        if error:
            flash(error, "error")
    return redirect(back + "#dx")


def panel(visit=None, admission=None):
    """Everything the diagnosis panel needs (coded list + latest AI code suggestions mapped to the code list)."""
    dx = icd.for_visit(visit) if visit else icd.for_admission(admission)
    q = AIConsult.query.filter_by(purpose="icd")
    q = q.filter_by(visit_id=visit.id) if visit else q.filter_by(admission_id=admission.id)
    last = q.order_by(AIConsult.id.desc()).first()
    sugg = []
    if last and last.status == "ok" and last.output_json:
        have = {d.code for d in dx}
        for s in json.loads(last.output_json).get("suggestions", []):
            row = icd.find(s.get("code", ""))
            sugg.append({"code": s.get("code", ""), "title": s.get("title", ""), "reason": s.get("reason", ""),
                         "row": row, "have": bool(row and row.code in have)})
    return {"dx": dx, "dx_ai": sugg, "dx_ai_last": last, "dx_kind": "visit" if visit else "admission",
            "dx_id": visit.id if visit else admission.id, "dx_ready": ai.ready(), "icd_count": IcdCode.query.count()}


@bp.app_context_processor
def icd_helpers():
    return {"dx_panel": panel, "coded_for_visit": icd.for_visit, "coded_for_admission": icd.for_admission}


# --------------------------------------------------------------------------- admin: import the code list
@bp.route("/icd/import", methods=["GET", "POST"])
@roles_required("admin")
def import_codes():
    result = None
    if request.method == "POST":
        if request.form.get("action") == "sample":
            n = icd.load_sample()
            audit("load icd sample", "icd", detail=str(n))
            db.session.commit()
            flash(f"Added {n} sample codes.", "ok")
            return redirect(url_for("icd.import_codes"))
        f = request.files.get("file")
        if not f or not f.filename.lower().endswith((".csv", ".xlsx", ".xlsm")):
            flash("Choose a CSV or Excel (.xlsx) file.", "error")
        else:
            data = f.read(30 * 1024 * 1024 + 1)
            if len(data) > 30 * 1024 * 1024:
                flash("The file is larger than 30 MB.", "error")
            else:
                dry = request.form.get("dry_run") == "1"
                added, updated, errors = icd.import_codes(f.filename, data, dry_run=dry)
                result = {"added": added, "updated": updated, "errors": errors, "dry": dry}
                if not dry:
                    audit("import icd codes", "icd", detail=f"+{added} ~{updated}")
                    db.session.commit()
    return render_template("icd_import.html", result=result, count=IcdCode.query.count(),
                           active=IcdCode.query.filter_by(active=True).count())
