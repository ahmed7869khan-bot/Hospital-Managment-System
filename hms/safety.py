"""Automatic safety checks: NEWS2 early warning score and medicine checks (allergy, duplicate, interaction).

NEWS2 follows the Royal College of Physicians National Early Warning Score 2 (scale 1 for SpO2).
It is a screening aid for adults; it does not replace clinical judgement and is not validated for
children or pregnancy.
"""
from datetime import timedelta
from decimal import Decimal

from .models import DrugInteraction, MedicationOrder, Prescription, now

PENICILLINS = ("amoxicillin", "ampicillin", "penicillin", "cloxacillin", "piperacillin", "flucloxacillin", "benzathine")


def _band(value, bands):
    for upper, points in bands:
        if value <= upper:
            return points
    return bands[-1][1]


def news2(v):
    """Return (score, level, parts) or (None, 'incomplete', parts) when a parameter is missing.
    level: low (0-4), low-medium (a single parameter scores 3), medium (5-6), high (7+)."""
    parts = {}
    if v.rr is not None:
        parts["Resp. rate"] = _band(v.rr, [(8, 3), (11, 1), (20, 0), (24, 2), (999, 3)])
    if v.spo2 is not None:
        parts["SpO2"] = _band(v.spo2, [(91, 3), (93, 2), (95, 1), (100, 0)])
    if v.on_oxygen is not None:
        parts["Oxygen"] = 2 if v.on_oxygen else 0
    if v.bp_sys is not None:
        parts["Systolic BP"] = _band(v.bp_sys, [(90, 3), (100, 2), (110, 1), (219, 0), (999, 3)])
    if v.pulse is not None:
        parts["Pulse"] = _band(v.pulse, [(40, 3), (50, 1), (90, 0), (110, 1), (130, 2), (999, 3)])
    parts["Consciousness"] = 0 if (v.avpu or "A") == "A" else 3
    if v.temp is not None:
        c = (Decimal(str(v.temp)) - 32) * 5 / 9
        parts["Temperature"] = 3 if c <= Decimal("35.0") else 1 if c <= Decimal("36.0") else 0 if c <= Decimal("38.0") \
            else 1 if c <= Decimal("39.0") else 2
    needed = {"Resp. rate", "SpO2", "Oxygen", "Systolic BP", "Pulse", "Consciousness", "Temperature"}
    if not needed <= parts.keys():
        return None, "incomplete", parts
    score = sum(parts.values())
    if score >= 7:
        level = "high"
    elif score >= 5:
        level = "medium"
    elif any(p == 3 for p in parts.values()):
        level = "low-medium"
    else:
        level = "low"
    return score, level, parts


NEWS2_ACTION = {
    "low": "Continue routine monitoring (at least every 12 hours).",
    "low-medium": "A single vital sign is very abnormal: urgent review by the ward doctor.",
    "medium": "Urgent review by a doctor; monitor at least every hour.",
    "high": "EMERGENCY: immediate review by a senior doctor / rapid response team; continuous monitoring.",
}


def _current_generics(patient_id, exclude_rx=None):
    """Generic names the patient is on now: active inpatient orders + prescriptions from the last 7 days."""
    names = {}
    for o in MedicationOrder.query.join(MedicationOrder.admission).filter(
            MedicationOrder.status == "active").all():
        if o.admission.patient_id == patient_id:
            names[o.item.generic.lower()] = o.item.label
    since = now() - timedelta(days=7)
    for r in Prescription.query.filter(Prescription.patient_id == patient_id, Prescription.status != "cancelled",
                                       Prescription.created_at >= since).all():
        if r.id != exclude_rx:
            names[r.item.generic.lower()] = r.item.label
    return names


def check_medicine(patient, item, exclude_rx=None):
    """Warnings to show the doctor before (or as) a medicine is ordered."""
    warnings = []
    generic = item.generic.lower()
    allergy = (patient.allergies or "").lower()
    if allergy:
        words = [w for w in allergy.replace(",", " ").replace(";", " ").split() if len(w) > 3]
        if generic in allergy or any(w in generic for w in words) or ("penicillin" in allergy and any(p in generic for p in PENICILLINS)):
            warnings.append(f"ALLERGY: patient has a recorded allergy ({patient.allergies}). Check before giving {item.generic}.")
    current = _current_generics(patient.id, exclude_rx)
    if generic in current:
        warnings.append(f"DUPLICATE: patient is already on {current[generic]}.")
    for x in DrugInteraction.query.filter_by(active=True).all():
        a, b = x.generic_a.lower().strip(), x.generic_b.lower().strip()
        other = b if a in generic else a if b in generic else None
        if other:
            hit = next((label for g, label in current.items() if other in g), None)
            if hit:
                warnings.append(f"INTERACTION ({x.severity}): {item.generic} with {hit}. {x.note}".strip())
    return warnings
