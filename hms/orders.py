"""Placing orders from a protocol or from AI suggestions, using the same rules as manual orders.
The doctor always chooses which lines to order; nothing here is called without that choice."""
from datetime import timedelta

from flask import g

from .billing import bill_for_visit, charge
from .extensions import db
from .ipd_schedule import FREQUENCIES, doses_per_day
from .models import LabOrder, MedicationOrder, Prescription, Visit, now
from .safety import check_medicine


def order_tests(visit, tests):
    bill = bill_for_visit(visit) if tests else None
    for t in tests:
        o = LabOrder(visit_id=visit.id, patient_id=visit.patient_id, test_id=t.id, ordered_by=g.user.id)
        db.session.add(o)
        db.session.flush()
        charge(bill, "Radiology" if t.category == "Radiology" else "Lab", t.name, 1, t.price, "lab_order", o.id)
    return len(tests)


def quantity(freq, days, qty):
    if qty and qty > 0:
        return qty
    if freq in FREQUENCIES and doses_per_day(freq):
        return max(1, doses_per_day(freq) * max(days, 1))
    return 1


def prescribe_opd(visit, item, dose, freq, days, qty):
    """OPD prescription (goes to the pharmacy queue). Returns the safety warnings."""
    warnings = check_medicine(visit.patient, item)
    label = FREQUENCIES[freq][0] if freq in FREQUENCIES else freq
    db.session.add(Prescription(visit_id=visit.id, patient_id=visit.patient_id, item_id=item.id, dose=dose[:40],
                                frequency=label[:40], days=days, qty=quantity(freq, days, qty)))
    return warnings


def order_ipd_medicine(admission, orders_visit, item, dose, route, freq, days, qty, instructions):
    """Inpatient medicine order + its pharmacy request. Returns the safety warnings."""
    if freq not in FREQUENCIES:
        raise ValueError("unknown frequency")
    warnings = check_medicine(admission.patient, item)
    days = days if freq not in ("STAT", "SOS") else 0
    if freq not in ("STAT", "SOS") and days < 1:
        days = 1
    rx = Prescription(visit_id=orders_visit.id, patient_id=admission.patient_id, item_id=item.id, dose=dose[:40],
                      frequency=FREQUENCIES[freq][0], days=days, qty=quantity(freq, days, qty))
    db.session.add(rx)
    db.session.flush()
    start = now()
    db.session.add(MedicationOrder(admission_id=admission.id, item_id=item.id, dose=dose[:40], route=route[:20], frequency=freq,
                                   instructions=(instructions or "")[:255], start_at=start,
                                   end_at=start + timedelta(days=days) if days else None, ordered_by=g.user.id, prescription_id=rx.id))
    return warnings


def orders_visit_for(admission):
    from .views.ward import IPD_ORDERS
    v = Visit.query.filter_by(admission_id=admission.id, complaints=IPD_ORDERS).first()
    if v is None:
        v = Visit(patient_id=admission.patient_id, doctor_id=admission.doctor_id, admission_id=admission.id, complaints=IPD_ORDERS)
        db.session.add(v)
        db.session.flush()
    return v
