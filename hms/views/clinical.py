"""Clinical lead desk: everything that needs the clinical lead's (medical director's) review in one place.

* The admin names the clinical lead (an active doctor) - the HMS never assumes who it is.
* Lists without their own approval step (drug interactions, vaccination schedule, shared prescription templates,
  the AI answer log) are SIGNED OFF here by the clinical lead only. Each sign-off stores a fingerprint of the list;
  any later change shows "changed since review" until it is signed again.
* Disease protocols keep their own draft -> approved step (Disease protocols page); this page shows what is waiting.
"""
import hashlib
import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..extensions import db
from ..models import AIConsult, DrugInteraction, Protocol, RxTemplate, Setting, User, Vaccine, now
from ..security import audit, roles_required

bp = Blueprint("clinical", __name__, url_prefix="/clinical-lead")


def lead():
    uid = Setting.get("clinical_lead_id")
    u = db.session.get(User, int(uid)) if uid and uid.isdigit() else None
    return u if u and u.active and u.role == "doctor" else None


def _fp(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:16]


def lists():
    """key -> (title, what to check, count, fingerprint, edit link, rows to show)"""
    inter = [[x.generic_a, x.generic_b, x.severity, x.note] for x in DrugInteraction.query.filter_by(active=True).order_by(DrugInteraction.id)]
    vacc = [[x.code, x.name, x.due_days, x.window_days, x.stage] for x in Vaccine.query.filter_by(active=True).order_by(Vaccine.id)]
    tmpl = [[x.id, x.name, x.diagnosis, x.advice, x.medicines, x.tests] for x in RxTemplate.query.filter_by(shared=True).order_by(RxTemplate.id)]
    ai_last = db.session.query(db.func.max(AIConsult.id)).scalar() or 0
    return {
        "interactions": ("Drug interaction list", "Pairs, severity and advice are correct and complete enough; add the ones your doctors see.",
                         len(inter), _fp(inter), url_for("admin.master_list", key="interactions"),
                         [f"{a} + {b} - {sev}: {n}" for a, b, sev, n in inter]),
        "vaccines": ("Vaccination schedule", "Matches the schedule the hospital follows (India UIP starter list) - add / remove vaccines.",
                     len(vacc), _fp(vacc), url_for("admin.master_list", key="vaccines"),
                     [f"{st or ''} - {n} ({c}), due at {d} days" for c, n, d, w, st in vacc]),
        "templates": ("Shared prescription templates", "Medicines, doses and advice in templates every doctor can use.",
                      len(tmpl), _fp(tmpl), url_for("opd.templates"),
                      [f"{n} - {dx or 'no diagnosis'}" for _i, n, dx, *_r in tmpl]),
        "ai_log": ("AI assistant answers (sample review)", "Read a sample of recent AI suggestions and how doctors used them.",
                   AIConsult.query.count(), str(ai_last), url_for("ai.index"), []),
    }


def reviews():
    out = {}
    for key in ("interactions", "vaccines", "templates", "ai_log"):
        try:
            out[key] = json.loads(Setting.get(f"review_{key}") or "null")
        except ValueError:
            out[key] = None
    return out


@bp.route("/", methods=["GET", "POST"])
@roles_required("doctor", "management")
def desk():
    the_lead = lead()
    if request.method == "POST":
        if request.form.get("action") == "set_lead":
            if g.user.role != "admin":
                abort(403)
            uid = request.form.get("lead_id", type=int)
            u = db.session.get(User, uid) if uid else None
            if uid and not (u and u.active and u.role == "doctor"):
                flash("Choose an active doctor.", "error")
                return redirect(url_for("clinical.desk"))
            Setting.put("clinical_lead_id", str(u.id) if u else "")
            audit("clinical lead set", "settings", detail=u.name if u else "none")
            db.session.commit()
            flash(f"Clinical lead: {u.name}." if u else "Clinical lead removed.", "ok")
            return redirect(url_for("clinical.desk"))
        key = request.form.get("sign")
        cur = lists()
        if key not in cur:
            abort(400)
        if not the_lead or g.user.id != the_lead.id:
            abort(403)  # only the named clinical lead signs off (not the admin, not other doctors)
        note = request.form.get("note", "").strip()[:255]
        Setting.put(f"review_{key}", json.dumps({"by": g.user.name, "user_id": g.user.id, "at": now().isoformat(timespec="minutes"),
                                                 "fp": cur[key][3], "count": cur[key][2], "note": note}))
        audit("clinical review", "settings", detail=f"{key} ({cur[key][2]} items) {note}"[:255])
        db.session.commit()
        flash(f"{cur[key][0]}: review recorded.", "ok")
        return redirect(url_for("clinical.desk"))
    cur, rev = lists(), reviews()
    rows = []
    for key, (title, what, count, fp, link, items) in cur.items():
        r = rev.get(key)
        if not r:
            state = "never"
        elif r.get("fp") == fp:
            state = "ok"
        else:
            state = "changed"
        if key == "ai_log" and r:
            new = AIConsult.query.filter(AIConsult.id > int(r.get("fp") or 0)).count()
            state, what = ("ok", what) if new == 0 else ("changed", what + f" {new} new since the last review.")
        rows.append({"key": key, "title": title, "what": what, "count": count, "link": link, "review": r, "state": state, "items": items})
    drafts = Protocol.query.filter_by(status="draft").order_by(Protocol.id).all()
    doctors = User.query.filter(User.role == "doctor", User.active.is_(True)).order_by(User.name).all()
    approvals = [("AI assistant", Setting.get("ai_enabled") == "1", Setting.get("ai_approved_by")),
                 ("Voice dictation", Setting.get("voice_enabled") == "1", Setting.get("voice_approved_by")),
                 ("ABDM privacy notice", Setting.get("abdm_privacy_ok") == "1", Setting.get("abdm_privacy_by"))]
    return render_template("clinical_lead.html", lead=the_lead, rows=rows, drafts=drafts, doctors=doctors, approvals=approvals,
                           no_reg=[d for d in doctors if not d.registration_no],
                           signatories=User.query.filter(User.active.is_(True), User.lab_signatory.is_(True)).count(),
                           can_sign=bool(the_lead and g.user.id == the_lead.id))
