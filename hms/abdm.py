"""ABDM (Ayushman Bharat Digital Mission) - phase 1: identifiers and readiness.

What this phase does (no ABDM connection yet):
  * ABHA number (14 digits, shown as XX-XXXX-XXXX-XXXX) and ABHA address (e.g. name@abdm) on each patient,
    checked for format and never shared by two patients;
  * HPR ID (Healthcare Professionals Registry) on each doctor, HFR ID (Health Facility Registry) for the hospital;
  * a readiness page (Admin > ABDM) listing what is still needed before the sandbox integration.

Not yet (needs the hospital's own ABDM sandbox client ID/secret and the official API documentation from the
sandbox portal): verifying or creating ABHA with OTP (M1), linking records / sharing with consent (M2, M3).
The ABHA number typed here is NOT verified with ABDM - reception should check it against the patient's ABHA card.
"""
import os
import re

from .models import Patient, Setting, User

ADDRESS_RE = re.compile(r"^[a-z0-9][a-z0-9._]{2,49}@[a-z]{2,10}$")


def clean_abha_number(raw):
    """Returns (formatted, error). Empty input -> ("", None)."""
    raw = (raw or "").strip()
    if not raw:
        return "", None
    digits = re.sub(r"[\s-]", "", raw)
    if not digits.isdigit() or len(digits) != 14:
        return raw, "The ABHA number must have 14 digits (as on the ABHA card, e.g. 12-3456-7890-1234)."
    return f"{digits[:2]}-{digits[2:6]}-{digits[6:10]}-{digits[10:]}", None


def clean_abha_address(raw):
    raw = (raw or "").strip().lower()
    if not raw:
        return "", None
    if not ADDRESS_RE.match(raw):
        return raw, "The ABHA address looks wrong. It is written like name@abdm (as on the ABHA card or app)."
    return raw, None


def duplicate(field, value, patient_id):
    """Another patient who already has this ABHA number / address (ABHA belongs to ONE person)."""
    if not value:
        return None
    q = Patient.query.filter(getattr(Patient, field) == value)
    if patient_id:
        q = q.filter(Patient.id != patient_id)
    return q.first()


def readiness():
    """Checklist rows: (item, ok, detail)."""
    rows = []
    hfr = Setting.get("abdm_hfr_id") or ""
    rows.append(("Hospital registered in the Health Facility Registry (HFR ID entered in Settings)", bool(hfr),
                 hfr or "Register at facility.abdm.gov.in, then enter the HFR ID in Settings > ABDM"))
    docs = User.query.filter(User.role == "doctor", User.active.is_(True)).all()
    with_hpr = [d for d in docs if d.hpr_id]
    rows.append(("Doctors registered in the Healthcare Professionals Registry (HPR ID on each doctor)",
                 bool(docs) and len(with_hpr) == len(docs),
                 f"{len(with_hpr)} of {len(docs)} doctors" + (" - missing: " + ", ".join(d.name for d in docs if not d.hpr_id)[:300]
                                                              if len(with_hpr) < len(docs) else "")))
    total = Patient.query.count()
    nums = [p.abha for p in Patient.query.filter(Patient.abha != "").all()]
    bad = sum(1 for n in nums if clean_abha_number(n)[1])
    rows.append(("Patients' ABHA numbers in the correct 14-digit format", bad == 0,
                 f"{len(nums) - bad} of {total} patients have an ABHA number" +
                 (f"; {bad} entered in a wrong format - open the patient, correct it from the ABHA card" if bad else "")))
    creds = bool(os.environ.get("ABDM_CLIENT_ID") and os.environ.get("ABDM_CLIENT_SECRET"))
    rows.append(("ABDM sandbox client ID and secret (in .env, never in the database)", creds,
                 "Apply at sandbox.abdm.gov.in (needs the HFR ID); put ABDM_CLIENT_ID and ABDM_CLIENT_SECRET in .env"))
    pub = Setting.get("abdm_public_url") or ""
    rows.append(("A public HTTPS address that ABDM can call back (needed for record sharing, M2)", pub.startswith("https://"),
                 pub or "The HMS is only inside the hospital network now. ABDM sends answers to the hospital's server, so this "
                        "needs a domain + HTTPS reachable from the internet for the ABDM paths only - decide with your IT person"))
    rows.append(("Privacy notice and patient consent for sharing records through ABDM", Setting.get("abdm_privacy_ok") == "1",
                 "The medical director / legal adviser confirms the privacy notice covers ABDM (Settings > ABDM)"))
    return rows
