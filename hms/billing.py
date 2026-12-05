"""Automatic billing: every department adds its own charges to the right bill.

Bills are never edited in place. Reductions (cancelled line, discount, whole-bill cancellation) are NEGATIVE
lines created only when a manager approves a request; refunds are negative payments (refund vouchers).
A reduction on a finalised bill gets a GST credit-note number.
"""
from decimal import ROUND_HALF_UP, Decimal

from flask import g

from .extensions import db
from .models import Admission, Bill, BillItem, LabOrder, Payment, Prescription, Visit, now
from .numbering import next_number


def money(x):
    return Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def bill_for_visit(visit):
    """Inpatient visits charge the admission bill; outpatient visits get one bill each."""
    if visit.admission_id:
        return bill_for_admission(visit.patient_id, visit.admission_id)
    b = Bill.query.filter_by(visit_id=visit.id).first()
    if b is None:
        b = Bill(patient_id=visit.patient_id, visit_id=visit.id, number=next_number("INV"))
        db.session.add(b)
        db.session.flush()
    return b


def bill_for_admission(patient_id, admission_id):
    b = Bill.query.filter_by(admission_id=admission_id).first()
    if b is None:
        b = Bill(patient_id=patient_id, admission_id=admission_id, number=next_number("INV"))
        db.session.add(b)
        db.session.flush()
    return b


def payer_rate(payer_id, ref_type, ref_id):
    """The insurer's agreed rate for a service or lab test, or None."""
    from .models import PayerRate
    if not payer_id or ref_type not in ("service", "lab_order") or not ref_id:
        return None
    if ref_type == "service":
        r = PayerRate.query.filter_by(payer_id=payer_id, service_id=ref_id, active=True).first()
    else:
        o = db.session.get(LabOrder, ref_id)
        r = PayerRate.query.filter_by(payer_id=payer_id, lab_test_id=o.test_id, active=True).first() if o else None
    return r.rate if r else None


def charge(bill, source, description, qty, unit_price, ref_type="", ref_id=None):
    rate = payer_rate(bill.payer_id, ref_type, ref_id)  # insurer rate card wins over the hospital tariff
    if rate is not None:
        unit_price = rate
        description = f"{description} (insurer rate)"
    qty, unit_price = Decimal(str(qty)), money(unit_price)
    item = BillItem(bill_id=bill.id, source=source, description=description[:255], qty=qty, unit_price=unit_price,
                    amount=money(qty * unit_price), ref_type=ref_type, ref_id=ref_id,
                    created_by=g.user.id if g.get("user") else None)
    db.session.add(item)
    if bill.status in ("paid", "cancelled") or bill.finalised_at:
        # a new charge (e.g. a late test) re-opens the bill; it must be finalised again
        from .security import audit
        if bill.finalised_at:
            audit("bill re-opened by new charge", "bill", bill.id, description[:60])
        bill.status, bill.closed_at, bill.finalised_at, bill.finalised_by = "open", None, None, None
    db.session.flush()
    db.session.refresh(bill)
    return item


def maybe_close(bill):
    """Close the bill when nothing is owed, unless the patient is still admitted."""
    db.session.flush()  # keep pending changes (e.g. status set by the caller) before re-reading the totals
    db.session.refresh(bill)
    if bill.status == "cancelled":
        return
    still_admitted = bill.admission_id and db.session.get(Admission, bill.admission_id).status == "admitted"
    if bill.balance <= 0 and bill.items and not still_admitted:
        bill.status, bill.closed_at = "paid", now()


def credit_balance(bill):
    """Money the hospital owes back to the patient (paid more than the bill)."""
    return max(bill.paid - bill.total, Decimal("0"))


def can_cancel_line(item):
    if item.amount <= 0 or item.reversal_of or item.reversed:
        return False, "This line is already cancelled or is itself an adjustment."
    if item.source == "Pharmacy":
        return False, "Medicines are cancelled by a pharmacy return (stock goes back), not here."
    return True, ""


def _reverse(bill, item, reason, cn):
    db.session.add(BillItem(bill_id=bill.id, source=item.source, description=f"Cancelled: {item.description}"[:255],
                            qty=item.qty, unit_price=-item.unit_price, amount=-item.amount, ref_type="reversal",
                            reversal_of=item.id, credit_note_no=cn, created_by=g.user.id))


def apply_adjustment(adj):
    """Carry out an approved request. Returns an error message or ''. Caller commits."""
    b = adj.bill
    db.session.flush()
    db.session.refresh(b)
    cn = next_number("CN") if b.finalised_at and adj.kind != "refund" else ""
    if adj.kind == "cancel_item":
        ok, why = can_cancel_line(adj.item)
        if not ok:
            return why
        _reverse(b, adj.item, adj.reason, cn)
    elif adj.kind == "discount":
        if adj.amount <= 0 or adj.amount > b.total:
            return "The discount is more than the bill total."
        db.session.add(BillItem(bill_id=b.id, source="Discount", description=f"Discount: {adj.reason}"[:255], qty=1,
                                unit_price=-adj.amount, amount=-adj.amount, ref_type="discount", credit_note_no=cn, created_by=g.user.id))
    elif adj.kind == "cancel_bill":
        if b.paid > 0:
            return "Refund the payments first; a bill with money paid cannot be cancelled."
        for item in list(b.items):
            if item.amount > 0 and not item.reversal_of and not item.reversed:
                _reverse(b, item, adj.reason, cn)
        b.status, b.cancel_reason, b.closed_at = "cancelled", adj.reason, now()
    elif adj.kind == "refund":
        if adj.amount <= 0 or adj.amount > credit_balance(b):
            return f"The refund is more than the amount to give back ({credit_balance(b):,.2f})."
        p = Payment(bill_id=b.id, number=next_number("RFND"), amount=-adj.amount, mode=adj.mode or "Cash",
                    reference=adj.reference, received_by=g.user.id)
        db.session.add(p)
        db.session.flush()
        adj.payment_id = p.id
    else:
        return "Unknown request."
    adj.credit_note_no = cn
    db.session.flush()
    db.session.refresh(b)
    if adj.kind != "cancel_bill":
        maybe_close(b)
    return ""


def missed_charges(bill):
    """Rule-based check: things done for this patient that have no charge on the bill."""
    visits = (Visit.query.filter_by(admission_id=bill.admission_id).all() if bill.admission_id
              else [bill.visit] if bill.visit else [])
    vids = [v.id for v in visits]
    billed = {(i.ref_type, i.ref_id) for i in bill.items if i.amount > 0 and not i.reversed}
    out = []
    for o in LabOrder.query.filter(LabOrder.visit_id.in_(vids)).all() if vids else []:
        if ("lab_order", o.id) not in billed and o.test.price:
            out.append({"kind": "lab", "id": o.id, "text": f"{o.test.name} ({o.status}) has no charge", "amount": o.test.price})
    for rx in Prescription.query.filter(Prescription.visit_id.in_(vids), Prescription.status == "dispensed").all() if vids else []:
        if ("prescription", rx.id) not in billed:
            out.append({"kind": "info", "id": rx.id, "text": f"Medicine {rx.item.label} was dispensed but is not on this bill - check with the pharmacy"})
    for v in visits:
        if not bill.admission_id and v.doctor and v.doctor.consult_fee and ("visit", v.id) not in billed:
            out.append({"kind": "consult", "id": v.id, "text": f"Consultation with {v.doctor.name} has no charge", "amount": v.doctor.consult_fee})
    if bill.admission_id:
        a = db.session.get(Admission, bill.admission_id)
        if a.status == "discharged" and not any(i.source == "Bed" and i.amount > 0 for i in bill.items):
            out.append({"kind": "info", "id": a.id, "text": "Discharged, but no bed charges are on the bill"})
    return out
