"""AI clinical assistant (Claude API).

What it does: builds a DE-IDENTIFIED summary of the case (no name, UHID, phone, address, ABHA or staff
names), asks Claude for suggestions in a fixed JSON format, then maps suggested tests and medicines onto
the hospital's own test list and pharmacy items and runs the usual safety checks.
What it never does: order anything. The doctor ticks what to order.

Needs: ANTHROPIC_API_KEY in .env, and the admin switching it on in Settings (with the name of the person
who approved sending de-identified data to the AI provider).
"""
import json
import os
import re

from flask import current_app

from .models import LabOrder, LabTest, Item, MedicationOrder, Prescription, Protocol, Setting, VitalSign, Visit
from .safety import check_medicine

MODEL = "claude-opus-5-5"  # default
# Models the admin can choose in Settings (id -> label shown). Both take the same request below.
MODELS = {
    "claude-opus-5-5": "Claude Opus 5.5 - recommended (newest Opus; about $4 / $20 per million tokens in/out)",
    "claude-fable-5-2": "Claude Fable 5.2 - most capable (about $8 / $40 per million tokens; slower)",
}


def current_model():
    m = Setting.get("ai_model", MODEL)
    return m if m in MODELS else MODEL
FREQ_CODES = ["OD", "BD", "TDS", "QID", "Q6H", "Q8H", "HS", "STAT", "SOS"]

SYSTEM = """You are a clinical decision-support assistant inside a hospital management system in India.
Your reader is the treating doctor, a licensed physician who makes every decision. You never talk to the patient.

Given a de-identified case, suggest what the doctor may want to consider:
- a short differential diagnosis with likelihood and the findings that support each item;
- red flags that need urgent action (danger signs, values that suggest deterioration);
- investigations, choosing test codes ONLY from the hospital test list provided (use the exact code);
- medicines by generic name and strength with dose, route, frequency code and number of days, adjusted for the
  patient's age, sex, weight if given, allergies, current medicines and lab results;
- non-drug care (fluids, diet, monitoring, nursing care, when to admit, refer or review).

Rules:
- Base suggestions on widely accepted guidelines; prefer Indian national guidance (ICMR, NCDC, NVBDCP) where it exists.
- Never suggest a medicine the patient is allergic to or that clashes with a current medicine; mention the reason in caution.
- If the information is not enough for a safe suggestion, say so in missing_information and suggest less, not more.
- Do not invent findings, results or history that are not in the case.
- Keep each text field short and clinical. Frequency must be one of: OD, BD, TDS, QID, Q6H, Q8H, HS, STAT, SOS.
- If one of the hospital's approved protocols fits, name it in protocol_match, else leave it empty.
- days is 0 for STAT and SOS medicines."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "differential": {"type": "array", "items": {"type": "object", "properties": {
            "condition": {"type": "string"}, "likelihood": {"type": "string", "enum": ["high", "moderate", "low"]},
            "reasoning": {"type": "string"}}, "required": ["condition", "likelihood", "reasoning"], "additionalProperties": False}},
        "red_flags": {"type": "array", "items": {"type": "string"}},
        "suggested_tests": {"type": "array", "items": {"type": "object", "properties": {
            "test_code": {"type": "string"}, "reason": {"type": "string"}}, "required": ["test_code", "reason"], "additionalProperties": False}},
        "suggested_medicines": {"type": "array", "items": {"type": "object", "properties": {
            "generic_name": {"type": "string"}, "strength": {"type": "string"}, "dose": {"type": "string"}, "route": {"type": "string"},
            "frequency": {"type": "string", "enum": FREQ_CODES}, "days": {"type": "integer"}, "reason": {"type": "string"},
            "caution": {"type": "string"}},
            "required": ["generic_name", "strength", "dose", "route", "frequency", "days", "reason", "caution"], "additionalProperties": False}},
        "non_drug_care": {"type": "array", "items": {"type": "string"}},
        "missing_information": {"type": "array", "items": {"type": "string"}},
        "protocol_match": {"type": "string"},
    },
    "required": ["summary", "differential", "red_flags", "suggested_tests", "suggested_medicines", "non_drug_care",
                 "missing_information", "protocol_match"],
    "additionalProperties": False,
}


class AIUnavailable(Exception):
    pass


def ready():
    """True when the admin has switched the assistant on and an API key (or a test client) is present."""
    if Setting.get("ai_enabled") != "1" or not Setting.get("ai_approved_by"):
        return False
    return bool(current_app.config.get("AI_CLIENT_FACTORY") or os.environ.get("ANTHROPIC_API_KEY"))


def _client():
    factory = current_app.config.get("AI_CLIENT_FACTORY")
    if factory:
        return factory()
    import anthropic
    return anthropic.Anthropic(timeout=180.0, max_retries=2)


def _scrub(text, patient):
    """Remove the patient's name, phone and UHID from free text, in case staff typed them into notes."""
    text = text or ""
    for part in [patient.name, *patient.name.split(), patient.phone, patient.uhid, patient.abha]:
        if part and len(part) > 2:
            text = re.sub(re.escape(part), "[patient]", text, flags=re.IGNORECASE)
    return text.strip()[:2000]


def build_case(patient, visit=None, admission=None):
    """De-identified case summary sent to the AI. Nothing here identifies the patient."""
    case = {"age_years": patient.age, "sex": {"F": "female", "M": "male"}.get(patient.gender, "not recorded"),
            "allergies": patient.allergies or "none recorded", "blood_group": patient.blood_group or "",
            "setting": "inpatient" if admission else "outpatient"}
    visits = []
    if visit:
        visits = [visit]
    if admission:
        case["admission"] = {"reason": _scrub(admission.reason, patient), "day_of_stay": None}
        from .models import now
        case["admission"]["day_of_stay"] = (now().date() - admission.admitted_at.date()).days + 1
        visits = Visit.query.filter_by(admission_id=admission.id).order_by(Visit.started_at.desc()).limit(5).all()
    case["consultation_notes"] = [{"complaints": _scrub(v.complaints, patient), "diagnosis": _scrub(v.diagnosis, patient),
                                   "notes": _scrub(v.notes, patient),
                                   "vitals": {k: getattr(v, k) for k in ("temp", "bp", "pulse", "spo2", "weight") if getattr(v, k)}}
                                  for v in visits if v.complaints != "Inpatient medication orders"]
    if admission:
        vit = VitalSign.query.filter_by(admission_id=admission.id).order_by(VitalSign.taken_at.desc()).limit(6).all()
        case["recent_vitals"] = [{"hours_ago": None, "temp_f": float(x.temp) if x.temp is not None else None, "pulse": x.pulse,
                                  "bp": f"{x.bp_sys}/{x.bp_dia}" if x.bp_sys else None, "rr": x.rr, "spo2": x.spo2, "on_oxygen": x.on_oxygen,
                                  "avpu": x.avpu, "sugar": x.sugar, "news2": x.news2} for x in vit]
        from .models import now
        for row, x in zip(case["recent_vitals"], vit):
            row["hours_ago"] = round((now() - x.taken_at).total_seconds() / 3600, 1)
    labs = LabOrder.query.filter_by(patient_id=patient.id, status="reported").order_by(LabOrder.reported_at.desc()).limit(15).all()
    case["lab_results"] = [{"test": o.test.name, "result": _scrub(o.result, patient), "unit": o.test.unit, "normal_range": o.test.normal_range,
                            "flag": o.flag, "date": o.reported_at.date().isoformat() if o.reported_at else ""} for o in labs]
    current = set()
    if admission:
        current |= {f"{o.item.label} {o.dose} {o.route} {o.frequency}" for o in MedicationOrder.query.filter_by(admission_id=admission.id, status="active")}
    if visit:
        current |= {f"{r.item.label} {r.dose} {r.frequency}" for r in Prescription.query.filter(Prescription.visit_id == visit.id, Prescription.status != "cancelled")}
    case["current_medicines"] = sorted(current)
    return case


def _catalog():
    tests = LabTest.query.filter_by(active=True).order_by(LabTest.code).all()
    protocols = Protocol.query.filter_by(status="approved").order_by(Protocol.name).all()
    lines = ["HOSPITAL TEST LIST (code | name | category):"] + [f"{t.code} | {t.name} | {t.category}" for t in tests]
    lines += ["", "APPROVED HOSPITAL PROTOCOLS:"] + ([p.name for p in protocols] or ["(none)"])
    return "\n".join(lines)


def ask(case):
    """Call Claude. Returns (status, data_dict_or_None, request_id, error_text)."""
    import anthropic
    try:
        client = _client()
        response = client.beta.messages.create(
            model=current_model(),
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if this model declines on safety grounds, the API retries on a suitable model
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
            system=[{"type": "text", "text": SYSTEM},
                    {"type": "text", "text": _catalog(), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": "De-identified case (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}],
        )
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the hospital's internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to answer this case. Use your clinical judgement and protocols."
    if response.stop_reason == "max_tokens":
        return "error", None, request_id, "The AI answer was cut off. Try again."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."
    return "ok", data, request_id, ""


GENERAL_SYSTEM = """You are a medical reference assistant for doctors and nurses in a hospital in India.
Answer general clinical questions (drug doses and interactions, guidelines, differential diagnosis, how to manage a
condition) concisely and practically, for a qualified clinician. Prefer Indian national guidance (ICMR, NCDC, NVBDCP)
where it exists and say which guideline you are drawing on. Give adult and child doses separately when relevant.
If the question needs patient-specific details you do not have, say what is needed. Do not ask for or repeat any
patient's name or identifying details. Keep answers under 300 words unless the question needs more."""


def scrub_identifiers(text):
    """Remove phone numbers, Aadhaar-like and UHID-like numbers from a free-text question."""
    text = re.sub(r"\b\d{4}\s?\d{4}\s?\d{4}\b", "[number removed]", text)  # Aadhaar-like
    text = re.sub(r"(\+91[\s-]?)?\b[6-9]\d{9}\b", "[number removed]", text)  # Indian mobile
    text = re.sub(r"\bUH\d{5,}\b", "[id removed]", text, flags=re.IGNORECASE)
    return text.strip()[:4000]


def ask_general(question):
    """A general clinical question (no patient record). Returns (status, answer_text, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium"}, system=GENERAL_SYSTEM,
            messages=[{"role": "user", "content": scrub_identifiers(question)}])
    except anthropic.AuthenticationError:
        return "error", "", "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", "", "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", "", "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", "", "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", "", request_id, "The AI declined to answer this question."
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    return ("ok", text, request_id, "") if text else ("error", "", request_id, "The AI gave an empty answer. Try again.")


LAB_SYSTEM = """You help a doctor in a hospital in India understand an abnormal lab or imaging result.
You get a de-identified case: the test, its result, unit, normal range, the lab's flag, the patient's age and sex,
the working diagnosis and other recent results. Write for a qualified doctor, in plain short sections:
1. What the result means (how far from normal; is it likely to be real or could it be a sample problem such as haemolysis).
2. Common causes to consider in this patient, most likely first, using the other results given.
3. Suggested next steps: repeat or confirmatory tests, what to examine or ask, and when it is urgent.
4. Red flags that need immediate action.
Say clearly if the value is in a dangerous range. Do not give a final diagnosis; the doctor decides.
Do not ask for or mention any name or identifying details. Keep it under 250 words."""


def build_lab_case(order):
    """De-identified summary for explaining one lab result: no name, UHID, phone, sample number or staff names."""
    p = order.patient
    others = (LabOrder.query.filter(LabOrder.patient_id == p.id, LabOrder.id != order.id, LabOrder.status.in_(("resulted", "reported")))
              .order_by(LabOrder.id.desc()).limit(10).all())
    diagnosis = order.visit.diagnosis if order.visit else ""
    return {
        "test": order.test.name, "category": order.test.category, "result": _scrub(order.result, p)[:500],
        "unit": order.test.unit, "normal_range": order.test.normal_range, "lab_flag": order.flag or "Normal",
        "signed_off": order.status == "reported",
        "age_years": p.age, "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"), "allergies": p.allergies or "",
        "working_diagnosis": _scrub(diagnosis, p),
        "other_recent_results": [{"test": x.test.name, "result": _scrub(x.result, p)[:200], "unit": x.test.unit,
                                  "flag": x.flag or "Normal"} for x in others],
    }


def explain_lab(case):
    """Returns (status, text, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium"}, system=LAB_SYSTEM,
            messages=[{"role": "user", "content": "De-identified lab result (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}])
    except anthropic.AuthenticationError:
        return "error", "", "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", "", "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", "", "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", "", "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", "", request_id, "The AI declined to explain this result. Use your clinical judgement."
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    return ("ok", text, request_id, "") if text else ("error", "", request_id, "The AI gave an empty answer. Try again.")


BILL_SYSTEM = """You help the billing desk of a hospital in India find charges that were probably missed on a patient's bill.
You get a de-identified case: the setting (OPD / inpatient and days of stay), the lines already billed, the doctors' and
nurses' notes, the medicines ordered with their routes, the tests ordered, and the hospital's own SERVICE LIST with codes.
Find services that the notes show were actually DONE but are not on the bill (for example: dressing done, nebulisation given,
IV cannula inserted, catheter inserted, ECG taken, oxygen given, injection given, procedure performed).
Rules:
- Only suggest service_code values that appear in the SERVICE LIST. Never invent a code or a price.
- Do not suggest anything already billed. Do not suggest tests or medicines (they are billed by the lab and pharmacy).
- Quote the exact words from the notes as evidence. If the evidence is weak, set confidence to low.
- If nothing seems missed, return an empty list.
- other_observations: short notes for the billing staff (e.g. possible duplicate charges), at most 5."""

BILL_SCHEMA = {
    "type": "object",
    "properties": {
        "possible_missed_charges": {"type": "array", "items": {"type": "object", "properties": {
            "service_code": {"type": "string"}, "quantity": {"type": "integer"},
            "evidence": {"type": "string"}, "confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
            "required": ["service_code", "quantity", "evidence", "confidence"], "additionalProperties": False}},
        "other_observations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["possible_missed_charges", "other_observations"],
    "additionalProperties": False,
}


def build_bill_case(bill):
    """De-identified bill review case: no name, UHID, phone, bill number or staff names."""
    from .models import Admission, NursingNote, Service
    p = bill.patient
    case = {"setting": "inpatient" if bill.admission_id else "outpatient", "age_years": p.age,
            "billed_lines": [{"source": i.source, "description": _scrub(i.description, p)[:120], "qty": float(i.qty)}
                             for i in bill.items if i.amount > 0 and not i.reversed]}
    visits = Visit.query.filter_by(admission_id=bill.admission_id).all() if bill.admission_id else ([bill.visit] if bill.visit else [])
    case["doctor_notes"] = [{"complaints": _scrub(v.complaints, p), "diagnosis": _scrub(v.diagnosis, p), "notes": _scrub(v.notes, p)}
                            for v in visits if v.complaints != "Inpatient medication orders"]
    case["tests_ordered"] = [o.test.name for v in visits for o in LabOrder.query.filter_by(visit_id=v.id)]
    if bill.admission_id:
        a = db_get(Admission, bill.admission_id)
        end = a.discharged_at or now_()
        case["days_of_stay"] = (end.date() - a.admitted_at.date()).days + 1
        case["nursing_notes"] = [_scrub(n.note, p)[:500] for n in NursingNote.query.filter_by(admission_id=a.id).order_by(NursingNote.id).limit(60)]
        case["medicines_ordered"] = [f"{o.item.label} {o.route} {o.frequency}" for o in MedicationOrder.query.filter_by(admission_id=a.id)]
    case["service_list"] = [{"code": s.code, "name": s.name} for s in Service.query.filter_by(active=True).order_by(Service.name)]
    return case


def db_get(model, ident):
    from .extensions import db
    return db.session.get(model, ident)


def now_():
    from .models import now
    return now()


def check_bill(case):
    """Returns (status, data, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": BILL_SCHEMA}}, system=BILL_SYSTEM,
            messages=[{"role": "user", "content": "De-identified bill review (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}])
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to check this bill."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        return "ok", json.loads(text), request_id, ""
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."


ICD_SYSTEM = """You help a doctor in a hospital in India code diagnoses with WHO ICD-10.
You get a de-identified case: the doctor's diagnosis text, complaints, notes, age, sex and setting.
Suggest the ICD-10 codes that best match WHAT THE DOCTOR HAS WRITTEN - do not add diagnoses the doctor has not made.
Use the most specific valid ICD-10 code (with the decimal part when one exists). Mark one code as primary (the main
reason for this visit or admission). Give a one-line reason for each. At most 5 codes. If the text is too vague to code,
return the closest symptom code (chapter R) and say so in the reason."""

ICD_SCHEMA = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {"type": "object", "properties": {
        "code": {"type": "string"}, "title": {"type": "string"}, "reason": {"type": "string"}, "primary": {"type": "boolean"}},
        "required": ["code", "title", "reason", "primary"], "additionalProperties": False}}},
    "required": ["suggestions"], "additionalProperties": False,
}


def build_icd_case(visit=None, admission=None):
    """De-identified: the diagnosis text and notes only (names / phone / UHID blanked), age, sex, setting."""
    from .models import Visit as V
    p = (visit or admission).patient
    if admission:
        rounds = V.query.filter_by(admission_id=admission.id).order_by(V.started_at).all()
        text = "; ".join(x for x in [admission.final_diagnosis or ""] + [r.diagnosis for r in rounds if r.diagnosis] if x)
        complaints = admission.reason or ""
        notes = " ".join((r.notes or "") for r in rounds)[-1500:]
    else:
        text, complaints, notes = visit.diagnosis or "", visit.complaints or "", visit.notes or ""
    return {"setting": "inpatient discharge" if admission else "outpatient", "age_years": p.age,
            "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"),
            "diagnosis_text": _scrub(text, p)[:1000], "complaints": _scrub(complaints, p)[:800], "notes": _scrub(notes, p)[:1500]}


def suggest_icd(case):
    """Returns (status, data, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=8000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": ICD_SCHEMA}}, system=ICD_SYSTEM,
            messages=[{"role": "user", "content": "De-identified case (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}])
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to suggest codes."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        return "ok", json.loads(text), request_id, ""
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."


OPNOTE_SYSTEM = """You help a surgeon in a hospital in India write the operation note.
You get the de-identified details of the operation and the SURGEON'S OWN POINTS. Turn the points into a clear, complete
operation note in standard surgical style. Rules:
- Use ONLY what the surgeon wrote and the details given. Never invent findings, steps, implants, counts, blood loss or
  complications. If something is not stated, write "Not stated" (or 0 for blood loss) so the surgeon fills it in.
- procedure_details: numbered steps in the past tense (position, preparation, incision, steps, closure, dressing).
- post_op_orders: monitoring, analgesia, antibiotics, diet, drains, mobilisation - only as stated or clearly standard
  for this procedure, and mark standard ones with "(standard - confirm)".
- Keep it concise. The surgeon will correct and sign it."""

OPNOTE_SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("post_op_diagnosis", "findings", "procedure_details", "implants",
                                                     "complications", "specimen", "post_op_orders")}
    | {"blood_loss_ml": {"type": "integer"}},
    "required": ["post_op_diagnosis", "findings", "procedure_details", "implants", "complications", "specimen", "post_op_orders",
                 "blood_loss_ml"],
    "additionalProperties": False,
}


def build_opnote_case(s, points):
    """De-identified: no name, UHID, phone or staff names."""
    p = s.patient
    return {"procedure": _scrub(s.procedure, p), "side": s.side, "anaesthesia": s.anaesthesia, "priority": s.priority,
            "age_years": p.age, "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"),
            "pre_op_diagnosis": _scrub(s.pre_op_diagnosis, p),
            "duration_minutes": int((s.ended_at - s.started_at).total_seconds() // 60) if s.started_at and s.ended_at else None,
            "surgeon_points": _scrub(points, p)[:3000]}


def draft_opnote(case):
    """Returns (status, data, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": OPNOTE_SCHEMA}}, system=OPNOTE_SYSTEM,
            messages=[{"role": "user", "content": "De-identified operation (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}])
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to draft this note. Please write it yourself."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        return "ok", json.loads(text), request_id, ""
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."


PREAUTH_SYSTEM = """You write the medical justification for a cashless pre-authorisation request to an Indian health insurer / TPA.
You get a de-identified summary of the patient's record. Write 120-220 words, formal and factual, covering: presenting
complaints and duration, relevant examination findings and vitals, key investigation results, the diagnosis (with ICD-10
codes if given), why admission / the planned procedure is medically necessary now, the treatment plan and expected length of
stay. Use ONLY facts in the summary - never invent results or findings. If an important fact is missing, write
[please add: ...] in its place. No patient name or identifiers. Plain text, no headings."""

CLAIM_SYSTEM = """You review an Indian health insurance / TPA claim BEFORE it is submitted, to prevent queries and rejections.
You get a de-identified summary: insurer type, policy / pre-authorisation status and amounts, ICD-10 codes, procedure,
length of stay, bill lines by department, uploaded document types, the insurer's required document list, and the hospital's
automatic check results. Find: missing or mismatched documents; amounts above the approved limit; diagnosis-procedure
mismatch; length of stay not justified; items insurers commonly do not pay (consumables, registration, attendant charges,
non-medical items) that should be collected from the patient; dates or details that commonly cause queries.
Be specific and practical. Do not repeat what is fine. ready_to_submit is true only if nothing serious is open."""

CLAIM_SCHEMA = {
    "type": "object",
    "properties": {
        "ready_to_submit": {"type": "boolean"},
        "missing_documents": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "object", "properties": {
            "issue": {"type": "string"}, "severity": {"type": "string", "enum": ["high", "medium", "low"]}, "fix": {"type": "string"}},
            "required": ["issue", "severity", "fix"], "additionalProperties": False}},
        "likely_non_payable": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["ready_to_submit", "missing_documents", "risks", "likely_non_payable"],
    "additionalProperties": False,
}


def _bill_clinical(bill):
    from .icd import for_admission, for_visit
    from .models import Visit as V
    p = bill.patient
    coded = for_admission(bill.admission) if bill.admission else for_visit(bill.visit) if bill.visit else []
    visits = V.query.filter_by(admission_id=bill.admission_id).order_by(V.started_at).all() if bill.admission_id else ([bill.visit] if bill.visit else [])
    c = {"setting": "inpatient" if bill.admission_id else "outpatient", "age_years": p.age,
         "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"),
         "icd10": [f"{d.code} {d.title}" for d in coded],
         "notes": [{"complaints": _scrub(v.complaints, p), "diagnosis": _scrub(v.diagnosis, p), "notes": _scrub(v.notes, p)[:600],
                    "vitals": {k: getattr(v, k) for k in ("temp", "bp", "pulse", "spo2") if getattr(v, k)}}
                   for v in visits if v.complaints != "Inpatient medication orders"][:8],
         "results": [{"test": o.test.name, "result": _scrub(o.result, p)[:150], "flag": o.flag or "Normal"}
                     for v in visits for o in LabOrder.query.filter_by(visit_id=v.id, status="reported")][:20]}
    if bill.admission:
        a = bill.admission
        c["admission_reason"] = _scrub(a.reason, p)
        c["final_diagnosis"] = _scrub(a.final_diagnosis, p)[:500]
        c["length_of_stay_days"] = ((a.discharged_at or now_()).date() - a.admitted_at.date()).days + 1
    return c


def build_preauth_case(bill, pa):
    c = _bill_clinical(bill)
    c.update({"request_type": pa.kind, "planned_procedure": _scrub(pa.procedure, bill.patient), "requested_amount": float(pa.requested_amount),
              "payer_type": bill.payer.type if bill.payer else ""})
    return c


def draft_preauth(case):
    """Returns (status, text, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=8000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium"}, system=PREAUTH_SYSTEM,
            messages=[{"role": "user", "content": "De-identified record (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True)}])
    except anthropic.AuthenticationError:
        return "error", "", "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", "", "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", "", "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", "", "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", "", request_id, "The AI declined to draft this justification."
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    return ("ok", text, request_id, "") if text else ("error", "", request_id, "The AI gave an empty answer. Try again.")


def build_claim_case(bill, checks, docs, preauths):
    c = _bill_clinical(bill)
    by_source = {}
    for i in bill.items:
        by_source[i.source] = by_source.get(i.source, 0) + float(i.amount)
    c.update({"payer_type": bill.payer.type, "preauth_required": bool(bill.payer.preauth_required),
              "required_documents": [x.strip() for x in (bill.payer.documents or "").replace(";", ",").split(",") if x.strip()],
              "uploaded_document_types": sorted({d.doc_type for d in docs}),
              "preauths": [{"type": p.kind, "status": p.status, "requested": float(p.requested_amount),
                            "approved": float(p.approved_amount) if p.approved_amount else None} for p in preauths],
              "package": {"name": bill.package.name, "rate": float(bill.package.rate), "los_days": bill.package.los_days} if bill.package else None,
              "bill_total": float(bill.total), "bill_by_department": {k: round(v, 2) for k, v in by_source.items()},
              "bill_lines": [_scrub(i.description, bill.patient)[:100] for i in bill.items if i.amount > 0][:60],
              "automatic_checks": [x["text"] for x in checks], "bill_finalised": bool(bill.finalised_at)})
    return c


def check_claim(case):
    """Returns (status, data, request_id, error)."""
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": CLAIM_SCHEMA}}, system=CLAIM_SYSTEM,
            messages=[{"role": "user", "content": "De-identified claim (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True, default=str)}])
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to check this claim."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        return "ok", json.loads(text), request_id, ""
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."


DISCHARGE_SYSTEM = """You draft the discharge summary for a doctor in a hospital in India, from the de-identified inpatient chart.
Write in standard clinical style, concise. Rules:
- Use ONLY facts in the chart. Never invent results, procedures, doses or events. If something important is missing,
  write [please add: ...].
- final_diagnosis: the diagnoses made (with ICD-10 codes if given), main one first.
- hospital_course: a short paragraph per problem - presentation, key findings and results, treatment and response,
  procedures (from the operation notes), complications. Mention trends (e.g. platelets 45,000 -> 1,20,000).
- discharge_meds: one medicine per line with dose, route, frequency and duration, from the ACTIVE medicine orders only.
- discharge_advice: diet, activity, wound care, warning signs to return for.
- follow_up: when and where, and which reports to bring.
- discharge_condition: a few words from the latest vitals and notes."""

DISCHARGE_SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("final_diagnosis", "hospital_course", "discharge_condition", "discharge_meds",
                                                     "discharge_advice", "follow_up")},
    "required": ["final_diagnosis", "hospital_course", "discharge_condition", "discharge_meds", "discharge_advice", "follow_up"],
    "additionalProperties": False,
}

HANDOVER_SYSTEM = """You draft a nursing shift handover in SBAR format for a nurse in a hospital in India, from the
de-identified chart of the last shift. Rules:
- Use ONLY facts in the chart. Never invent observations, doses or events.
- situation: one or two lines - who (age, sex, day of stay), why admitted, current state, latest NEWS2.
- background: diagnosis, key history, allergies, relevant procedures.
- assessment: vitals trend, doses given / held / refused / due, intake-output, abnormal or pending results, nursing concerns.
- recommendation: what the next shift must do and watch, with times (doses due, tests to send, when to call the doctor).
Short bullet-style sentences. Flag anything urgent first with "URGENT:"."""

HANDOVER_SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("situation", "background", "assessment", "recommendation")},
    "required": ["situation", "background", "assessment", "recommendation"],
    "additionalProperties": False,
}


def _ipd_chart(a, hours=None):
    """De-identified inpatient chart (optionally only the last `hours`)."""
    from datetime import timedelta
    from .icd import for_admission
    from .models import MedAdministration, NursingNote, Surgery, Visit as V
    p = a.patient
    since = now_() - timedelta(hours=hours) if hours else a.admitted_at
    meds = MedicationOrder.query.filter_by(admission_id=a.id).order_by(MedicationOrder.start_at).all()
    vit = VitalSign.query.filter(VitalSign.admission_id == a.id, VitalSign.taken_at >= since).order_by(VitalSign.taken_at).all()
    doses = (MedAdministration.query.join(MedicationOrder).filter(MedicationOrder.admission_id == a.id, MedAdministration.given_at >= since)
             .order_by(MedAdministration.given_at).all())
    rounds = V.query.filter(V.admission_id == a.id, V.started_at >= since).order_by(V.started_at).all()
    names = {o.id: f"{o.item.label} {o.dose} {o.route}" for o in meds}
    labs = (LabOrder.query.join(V, LabOrder.visit_id == V.id).filter(V.admission_id == a.id).order_by(LabOrder.id).all())
    case = {
        "age_years": p.age, "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"), "allergies": p.allergies or "none recorded",
        "admission_reason": _scrub(a.reason, p), "day_of_stay": (now_().date() - a.admitted_at.date()).days + 1,
        "icd10": [f"{d.code} {d.title}" for d in for_admission(a)],
        "doctor_rounds": [{"hours_ago": round((now_() - v.started_at).total_seconds() / 3600, 1), "diagnosis": _scrub(v.diagnosis, p),
                           "notes": _scrub(v.notes, p)[:600]} for v in rounds if v.complaints != "Inpatient medication orders"][-15:],
        "vitals": [{"hours_ago": round((now_() - x.taken_at).total_seconds() / 3600, 1), "temp_f": float(x.temp) if x.temp is not None else None,
                    "pulse": x.pulse, "bp": f"{x.bp_sys}/{x.bp_dia}" if x.bp_sys else None, "rr": x.rr, "spo2": x.spo2,
                    "on_oxygen": x.on_oxygen, "avpu": x.avpu, "sugar": x.sugar, "intake_ml": x.intake_ml, "output_ml": x.output_ml,
                    "news2": x.news2} for x in vit][-24:],
        "medicine_orders": [{"medicine": o.item.label, "dose": o.dose, "route": o.route, "frequency": o.frequency, "status": o.status,
                             "instructions": _scrub(o.instructions, p)} for o in meds],
        "doses": [{"medicine": names.get(d.order_id, ""), "status": d.status,
                   "hours_ago": round((now_() - d.given_at).total_seconds() / 3600, 1), "note": _scrub(d.note, p)} for d in doses][-40:],
        "results": [{"test": o.test.name, "status": o.status, "result": _scrub(o.result, p)[:200], "flag": o.flag or "",
                     "unit": o.test.unit} for o in labs][-30:],
        "nursing_notes": [_scrub(n.note, p)[:500] for n in NursingNote.query.filter(NursingNote.admission_id == a.id,
                                                                                    NursingNote.written_at >= since).order_by(NursingNote.id)][-15:],
        "operations": [{"procedure": _scrub(s.procedure, p), "findings": _scrub(s.findings, p)[:400], "post_op_orders": _scrub(s.post_op_orders, p)[:400],
                        "complications": s.complications} for s in Surgery.query.filter_by(admission_id=a.id, status="completed")],
    }
    return case


def build_discharge_case(a):
    return _ipd_chart(a)


def build_handover_case(a, hours=12):
    c = _ipd_chart(a, hours=hours)
    c["handover_window_hours"] = hours
    return c


def _json_call(system, schema, case, effort="medium"):
    import anthropic
    try:
        response = _client().beta.messages.create(
            model=current_model(), max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}}, system=system,
            messages=[{"role": "user", "content": "De-identified chart (JSON):\n" + json.dumps(case, ensure_ascii=False, sort_keys=True, default=str)}])
    except anthropic.AuthenticationError:
        return "error", None, "", "The AI API key is not valid. Ask the admin to check ANTHROPIC_API_KEY."
    except anthropic.RateLimitError:
        return "error", None, "", "The AI service is busy. Try again in a minute."
    except anthropic.APIConnectionError:
        return "error", None, "", "Could not reach the AI service. Check the internet connection."
    except anthropic.APIStatusError as e:
        return "error", None, "", f"AI service error ({e.status_code}). Try again later."
    request_id = getattr(response, "_request_id", "") or ""
    if response.stop_reason == "refusal":
        return "refused", None, request_id, "The AI declined to draft this. Please write it yourself."
    if response.stop_reason == "max_tokens":
        return "error", None, request_id, "The AI answer was cut off. Try again."
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    try:
        return "ok", json.loads(text), request_id, ""
    except (json.JSONDecodeError, TypeError):
        return "error", None, request_id, "The AI answer could not be read. Try again."


def draft_discharge(case):
    return _json_call(DISCHARGE_SYSTEM, DISCHARGE_SCHEMA, case, effort="high")


def draft_handover(case):
    return _json_call(HANDOVER_SYSTEM, HANDOVER_SCHEMA, case)


def handover_text(data):
    return "\n".join(f"{k[0].upper()} - {k.title()}: {data.get(k, '').strip()}" for k in ("situation", "background", "assessment", "recommendation"))


def view_suggestions(consult, patient):
    """Turn a stored answer into what the doctor sees: tests and medicines matched to hospital items, with safety warnings."""
    if not consult or consult.status != "ok" or not consult.output_json:
        return None
    data = json.loads(consult.output_json)
    tests, unmatched = [], []
    for t in data.get("suggested_tests", []):
        lt = LabTest.query.filter_by(code=t.get("test_code", ""), active=True).first()
        if lt:
            tests.append({"test": lt, "reason": t.get("reason", "")})
        else:
            unmatched.append(t.get("test_code", ""))
    meds = []
    for m in data.get("suggested_medicines", []):
        item = _match_item(m.get("generic_name", ""), m.get("strength", ""))
        warnings = check_medicine(patient, item) if item else []
        meds.append({**m, "item": item, "warnings": warnings})
    return {**data, "tests": tests, "medicines": meds, "unmatched_tests": unmatched}


def _match_item(generic, strength):
    generic = (generic or "").strip()
    if not generic:
        return None
    cands = Item.query.filter(Item.active.is_(True), Item.generic.ilike(f"%{generic}%")).all()
    if not cands:
        return None
    norm = lambda s: re.sub(r"\s+", "", (s or "").lower())  # noqa: E731
    exact = [i for i in cands if norm(i.strength) == norm(strength)]
    return (exact or cands)[0]


# --------------------------------------------------------------------------- patient-friendly explanation
LANG_NAMES = {"en": "simple English", "hi": "simple Hindi (Devanagari script)", "ur": "simple Urdu (Urdu script)"}

EXPLAIN_SYSTEM = """You help a doctor in a hospital in India explain a visit to the PATIENT (or family) in plain words.
You get a de-identified record: the doctor's diagnosis, the medicines prescribed (with dose, how often, how many days),
the doctor's advice, and any signed-off lab results. Write in the language asked for, for someone with no medical
training: short sentences, everyday words, no jargon (if a medical word is needed, explain it).
Strict rules:
- Explain ONLY what the doctor wrote. Never add a new diagnosis, medicine, test, dose change or treatment.
- Copy doses, timings and durations exactly as given; never change or round them.
- Lab results: say in plain words whether each is normal or not, as the lab flag says; do not interpret beyond that.
- Warning signs: only general, well-accepted danger signs for the stated diagnosis that mean "come back / go to emergency".
- Do not mention any name or identifying detail. Be warm and calm; do not frighten."""

EXPLAIN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["about_illness", "medicines", "tests", "advice", "warning_signs", "follow_up"],
    "properties": {
        "about_illness": {"type": "string"},
        "medicines": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                 "required": ["medicine", "how_to_take", "why"],
                                                 "properties": {"medicine": {"type": "string"}, "how_to_take": {"type": "string"},
                                                                "why": {"type": "string"}}}},
        "tests": {"type": "string"},
        "advice": {"type": "string"},
        "warning_signs": {"type": "array", "items": {"type": "string"}},
        "follow_up": {"type": "string"},
    },
}


def build_explain_case(visit):
    """De-identified visit record for the patient explanation: no name, UHID, phone, address, ABHA or staff names."""
    p = visit.patient
    rx = Prescription.query.filter(Prescription.visit_id == visit.id, Prescription.status != "cancelled").all()
    labs = LabOrder.query.filter_by(visit_id=visit.id, status="reported").all()
    return {
        "age_years": p.age, "sex": {"F": "female", "M": "male"}.get(p.gender, "not recorded"),
        "diagnosis": _scrub(visit.diagnosis, p), "complaints": _scrub(visit.complaints, p),
        "doctor_advice": _scrub(visit.notes, p),
        "medicines": [{"name": f"{r.item.generic} {r.item.strength or ''}".strip(), "form": r.item.form or "",
                       "dose": r.dose or "", "frequency": r.frequency or "", "days": r.days, "instructions": _scrub(getattr(r, "instructions", "") or "", p)}
                      for r in rx],
        "lab_results": [{"test": o.test.name, "result": _scrub(o.result, p)[:200], "unit": o.test.unit,
                         "normal_range": o.test.normal_range, "flag": o.flag or "Normal"} for o in labs],
    }


def explain_for_patient(case, lang="en"):
    """Returns (status, data, request_id, error)."""
    system = EXPLAIN_SYSTEM + f"\nWrite every text value in {LANG_NAMES.get(lang, LANG_NAMES['en'])}."
    return _json_call(system, EXPLAIN_SCHEMA, case)


def explain_text(data):
    """The AI answer as editable plain text (the doctor corrects it before printing)."""
    lines = [data.get("about_illness", "").strip(), ""]
    for m in data.get("medicines", []):
        lines.append(f"• {m.get('medicine', '')}: {m.get('how_to_take', '')} {('- ' + m['why']) if m.get('why') else ''}".strip())
    for key in ("tests", "advice"):
        if data.get(key, "").strip():
            lines += ["", data[key].strip()]
    if data.get("warning_signs"):
        lines.append("")
        lines += [f"⚠ {w}" for w in data["warning_signs"]]
    if data.get("follow_up", "").strip():
        lines += ["", data["follow_up"].strip()]
    return "\n".join(lines).strip()


# --------------------------------------------------------------------------- tidy a dictated / rough note
TIDY_SYSTEM = """You tidy a rough clinical note that a doctor or nurse in an Indian hospital typed or dictated
(it may mix English, Hindi or Urdu words and have speech-recognition mistakes).
Rewrite it as a clear, concise clinical note in English, keeping EVERY fact exactly: findings, numbers, doses, times.
Never add findings, diagnoses, doses or advice that are not in the text. If a word is unclear, keep it in [square brackets]
rather than guess. Use short lines; for an OPD note use the headings the text supports (Complaints, Findings, Plan).
Put anything you were unsure about in 'unclear'. Do not include any name or identifying detail."""

TIDY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["note", "unclear"],
               "properties": {"note": {"type": "string"}, "unclear": {"type": "array", "items": {"type": "string"}}}}


def tidy_note(text, patient=None):
    """Returns (status, data, request_id, error). Identifiers are removed before sending."""
    clean = scrub_identifiers(_scrub(text, patient) if patient else text)
    return _json_call(TIDY_SYSTEM, TIDY_SCHEMA, {"rough_note": clean}, effort="low")


# --------------------------------------------------------------------------- website feedback / enquiry themes
FEEDBACK_SYSTEM = """You help the management of a hospital in India understand messages sent through its website
contact form. You get the messages (names and phone numbers already removed). Group them into themes
(e.g. appointment difficulty, billing questions, praise, complaints about waiting, requests for a specialty),
count each theme, quote one short example per theme, and suggest practical actions for the management.
Flag anything that sounds urgent or like a serious complaint. Do not guess who wrote a message."""

FEEDBACK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["themes", "urgent", "actions", "summary"],
    "properties": {
        "summary": {"type": "string"},
        "themes": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                              "required": ["theme", "count", "example"],
                                              "properties": {"theme": {"type": "string"}, "count": {"type": "integer"},
                                                             "example": {"type": "string"}}}},
        "urgent": {"type": "array", "items": {"type": "string"}},
        "actions": {"type": "array", "items": {"type": "string"}},
    },
}


def build_feedback_case(days=30):
    from datetime import timedelta
    from .models import Enquiry, now as _now
    rows = Enquiry.query.filter(Enquiry.created_at >= _now() - timedelta(days=days)).order_by(Enquiry.id).limit(300).all()
    msgs = []
    for e in rows:
        text = e.message or ""
        for part in [e.name, *(e.name or "").split(), e.mobile]:
            if part and len(part) > 2:
                text = re.sub(re.escape(part), "[name]", text, flags=re.IGNORECASE)
        msgs.append(scrub_identifiers(text)[:600])
    return {"period_days": days, "message_count": len(msgs), "messages": msgs}


def summarise_feedback(case):
    return _json_call(FEEDBACK_SYSTEM, FEEDBACK_SCHEMA, case)
