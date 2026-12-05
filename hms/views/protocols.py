"""Disease protocols: standard plans per disease, written by the hospital's doctors and approved by the admin.
When a doctor's diagnosis matches an approved protocol, its tests and medicines are offered pre-ticked;
the doctor unticks what does not fit and orders the rest."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..extensions import db
from ..ipd_schedule import FREQUENCIES, ROUTES
from ..models import Admission, Item, LabTest, Protocol, ProtocolItem, Visit, now
from ..orders import order_ipd_medicine, order_tests, orders_visit_for, prescribe_opd
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("protocols", __name__, url_prefix="/protocols")
EDITORS = ("doctor",)  # doctors and the admin write protocols; only the admin approves


def match_protocols(diagnosis, setting):
    """Approved protocols whose keywords appear in the diagnosis text."""
    text = (diagnosis or "").lower()
    if not text.strip():
        return []
    found = []
    for p in Protocol.query.filter_by(status="approved").order_by(Protocol.name).all():
        if p.setting not in ("Both", setting):
            continue
        if any(k in text for k in p.keyword_list):
            found.append(p)
    return found


@bp.route("/")
@roles_required("doctor", "nurse")
def index():
    return render_template("protocols.html", protocols=Protocol.query.order_by(Protocol.status, Protocol.name).all())


@bp.route("/new", methods=["POST"])
@roles_required(*EDITORS)
def create():
    f = request.form
    code, name = f.get("code", "").strip().upper(), f.get("name", "").strip()
    if not code or not name:
        flash("Code and disease name are required.", "error")
    elif Protocol.query.filter_by(code=code).first():
        flash("That code already exists.", "error")
    else:
        p = Protocol(code=code, name=name, keywords=f.get("keywords", "").strip(), setting=f.get("setting", "Both"),
                     updated_by=g.user.id)
        db.session.add(p)
        db.session.flush()
        audit("create", "protocol", p.id, code)
        db.session.commit()
        return redirect(url_for("protocols.edit", pid=p.id))
    return redirect(url_for("protocols.index"))


def _back_to_draft(p):
    if p.status == "approved":
        p.status, p.approved_by, p.approved_at = "draft", None, None
        flash("Protocol changed, so it is back to DRAFT. The admin must approve it again before doctors can use it.", "error")
    p.updated_by, p.updated_at = g.user.id, now()


@bp.route("/<int:pid>", methods=["GET", "POST"])
@roles_required(*EDITORS, "nurse")
def edit(pid):
    p = get_or_404(Protocol, pid)
    if request.method == "POST":
        if g.user.role not in ("doctor", "admin"):
            abort(403)
        f = request.form
        setting = f.get("setting", "Both")
        if setting not in ("OPD", "IPD", "Both") or not f.get("name", "").strip():
            flash("Name and setting are required.", "error")
        else:
            p.name, p.keywords, p.setting, p.guidance = f["name"].strip(), f.get("keywords", "").strip(), setting, f.get("guidance", "")
            _back_to_draft(p)
            audit("edit", "protocol", p.id)
            db.session.commit()
            flash("Saved.", "ok")
        return redirect(url_for("protocols.edit", pid=p.id))
    return render_template("protocol_edit.html", p=p, tests=LabTest.query.filter_by(active=True).order_by(LabTest.name).all(),
                           items=Item.query.filter_by(active=True).order_by(Item.generic).all(), frequencies=FREQUENCIES, routes=ROUTES)


@bp.route("/<int:pid>/items", methods=["POST"])
@roles_required(*EDITORS)
def add_item(pid):
    p = get_or_404(Protocol, pid)
    f = request.form
    kind = f.get("kind")
    if kind == "test":
        t = db.session.get(LabTest, f.get("test_id", type=int) or 0)
        if not t:
            flash("Choose a test.", "error")
            return redirect(url_for("protocols.edit", pid=pid))
        line = ProtocolItem(protocol_id=p.id, kind="test", test_id=t.id, instructions=f.get("instructions", "")[:255],
                            preselect=f.get("preselect") == "1")
    elif kind == "medicine":
        it = db.session.get(Item, f.get("item_id", type=int) or 0)
        freq, route, dose = f.get("frequency", ""), f.get("route", "Oral"), f.get("dose", "").strip()
        days = f.get("days", type=int) or 0
        if not it or freq not in FREQUENCIES or route not in ROUTES or not dose:
            flash("Choose the medicine, dose, route and frequency.", "error")
            return redirect(url_for("protocols.edit", pid=pid))
        if freq not in ("STAT", "SOS") and not 1 <= days <= 90:
            flash("Enter the number of days (1-90).", "error")
            return redirect(url_for("protocols.edit", pid=pid))
        line = ProtocolItem(protocol_id=p.id, kind="medicine", item_id=it.id, dose=dose[:40], route=route, frequency=freq,
                            days=days, qty=f.get("qty", type=int) or 0, instructions=f.get("instructions", "")[:255],
                            preselect=f.get("preselect") == "1")
    else:
        abort(400)
    db.session.add(line)
    _back_to_draft(p)
    audit("add line", "protocol", p.id, kind)
    db.session.commit()
    return redirect(url_for("protocols.edit", pid=pid))


@bp.route("/<int:pid>/items/<int:iid>/delete", methods=["POST"])
@roles_required(*EDITORS)
def delete_item(pid, iid):
    p = get_or_404(Protocol, pid)
    line = get_or_404(ProtocolItem, iid)
    if line.protocol_id != p.id:
        abort(404)
    db.session.delete(line)
    _back_to_draft(p)
    audit("remove line", "protocol", p.id)
    db.session.commit()
    return redirect(url_for("protocols.edit", pid=pid))


@bp.route("/<int:pid>/status", methods=["POST"])
@roles_required("admin")
def set_status(pid):
    p = get_or_404(Protocol, pid)
    status = request.form.get("status")
    if status not in ("approved", "retired", "draft"):
        abort(400)
    if status == "approved" and not p.items:
        flash("Add at least one test or medicine before approving.", "error")
        return redirect(url_for("protocols.edit", pid=pid))
    p.status = status
    p.approved_by, p.approved_at = (g.user.id, now()) if status == "approved" else (None, None)
    audit(status, "protocol", p.id)
    db.session.commit()
    flash(f"Protocol {status}.", "ok")
    return redirect(url_for("protocols.edit", pid=pid))


def _selected_lines(p):
    ids = set(request.form.getlist("line", type=int))
    return [line for line in p.items if line.id in ids]


@bp.route("/<int:pid>/apply/visit/<int:vid>", methods=["POST"])
@roles_required("doctor")
def apply_visit(pid, vid):
    p, v = get_or_404(Protocol, pid), get_or_404(Visit, vid)
    if p.status != "approved" or v.status != "open":
        flash("The protocol is not approved, or the visit is closed.", "error")
        return redirect(url_for("opd.visit", vid=vid))
    lines = _selected_lines(p)
    if v.admission_id:  # a ward-round visit: medicines become inpatient orders
        return _apply_ipd(p, db.session.get(Admission, v.admission_id), lines, back=url_for("opd.visit", vid=vid))
    tests = [line.test for line in lines if line.kind == "test" and line.test.active]
    order_tests(v, tests)
    warnings = []
    for line in lines:
        if line.kind == "medicine" and line.item.active:
            warnings += prescribe_opd(v, line.item, line.dose, line.frequency, line.days, line.qty)
    audit("apply protocol", "visit", v.id, f"{p.code}: {len(lines)} lines")
    db.session.commit()
    flash(f"{p.name}: ordered {len(tests)} test(s) and {sum(1 for x in lines if x.kind == 'medicine')} medicine(s)."
          + (" WARNING: " + " ".join(warnings) if warnings else ""), "error" if warnings else "ok")
    return redirect(url_for("opd.visit", vid=vid))


@bp.route("/<int:pid>/apply/admission/<int:aid>", methods=["POST"])
@roles_required("doctor")
def apply_admission(pid, aid):
    p, a = get_or_404(Protocol, pid), get_or_404(Admission, aid)
    if p.status != "approved" or a.status != "admitted":
        flash("The protocol is not approved, or the patient is not admitted.", "error")
        return redirect(url_for("ward.chart", aid=aid))
    return _apply_ipd(p, a, _selected_lines(p), back=url_for("ward.chart", aid=aid))


def _apply_ipd(p, a, lines, back):
    ov = orders_visit_for(a)
    tests = [line.test for line in lines if line.kind == "test" and line.test.active]
    order_tests(ov, tests)
    warnings = []
    for line in lines:
        if line.kind == "medicine" and line.item.active:
            warnings += order_ipd_medicine(a, ov, line.item, line.dose, line.route, line.frequency, line.days, line.qty, line.instructions)
    audit("apply protocol", "admission", a.id, f"{p.code}: {len(lines)} lines")
    db.session.commit()
    flash(f"{p.name}: ordered {len(tests)} test(s) and {sum(1 for x in lines if x.kind == 'medicine')} medicine order(s)."
          + (" WARNING: " + " ".join(warnings) if warnings else ""), "error" if warnings else "ok")
    return redirect(back)
