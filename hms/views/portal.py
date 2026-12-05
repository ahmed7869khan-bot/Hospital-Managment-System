"""Patient portal (/my): login with mobile number + one-time SMS code; see appointments, prescriptions, signed-off
lab reports and bills of every patient registered with that mobile (family). Read-only.

Switched on by the admin (Settings > Patient portal) and only works when an SMS gateway is set up (the code must reach
the patient's phone). Codes: 6 digits, valid 5 minutes, 5 tries, hashed; 3 codes per mobile and 10 per computer per hour.
"""
import re
import secrets
from datetime import datetime, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import (AuditLog, Appointment, Bill, LabOrder, Message, Patient, Payment, PortalOtp, Prescription, Setting,
                      Visit, now)

bp = Blueprint("portal", __name__, url_prefix="/my")
IDLE = timedelta(minutes=15)


def enabled():
    from ..messaging import provider_ready
    return Setting.get("portal_enabled") == "1" and (provider_ready() or bool(current_app.config.get("OTP_SENDER")))


def _mobile(raw):
    d = re.sub(r"\D", "", raw or "")
    return d[-10:] if len(d) >= 10 else ""


def _log(action, detail=""):
    db.session.add(AuditLog(user_id=None, action=f"portal {action}", entity="portal", detail=detail[:255],
                            ip=(request.remote_addr or "")[:45]))


def _patients():
    mob = session.get("portal_mobile")
    seen = session.get("portal_seen")
    if not mob or not seen or datetime.now() - datetime.fromisoformat(seen) > IDLE:
        session.pop("portal_mobile", None)
        return None
    session["portal_seen"] = datetime.now().isoformat(timespec="seconds")
    return [p for p in Patient.query.filter(Patient.phone.like(f"%{mob}")).all() if _mobile(p.phone) == mob]


def _send_code(mobile, code):
    sender = current_app.config.get("OTP_SENDER")  # tests inject a fake sender
    text = f"{Setting.get('hospital_name') or 'Hospital'}: your login code is {code}. It is valid for 5 minutes. Do not share it with anyone."
    if sender:
        return sender(mobile, text)
    from ..messaging import send_sms
    m = Message(to=mobile, kind="custom", text=text)  # not saved: the code is never stored in the outbox
    return send_sms(m)[0]


@bp.route("/", methods=["GET"])
def home():
    if not enabled():
        return render_template("portal/off.html")
    pts = _patients()
    if pts is None:
        return redirect(url_for("portal.login"))
    ids = [p.id for p in pts]
    today = datetime.now().date()
    data = {
        "patients": pts,
        "appointments": Appointment.query.filter(Appointment.patient_id.in_(ids), Appointment.date >= today,
                                                 Appointment.status.in_(("booked", "checked_in"))).order_by(Appointment.date, Appointment.time).all(),
        "visits": Visit.query.filter(Visit.patient_id.in_(ids), Visit.admission_id.is_(None)).order_by(Visit.started_at.desc()).limit(30).all(),
        "reports": {v: LabOrder.query.filter_by(visit_id=v, status="reported").count()
                    for v in [x.visit_id for x in LabOrder.query.filter(LabOrder.patient_id.in_(ids), LabOrder.status == "reported")]},
        "bills": Bill.query.filter(Bill.patient_id.in_(ids), Bill.status != "cancelled").order_by(Bill.id.desc()).limit(30).all(),
    }
    from .. import payments_online as po
    from ..models import PaymentLink
    data["paylinks"] = {}
    if po.ready():
        for lk in PaymentLink.query.filter(PaymentLink.bill_id.in_([b.id for b in data["bills"]]),
                                           PaymentLink.status.in_(("created", "partially_paid"))).all():
            try:
                po.refresh(lk)
            except RuntimeError:
                pass
            if lk.status in ("created", "partially_paid"):
                data["paylinks"][lk.bill_id] = lk.short_url
        db.session.flush()
    _log("view", f"mobile ...{session['portal_mobile'][-4:]}")
    db.session.commit()
    return render_template("portal/home.html", **data)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if not enabled():
        return render_template("portal/off.html")
    step = "mobile"
    mobile = _mobile(request.form.get("mobile"))
    if request.method == "POST":
        hour = now() - timedelta(hours=1)
        ip = (request.remote_addr or "")[:45]
        if request.form.get("code"):  # step 2: check the code
            otp = PortalOtp.query.filter_by(mobile=mobile, used=False).order_by(PortalOtp.id.desc()).first()
            code = re.sub(r"\D", "", request.form.get("code", ""))
            if not otp or otp.expires_at < now() or otp.attempts >= 5:
                flash("The code has expired. Ask for a new one.", "error")
            elif not check_password_hash(otp.code_hash, code):
                otp.attempts += 1
                db.session.commit()
                flash(f"Wrong code. {max(0, 5 - otp.attempts)} tries left.", "error")
                step = "code"
            else:
                otp.used = True
                session.pop("portal_mobile", None)
                session["portal_mobile"], session["portal_seen"] = mobile, datetime.now().isoformat(timespec="seconds")
                _log("login", f"mobile ...{mobile[-4:]}")
                db.session.commit()
                return redirect(url_for("portal.home"))
        elif not mobile:
            flash("Enter your 10-digit mobile number.", "error")
        elif PortalOtp.query.filter(PortalOtp.mobile == mobile, PortalOtp.created_at >= hour).count() >= 3 or \
                PortalOtp.query.filter(PortalOtp.ip == ip, PortalOtp.created_at >= hour).count() >= 10:
            flash("Too many codes asked for. Try again in an hour, or call the hospital.", "error")
        else:
            known = [p for p in Patient.query.filter(Patient.phone.like(f"%{mobile}")).all() if _mobile(p.phone) == mobile]
            code = f"{secrets.randbelow(1000000):06d}"
            db.session.add(PortalOtp(mobile=mobile, code_hash=generate_password_hash(code), expires_at=now() + timedelta(minutes=5), ip=ip))
            sent = _send_code(mobile, code) if known else True  # unknown numbers get the same answer (no hint who is a patient)
            _log("code", f"mobile ...{mobile[-4:]} {'sent' if known and sent else 'not registered' if not known else 'send failed'}")
            db.session.commit()
            if known and not sent:
                flash("We could not send the SMS just now. Please try again in a few minutes.", "error")
            else:
                flash("If this mobile number is registered with us, a 6-digit code has been sent by SMS.", "ok")
                step = "code"
    return render_template("portal/login.html", step=step, mobile=mobile)


@bp.route("/logout", methods=["POST"])
def logout():
    session.pop("portal_mobile", None)
    return redirect(url_for("portal.login"))


def _own(patient_id):
    pts = _patients()
    if pts is None:
        return None
    if patient_id not in {p.id for p in pts}:
        abort(404)
    return pts


def _doc(kind, ident):
    _log("download", f"{kind} {ident}")


@bp.route("/prescription/<int:vid>")
def prescription(vid):
    v = Visit.query.get_or_404(vid)
    if not enabled() or _own(v.patient_id) is None:
        return redirect(url_for("portal.login"))
    from .. import rx_lang
    from .printing import render_doc
    lang = request.args.get("lang") if request.args.get("lang") in ("hi", "ur") else "en"
    _doc("prescription", v.id)
    return render_doc("print/prescription.html", "Prescription", v=v, p=v.patient, lang=lang, L=rx_lang.labels(lang),
                      freq_local=rx_lang.freq_local, timing=rx_lang.timing,
                      rx=Prescription.query.filter(Prescription.visit_id == v.id, Prescription.status != "cancelled").all(),
                      tests=LabOrder.query.filter_by(visit_id=v.id).all())


@bp.route("/report/<int:vid>")
def report(vid):
    v = Visit.query.get_or_404(vid)
    if not enabled() or _own(v.patient_id) is None:
        return redirect(url_for("portal.login"))
    orders = LabOrder.query.filter_by(visit_id=v.id, status="reported").order_by(LabOrder.id).all()  # signed-off only
    if not orders:
        abort(404)
    from .printing import render_doc
    _doc("lab report", v.id)
    return render_doc("print/lab_report.html", "Lab report", v=v, p=v.patient, orders=orders)


@bp.route("/bill/<int:bid>")
def bill(bid):
    b = Bill.query.get_or_404(bid)
    if not enabled() or _own(b.patient_id) is None:
        return redirect(url_for("portal.login"))
    from ..numbering import rupees_in_words
    from .printing import render_doc
    groups = {}
    for i in b.items:
        groups.setdefault(i.source, []).append(i)
    _doc("bill", b.id)
    return render_doc("print/bill.html", "Bill", b=b, groups=groups, final=bool(b.finalised_at), words=rupees_in_words(b.total))


@bp.route("/receipt/<int:pid>")
def receipt(pid):
    pay = Payment.query.get_or_404(pid)
    if not enabled() or _own(pay.bill.patient_id) is None:
        return redirect(url_for("portal.login"))
    from ..numbering import rupees_in_words
    from .printing import render_doc
    _doc("receipt", pay.id)
    return render_doc("print/receipt.html", "Receipt", size="80mm", p=pay, b=pay.bill, words=rupees_in_words(abs(pay.amount)))
