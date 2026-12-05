"""Bills, payments, extra service charges and insurance claims."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import ai, family
from ..billing import apply_adjustment, can_cancel_line, charge, credit_balance, maybe_close, missed_charges, money
from ..extensions import db
from ..models import AIConsult, Bill, BillAdjustment, BillItem, LabOrder, Payer, Payment, Service, Visit, now
from ..numbering import next_number
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("billing", __name__, url_prefix="/billing")
MODES = ("UPI", "Cash", "Card", "Insurance", "Bank transfer", "Online")
CLAIM_STATES = ("Prepared", "Submitted", "Approved", "Rejected")
KINDS = {"cancel_item": "Cancel a line", "discount": "Discount", "refund": "Refund", "cancel_bill": "Cancel whole bill"}


@bp.route("/")
@roles_required("billing", "reception", "management")
def index():
    start = datetime.combine(date.today(), time.min)
    return render_template("billing.html",
                           open_bills=Bill.query.filter_by(status="open").order_by(Bill.id.desc()).all(),
                           paid_today=Payment.query.filter(Payment.paid_at >= start, Payment.paid_at < start + timedelta(days=1))
                           .order_by(Payment.id.desc()).all(),
                           claims=Bill.query.filter(Bill.payer_id.isnot(None)).order_by(Bill.id.desc()).limit(50).all())


@bp.route("/<int:bid>")
@roles_required("billing", "reception", "management")
def bill(bid):
    b = get_or_404(Bill, bid)
    from ..models import Admission
    adm = db.session.get(Admission, b.admission_id) if b.admission_id else None
    pending = [a for a in b.adjustments if a.status == "pending"]
    from .. import payments_online as po
    from ..models import PaymentLink
    links = PaymentLink.query.filter_by(bill_id=b.id).order_by(PaymentLink.id.desc()).all()
    if po.ready() and any(lk.status in ("created", "partially_paid") for lk in links):
        try:  # opening the bill checks pending links with Razorpay
            got = sum((po.refresh(lk) for lk in links), Decimal("0"))
            if got:
                audit("online payment received", "bill", b.id, f"{got}")
                flash(f"Online payment of {got:,.2f} received and recorded.", "ok")
            db.session.commit()
        except RuntimeError:
            db.session.rollback()
    return render_template("bill.html", b=b, adm=adm, modes=MODES[:-1], claim_states=CLAIM_STATES, kinds=KINDS, pending=pending,
                           links=links, pay_ready=po.ready(), pay_test=po.test_mode(),
                           credit=credit_balance(b), can_cancel_line=can_cancel_line,
                           payers=Payer.query.filter_by(active=True).order_by(Payer.name).all(),
                           services=Service.query.filter_by(active=True).order_by(Service.name).all())


@bp.route("/<int:bid>/pay", methods=["POST"])
@roles_required("billing", "reception")
def pay(bid):
    b = get_or_404(Bill, bid)
    try:
        amt = money(request.form.get("amount", "0"))
    except InvalidOperation:
        amt = Decimal("0")
    mode = request.form.get("mode", "Cash")
    if mode not in MODES or mode == "Online":  # online payments are recorded only from Razorpay's answer
        mode = "Cash"
    if amt <= 0 or amt > b.balance:
        flash(f"Enter an amount between 1 and {b.balance:,.2f}.", "error")
        return redirect(url_for("billing.bill", bid=bid))
    db.session.add(Payment(bill_id=b.id, number=next_number("RCPT"), amount=amt, mode=mode,
                           reference=request.form.get("reference", "")[:80], received_by=g.user.id))
    db.session.flush()
    maybe_close(b)
    audit("payment", "bill", b.id, f"{amt} {mode}")
    db.session.commit()
    flash("Payment recorded.", "ok")
    return redirect(url_for("billing.bill", bid=bid))


@bp.route("/<int:bid>/charge", methods=["POST"])
@roles_required("billing")
def add_charge(bid):
    b = get_or_404(Bill, bid)
    if b.status == "cancelled":
        flash("This bill is cancelled.", "error")
        return redirect(url_for("billing.bill", bid=bid))
    s = db.session.get(Service, request.form.get("service_id", type=int) or 0)
    qty = request.form.get("qty", type=int) or 1
    if not s or not 0 < qty <= 1000:
        flash("Choose a service and a quantity.", "error")
    else:
        was_final = bool(b.finalised_at)
        charge(b, "Service", s.name, qty, s.price, "service", s.id)
        audit("add charge", "bill", b.id, s.code)
        if was_final:
            flash("The bill was final; adding a charge re-opened it. Finalise it again.", "error")
        db.session.commit()
        flash(f"Added {s.name}.", "ok")
    if request.form.get("back") == "check":
        return redirect(url_for("billing.check", bid=bid))
    return redirect(url_for("billing.bill", bid=bid))


@bp.route("/<int:bid>/insurance", methods=["POST"])
@roles_required("billing")
def insurance(bid):
    b = get_or_404(Bill, bid)
    payer = db.session.get(Payer, request.form.get("payer_id", type=int) or 0)
    status = request.form.get("claim_status", "Prepared")
    if not payer or status not in CLAIM_STATES:
        flash("Choose the insurer/TPA and a claim status.", "error")
    else:
        b.payer_id, b.claim_status, b.claim_ref = payer.id, status, request.form.get("claim_ref", "")[:60]
        audit(f"claim {status.lower()}", "bill", b.id, payer.code)
        db.session.commit()
        flash(f"Claim with {payer.name} marked {status}.", "ok")
    return redirect(url_for("billing.bill", bid=bid))


# --------------------------------------------------------------------------- finalise, adjustments with approval, refunds
@bp.route("/<int:bid>/finalise", methods=["POST"])
@roles_required("billing")
def finalise(bid):
    b = get_or_404(Bill, bid)
    if b.finalised_at or b.status == "cancelled":
        flash("The bill is already final or cancelled.", "error")
    elif b.admission and b.admission.status == "admitted":
        flash("Discharge the patient first; bed days are added at discharge.", "error")
    elif not b.items:
        flash("There are no charges on this bill.", "error")
    elif any(a.status == "pending" for a in b.adjustments):
        flash("Some requests on this bill are waiting for approval. Finish them first.", "error")
    else:
        maybe_close(b)  # (reloads the bill, so set the final mark after it)
        b.finalised_at, b.finalised_by = now(), g.user.id
        if b.admission_id:  # 'ready to go home' = the inpatient bill is final
            family.record(b.admission, "ready_home")
        audit("finalise bill", "bill", b.id, f"{b.total}")
        db.session.commit()
        flash("Bill finalised. Any later reduction will get a credit note.", "ok")
    return redirect(url_for("billing.bill", bid=bid))


@bp.route("/<int:bid>/request", methods=["POST"])
@roles_required("billing")
def request_adjustment(bid):
    b = get_or_404(Bill, bid)
    f = request.form
    kind, reason = f.get("kind", ""), f.get("reason", "").strip()
    item = db.session.get(BillItem, f.get("item_id", type=int) or 0) if kind == "cancel_item" else None
    try:
        amount = money(f.get("amount") or "0")
    except InvalidOperation:
        amount = Decimal("0")
    error = ""
    if kind not in KINDS:
        error = "Choose what you want to do."
    elif len(reason) < 5:
        error = "Write the reason (at least a few words)."
    elif b.status == "cancelled":
        error = "This bill is already cancelled."
    elif any(a.status == "pending" and a.kind == kind and (a.bill_item_id == (item.id if item else None)) for a in b.adjustments):
        error = "The same request is already waiting for approval."
    elif kind == "cancel_item":
        if not item or item.bill_id != b.id:
            error = "Choose the line to cancel."
        else:
            ok, error = can_cancel_line(item)
            amount = item.amount
    elif kind == "discount" and not 0 < amount <= b.total:
        error = f"The discount must be between 1 and {b.total:,.2f}."
    elif kind == "refund" and not 0 < amount <= credit_balance(b):
        error = f"Nothing to refund, or more than the {credit_balance(b):,.2f} the patient paid extra."
    elif kind == "cancel_bill":
        if b.paid > 0:
            error = "Refund the payments first; a bill with money paid cannot be cancelled."
        amount = b.total
    if error:
        flash(error, "error")
        return redirect(url_for("billing.bill", bid=bid))
    mode = f.get("mode", "Cash") if f.get("mode") in MODES else "Cash"
    a = BillAdjustment(bill_id=b.id, kind=kind, bill_item_id=item.id if item else None, amount=amount, reason=reason[:255],
                       mode=mode if kind == "refund" else "", reference=f.get("reference", "")[:80], requested_by=g.user.id)
    db.session.add(a)
    db.session.flush()
    audit(f"request {kind}", "bill", b.id, f"{amount} {reason[:60]}")
    db.session.commit()
    flash(f"{KINDS[kind]} of {amount:,.2f} sent for approval by a manager.", "ok")
    return redirect(url_for("billing.bill", bid=bid))


@bp.route("/approvals")
@roles_required("management")
def approvals():
    return render_template("bill_approvals.html", kinds=KINDS,
                           pending=BillAdjustment.query.filter_by(status="pending").order_by(BillAdjustment.id).all(),
                           done=BillAdjustment.query.filter(BillAdjustment.status != "pending").order_by(BillAdjustment.id.desc()).limit(30).all())


@bp.route("/adjustments/<int:aid>/decide", methods=["POST"])
@roles_required("management")
def decide(aid):
    a = get_or_404(BillAdjustment, aid)
    note = request.form.get("note", "").strip()[:255]
    if a.status != "pending":
        flash("This request was already decided.", "error")
    elif a.requested_by == g.user.id:
        flash("You cannot approve your own request. Another manager must decide.", "error")
    elif request.form.get("decision") == "reject":
        if not note:
            flash("Write why the request is rejected.", "error")
        else:
            a.status, a.decided_by, a.decided_at, a.decision_note = "rejected", g.user.id, now(), note
            audit(f"reject {a.kind}", "bill", a.bill_id, note[:60])
            db.session.commit()
            flash("Request rejected.", "ok")
    else:
        error = apply_adjustment(a)
        if error:
            db.session.rollback()
            flash(error, "error")
        else:
            a.status, a.decided_by, a.decided_at, a.decision_note = "approved", g.user.id, now(), note
            audit(f"approve {a.kind}", "bill", a.bill_id, f"{a.amount} {a.credit_note_no}")
            db.session.commit()
            extra = f" Credit note {a.credit_note_no}." if a.credit_note_no else ""
            extra += " Give the patient the refund voucher." if a.kind == "refund" else ""
            flash(f"{KINDS[a.kind]} approved.{extra}", "ok")
    return redirect(request.referrer or url_for("billing.approvals"))


# --------------------------------------------------------------------------- missed charges (rules + AI)
@bp.route("/<int:bid>/check", methods=["GET", "POST"])
@roles_required("billing")
def check(bid):
    from .ai import HOURLY_LIMIT
    b = get_or_404(Bill, bid)
    if request.method == "POST":
        recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
        if not ai.ready():
            flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
        elif recent >= HOURLY_LIMIT:
            flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
        else:
            case = ai.build_bill_case(b)
            status, data, request_id, error = ai.check_bill(case)
            db.session.add(AIConsult(patient_id=b.patient_id, bill_id=b.id, requested_by=g.user.id, model=ai.current_model(),
                                     request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False),
                                     output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
            audit("ai bill check", "bill", b.id, status)
            db.session.commit()
            if error:
                flash(error, "error")
        return redirect(url_for("billing.check", bid=bid))
    last = AIConsult.query.filter(AIConsult.bill_id == b.id, db.or_(AIConsult.purpose == "", AIConsult.purpose.is_(None))).order_by(AIConsult.id.desc()).first()
    suggestions, notes = [], []
    if last and last.status == "ok" and last.output_json:
        data = json.loads(last.output_json)
        for s in data.get("possible_missed_charges", []):
            svc = Service.query.filter_by(code=s.get("service_code", ""), active=True).first()
            if svc:
                suggestions.append({"service": svc, "evidence": s.get("evidence", ""), "confidence": s.get("confidence", ""),
                                    "qty": max(1, min(int(s.get("quantity") or 1), 100))})
        notes = data.get("other_observations", [])
    return render_template("bill_check.html", b=b, rules=missed_charges(b), suggestions=suggestions, notes=notes, last=last,
                           ready=ai.ready())


@bp.route("/<int:bid>/add-missed", methods=["POST"])
@roles_required("billing")
def add_missed(bid):
    b = get_or_404(Bill, bid)
    kind, ref = request.form.get("kind"), request.form.get("id", type=int)
    found = {(m["kind"], m["id"]) for m in missed_charges(b)}
    if (kind, ref) not in found or kind not in ("lab", "consult"):
        flash("That charge is no longer missing.", "error")
        return redirect(url_for("billing.check", bid=bid))
    if kind == "lab":
        o = db.session.get(LabOrder, ref)
        charge(b, "Radiology" if o.test.category == "Radiology" else "Lab", o.test.name, 1, o.test.price, "lab_order", o.id)
    else:
        v = db.session.get(Visit, ref)
        charge(b, "Consultation", f"Consultation - {v.doctor.name}", 1, v.doctor.consult_fee, "visit", v.id)
    audit("add missed charge", "bill", b.id, f"{kind} {ref}")
    db.session.commit()
    flash("Charge added.", "ok")
    return redirect(url_for("billing.check", bid=bid))


# --------------------------------------------------------------------------- online payment links (Razorpay)
@bp.route("/<int:bid>/paylink", methods=["POST"])
@roles_required("billing", "reception")
def paylink(bid):
    from .. import payments_online as po
    from ..messaging import queue
    from ..models import Setting
    b = get_or_404(Bill, bid)
    if not po.ready():
        flash("Online payment is not set up (Settings > Online payment).", "error")
        return redirect(url_for("billing.bill", bid=bid))
    try:
        amt = money(request.form.get("amount") or b.balance)
    except InvalidOperation:
        amt = Decimal("0")
    if amt <= 0 or amt > b.balance or b.status == "cancelled":
        flash(f"The amount must be between 1 and the balance {b.balance:,.2f}.", "error")
        return redirect(url_for("billing.bill", bid=bid))
    try:
        link = po.create_link(b, amt)
    except (RuntimeError, ValueError, KeyError) as exc:
        flash(f"Could not create the payment link: {exc}", "error")
        return redirect(url_for("billing.bill", bid=bid))
    text = (f"{Setting.get('hospital_name') or 'Hospital'}: please pay Rs {amt:,.2f} for bill {b.number} here: {link.short_url} "
            "(UPI / card / net banking). The link is valid for 7 days.")
    queue(b.patient, "custom", text, "paylink", link.id)
    audit("payment link", "bill", b.id, f"{amt} {link.plink_id}")
    db.session.commit()
    flash(f"Payment link created: {link.short_url} - send it from Patient messages (WhatsApp) or read it to the patient.", "ok")
    return redirect(url_for("billing.bill", bid=bid))


@bp.route("/<int:bid>/paylink/check", methods=["POST"])
@roles_required("billing", "reception")
def paylink_check(bid):
    from .. import payments_online as po
    from ..models import PaymentLink
    b = get_or_404(Bill, bid)
    got = Decimal("0")
    try:
        for link in PaymentLink.query.filter_by(bill_id=b.id).all():
            got += po.refresh(link)
    except RuntimeError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return redirect(url_for("billing.bill", bid=bid))
    if got:
        audit("online payment received", "bill", b.id, f"{got}")
    db.session.commit()
    flash(f"Online payment of {got:,.2f} received and recorded." if got else "No new online payment yet.", "ok")
    return redirect(url_for("billing.bill", bid=bid))
