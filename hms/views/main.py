"""Home redirect and the management dashboard."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from flask import Blueprint, g, redirect, render_template, url_for
from sqlalchemy import func

from ..extensions import db
from ..models import Appointment, Bed, Bill, BillItem, Department, Item, LabOrder, Payment, Prescription, User, Visit
from ..security import roles_required

bp = Blueprint("main", __name__)


def day_range(d):
    start = datetime.combine(d, time.min)
    return start, start + timedelta(days=1)


@bp.route("/staff")
def home():
    from .. import HOME
    return redirect(url_for(HOME[g.user.role]))


@bp.route("/help")
def help():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return render_template("help.html", role=g.user.role)


@bp.route("/dashboard")
@roles_required("management")
def dashboard():
    t = date.today()
    s, e = day_range(t)
    count = lambda q: q.scalar() or 0  # noqa: E731
    k = {
        "appts": count(db.session.query(func.count(Appointment.id)).filter(Appointment.date == t, Appointment.status != "cancelled")),
        "waiting": count(db.session.query(func.count(Appointment.id)).filter(Appointment.date == t, Appointment.status == "checked_in")),
        "seen": count(db.session.query(func.count(Appointment.id)).filter(Appointment.date == t, Appointment.status == "done")),
        "beds_total": count(db.session.query(func.count(Bed.id)).filter(Bed.active.is_(True))),
        "beds_occ": count(db.session.query(func.count(Bed.id)).filter(Bed.status == "occupied")),
        "billed": db.session.query(func.coalesce(func.sum(BillItem.amount), 0)).filter(BillItem.created_at >= s, BillItem.created_at < e).scalar(),
        "collected": db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(Payment.paid_at >= s, Payment.paid_at < e).scalar(),
        "lab_pending": count(db.session.query(func.count(LabOrder.id)).filter(LabOrder.status != "reported")),
        "rx_pending": count(db.session.query(func.count(Prescription.id)).filter(Prescription.status == "pending")),
        "low_stock": count(db.session.query(func.count(Item.id)).filter(Item.active.is_(True), Item.stock <= Item.reorder_level)),
        "claims": count(db.session.query(func.count(Bill.id)).filter(Bill.claim_status.in_(["Prepared", "Submitted"]))),
    }
    k["outstanding"] = sum((b.balance for b in Bill.query.filter_by(status="open").all()), Decimal("0"))
    k["occ_pct"] = round(100 * k["beds_occ"] / k["beds_total"]) if k["beds_total"] else 0
    days = []
    for i in range(13, -1, -1):
        d = t - timedelta(days=i)
        ds, de = day_range(d)
        billed = db.session.query(func.coalesce(func.sum(BillItem.amount), 0)).filter(BillItem.created_at >= ds, BillItem.created_at < de).scalar()
        visits = db.session.query(func.count(Visit.id)).filter(Visit.started_at >= ds, Visit.started_at < de, Visit.admission_id.is_(None)).scalar()
        days.append({"label": d.strftime("%d %b"), "billed": Decimal(str(billed or 0)), "visits": visits or 0})
    maxb = max([x["billed"] for x in days] + [Decimal(1)])
    maxv = max([x["visits"] for x in days] + [1])
    since = datetime.combine(t - timedelta(days=13), time.min)
    depts = (db.session.query(Department.name, func.count(Visit.id)).join(User, User.department_id == Department.id)
             .join(Visit, Visit.doctor_id == User.id).filter(Visit.started_at >= since)
             .group_by(Department.name).order_by(func.count(Visit.id).desc()).all())
    sources = (db.session.query(BillItem.source, func.sum(BillItem.amount)).filter(BillItem.created_at >= since)
               .group_by(BillItem.source).order_by(func.sum(BillItem.amount).desc()).all())
    return render_template("dashboard.html", k=k, days=days, maxb=maxb, maxv=maxv, depts=depts, sources=sources)
