"""AI clinical assistant screens: ask, then let the doctor order the suggestions they tick."""
import json
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .. import ai
from ..extensions import db
from ..models import AIConsult, Admission, Item, LabTest, Visit, now
from ..orders import order_ipd_medicine, order_tests, orders_visit_for, prescribe_opd
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("ai", __name__, url_prefix="/ai")
HOURLY_LIMIT = 20  # per doctor, to keep cost under control


def _run(patient, visit=None, admission=None):
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
        return None
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached. Try again later.", "error")
        return None
    case = ai.build_case(patient, visit=visit, admission=admission)
    status, data, request_id, error = ai.ask(case)
    c = AIConsult(patient_id=patient.id, visit_id=visit.id if visit else None, admission_id=admission.id if admission else None,
                  requested_by=g.user.id, model=ai.current_model(), request_id=request_id, status=status,
                  input_json=json.dumps(case, ensure_ascii=False), output_json=json.dumps(data, ensure_ascii=False) if data else "",
                  error=error[:255])
    db.session.add(c)
    db.session.flush()
    audit("ai consult", "admission" if admission else "visit", (admission or visit).id, status)
    db.session.commit()
    if status == "ok":
        flash("AI suggestions are ready below. Review them before ordering anything.", "ok")
    else:
        flash(error, "error")
    return c


@bp.route("/visit/<int:vid>", methods=["POST"])
@roles_required("doctor")
def ask_visit(vid):
    v = get_or_404(Visit, vid)
    if v.status != "open":
        flash("This visit is closed.", "error")
    else:
        _run(v.patient, visit=v)
    return redirect(url_for("opd.visit", vid=vid) + "#suggest")


@bp.route("/admission/<int:aid>", methods=["POST"])
@roles_required("doctor")
def ask_admission(aid):
    a = get_or_404(Admission, aid)
    if a.status != "admitted":
        flash("This patient is not admitted.", "error")
    else:
        _run(a.patient, admission=a)
    return redirect(url_for("ward.chart", aid=aid) + "#suggest")


@bp.route("/<int:cid>/order", methods=["POST"])
@roles_required("doctor")
def order(cid):
    c = get_or_404(AIConsult, cid)
    if c.status != "ok":
        abort(400)
    view = ai.view_suggestions(c, _patient(c))
    tests = []
    for tid in set(request.form.getlist("test", type=int)):
        t = db.session.get(LabTest, tid)
        if t and t.active and any(x["test"].id == t.id for x in view["tests"]):  # only what the AI actually suggested
            tests.append(t)
    meds = []
    for idx in set(request.form.getlist("med", type=int)):
        if 0 <= idx < len(view["medicines"]) and view["medicines"][idx]["item"]:
            meds.append(view["medicines"][idx])
    warnings = []
    if c.admission_id:
        a = db.session.get(Admission, c.admission_id)
        if a.status != "admitted":
            flash("This patient is no longer admitted.", "error")
            return redirect(url_for("ward.chart", aid=a.id))
        ov = orders_visit_for(a)
        order_tests(ov, tests)
        for m in meds:
            warnings += order_ipd_medicine(a, ov, m["item"], m["dose"], m["route"] or "Oral", m["frequency"], int(m["days"] or 0), 0,
                                           ("AI suggestion: " + m["reason"])[:255])
        back = url_for("ward.chart", aid=a.id)
    else:
        v = db.session.get(Visit, c.visit_id)
        if v.status != "open":
            flash("This visit is closed.", "error")
            return redirect(url_for("opd.visit", vid=v.id))
        order_tests(v, tests)
        for m in meds:
            warnings += prescribe_opd(v, m["item"], m["dose"], m["frequency"], int(m["days"] or 0), 0)
        back = url_for("opd.visit", vid=v.id)
    c.accepted = json.dumps({"tests": [t.code for t in tests], "medicines": [m["item"].code for m in meds], "by": g.user.id,
                             "at": now().isoformat(timespec="minutes")})
    audit("order from ai", "ai consult", c.id, f"{len(tests)} tests, {len(meds)} medicines")
    db.session.commit()
    if not tests and not meds:
        flash("Nothing was ticked, so nothing was ordered.", "error")
    else:
        flash(f"Ordered {len(tests)} test(s) and {len(meds)} medicine(s) chosen by you from the AI suggestions."
              + (" WARNING: " + " ".join(warnings) if warnings else ""), "error" if warnings else "ok")
    return redirect(back)


@bp.route("/", methods=["GET", "POST"])
@roles_required("doctor", "management")
def index():
    """AI Assistant home: setup checklist, general clinical questions, recent AI suggestions."""
    import os
    from flask import current_app, render_template
    from ..models import Setting, User
    answer = error = question = ""
    if request.method == "POST":
        if g.user.role not in ("doctor", "admin"):
            abort(403)
        question = request.form.get("question", "").strip()
        recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
        if not ai.ready():
            error = "The AI assistant is not switched on yet. See the checklist on this page."
        elif len(question) < 5:
            error = "Type your question."
        elif recent >= HOURLY_LIMIT:
            error = f"Limit of {HOURLY_LIMIT} AI questions per hour reached."
        else:
            status, answer, _rid, error = ai.ask_general(question)
            audit("ai question", "general", detail=status)
            db.session.commit()
    checks = {"key": bool(os.environ.get("ANTHROPIC_API_KEY") or current_app.config.get("AI_CLIENT_FACTORY")),
              "on": Setting.get("ai_enabled") == "1", "approved": Setting.get("ai_approved_by"),
              "doctors": User.query.filter_by(role="doctor", active=True).count(), "model": ai.MODELS.get(ai.current_model(), "")}
    consults = AIConsult.query.order_by(AIConsult.id.desc()).limit(20).all()
    return render_template("ai_home.html", checks=checks, ready=ai.ready(), consults=consults, answer=answer, error=error,
                           question=question)


def _patient(c):
    from ..models import Patient
    return db.session.get(Patient, c.patient_id)


def latest_for(visit=None, admission=None):
    q = AIConsult.query.filter(db.or_(AIConsult.purpose == "", AIConsult.purpose.is_(None)))
    q = q.filter_by(admission_id=admission.id) if admission else q.filter_by(visit_id=visit.id)
    return q.order_by(AIConsult.id.desc()).first()


def _limit_ok():
    if not ai.ready():
        return "The AI assistant is switched off. The admin can enable it in Settings."
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    return f"Limit of {HOURLY_LIMIT} AI questions per hour reached. Try again later." if recent >= HOURLY_LIMIT else None


# --------------------------------------------------------------------------- explain the visit to the patient
@bp.route("/explain/visit/<int:vid>", methods=["POST"])
@roles_required("doctor")
def explain_visit(vid):
    v = get_or_404(Visit, vid)
    lang = request.form.get("lang") if request.form.get("lang") in ai.LANG_NAMES else "en"
    err = _limit_ok()
    if err:
        flash(err, "error")
        return redirect(url_for("opd.visit", vid=vid))
    case = ai.build_explain_case(v)
    status, data, request_id, error = ai.explain_for_patient(case, lang)
    c = AIConsult(patient_id=v.patient_id, visit_id=v.id, purpose=f"explain:{lang}", requested_by=g.user.id, model=ai.current_model(),
                  request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False, default=str),
                  output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255])
    db.session.add(c)
    db.session.flush()
    audit("ai patient explanation", "visit", v.id, f"{lang} {status}")
    db.session.commit()
    if error:
        flash(error, "error")
        return redirect(url_for("opd.visit", vid=vid))
    return redirect(url_for("ai.explain_edit", cid=c.id))


def _explain_consult(cid):
    c = get_or_404(AIConsult, cid)
    if not (c.purpose or "").startswith("explain:") or c.status != "ok" or not c.visit_id:
        abort(404)
    return c, db.session.get(Visit, c.visit_id)


@bp.route("/explain/<int:cid>")
@roles_required("doctor")
def explain_edit(cid):
    from flask import render_template
    c, v = _explain_consult(cid)
    lang = c.purpose.split(":", 1)[1]
    return render_template("ai_explain.html", c=c, v=v, p=v.patient, lang=lang,
                           text=ai.explain_text(json.loads(c.output_json)))


@bp.route("/explain/<int:cid>/print", methods=["POST"])
@roles_required("doctor")
def explain_print(cid):
    from .printing import render_doc
    c, v = _explain_consult(cid)
    if request.form.get("checked") != "1":
        flash("Read and correct the text, then tick 'I have checked this' before printing.", "error")
        return redirect(url_for("ai.explain_edit", cid=cid))
    text = request.form.get("text", "").strip()[:6000]
    lang = c.purpose.split(":", 1)[1]
    audit("ai patient explanation printed", "visit", v.id, f"{lang}, checked by {g.user.name}")
    return render_doc("print/explanation.html", "For the patient", v=v, p=v.patient, text=text, lang=lang, checked_by=g.user.name)


# --------------------------------------------------------------------------- tidy a rough / dictated note
@bp.route("/tidy", methods=["POST"])
@roles_required("doctor", "nurse")
def tidy():
    from flask import jsonify
    from ..models import Admission as Adm
    text = request.form.get("text", "").strip()
    target = request.form.get("target", "")
    kind, _, ident = target.partition(":")
    obj = None
    if kind == "visit" and ident.isdigit():
        obj = db.session.get(Visit, int(ident))
    elif kind == "admission" and ident.isdigit():
        obj = db.session.get(Adm, int(ident))
    if obj is None:
        return jsonify(error="Open the patient's visit or chart first."), 400
    if len(text) < 10:
        return jsonify(error="Write or dictate the note first."), 400
    err = _limit_ok()
    if err:
        return jsonify(error=err), 400
    status, data, request_id, error = ai.tidy_note(text[:4000], obj.patient)
    db.session.add(AIConsult(patient_id=obj.patient_id, visit_id=obj.id if kind == "visit" else None,
                             admission_id=obj.id if kind == "admission" else None, purpose="tidy", requested_by=g.user.id,
                             model=ai.current_model(), request_id=request_id, status=status,
                             input_json=json.dumps({"length": len(text)}), output_json=json.dumps(data, ensure_ascii=False) if data else "",
                             error=error[:255]))
    audit("ai tidy note", kind, obj.id, status)
    db.session.commit()
    if error:
        return jsonify(error=error), 400
    return jsonify(note=data.get("note", ""), unclear=data.get("unclear", []))


# --------------------------------------------------------------------------- website message themes (management)
@bp.route("/feedback", methods=["GET", "POST"])
@roles_required("management")
def feedback():
    from flask import render_template
    from ..models import Setting
    days = request.form.get("days", type=int) or 30
    if request.method == "POST":
        if not ai.ready():
            flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
        else:
            case = ai.build_feedback_case(max(7, min(days, 365)))
            if not case["messages"]:
                flash(f"No website messages in the last {days} days.", "error")
            else:
                status, data, _rid, error = ai.summarise_feedback(case)
                audit("ai feedback summary", "enquiries", detail=f"{case['message_count']} messages, {status}")
                if data:
                    Setting.put("ai_feedback_last", json.dumps({"at": now().isoformat(timespec="minutes"), "days": days,
                                                                "count": case["message_count"], "by": g.user.name, "data": data},
                                                               ensure_ascii=False))
                db.session.commit()
                if error:
                    flash(error, "error")
                return redirect(url_for("ai.feedback"))
    try:
        last = json.loads(Setting.get("ai_feedback_last") or "null")
    except ValueError:
        last = None
    return render_template("ai_feedback.html", last=last, ready=ai.ready())
