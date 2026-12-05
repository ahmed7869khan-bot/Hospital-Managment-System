"""Diagnosis codes (ICD-10).

The hospital should import the full official list it is licensed to use (WHO ICD-10, or the version required by
its insurers / government schemes): Master data > ICD-10 codes > Import (CSV or Excel with columns code, title, chapter).
SAMPLE below is a short starter list of common conditions, for training and until the full list is imported.
"""
import csv
import io
import re

from flask import g

from .extensions import db
from .models import Diagnosis, IcdCode

SAMPLE = [  # (code, title, chapter) - common OPD / IPD conditions; verify against the official list
    ("A01.0", "Typhoid fever", "Infectious diseases"), ("A09", "Infectious gastroenteritis and colitis, unspecified", "Infectious diseases"),
    ("A15.0", "Tuberculosis of lung", "Infectious diseases"), ("A90", "Dengue fever [classical dengue]", "Infectious diseases"),
    ("A91", "Dengue haemorrhagic fever", "Infectious diseases"), ("A92.0", "Chikungunya virus disease", "Infectious diseases"),
    ("B01.9", "Varicella without complication", "Infectious diseases"), ("B15.9", "Hepatitis A without hepatic coma", "Infectious diseases"),
    ("B34.9", "Viral infection, unspecified", "Infectious diseases"), ("B50.9", "Plasmodium falciparum malaria, unspecified", "Infectious diseases"),
    ("B51.9", "Plasmodium vivax malaria without complication", "Infectious diseases"), ("B54", "Unspecified malaria", "Infectious diseases"),
    ("B82.9", "Intestinal parasitism, unspecified", "Infectious diseases"), ("B86", "Scabies", "Infectious diseases"),
    ("D50.9", "Iron deficiency anaemia, unspecified", "Blood"), ("D64.9", "Anaemia, unspecified", "Blood"),
    ("D69.6", "Thrombocytopenia, unspecified", "Blood"),
    ("E03.9", "Hypothyroidism, unspecified", "Endocrine"), ("E05.9", "Thyrotoxicosis, unspecified", "Endocrine"),
    ("E10.9", "Type 1 diabetes mellitus without complications", "Endocrine"), ("E11.9", "Type 2 diabetes mellitus without complications", "Endocrine"),
    ("E11.65", "Type 2 diabetes mellitus with hyperglycaemia", "Endocrine"), ("E16.2", "Hypoglycaemia, unspecified", "Endocrine"),
    ("E55.9", "Vitamin D deficiency, unspecified", "Endocrine"), ("E78.5", "Hyperlipidaemia, unspecified", "Endocrine"),
    ("E86", "Volume depletion (dehydration)", "Endocrine"), ("E87.1", "Hypo-osmolality and hyponatraemia", "Endocrine"),
    ("E87.6", "Hypokalaemia", "Endocrine"),
    ("F10.2", "Alcohol dependence syndrome", "Mental"), ("F32.9", "Depressive episode, unspecified", "Mental"),
    ("F41.9", "Anxiety disorder, unspecified", "Mental"), ("G40.9", "Epilepsy, unspecified", "Nervous system"),
    ("G43.9", "Migraine, unspecified", "Nervous system"), ("G44.2", "Tension-type headache", "Nervous system"),
    ("H10.9", "Conjunctivitis, unspecified", "Eye"), ("H25.9", "Senile cataract, unspecified", "Eye"), ("H52.1", "Myopia", "Eye"),
    ("H66.9", "Otitis media, unspecified", "Ear"), ("H61.2", "Impacted cerumen", "Ear"),
    ("I10", "Essential (primary) hypertension", "Circulatory"), ("I20.9", "Angina pectoris, unspecified", "Circulatory"),
    ("I21.9", "Acute myocardial infarction, unspecified", "Circulatory"), ("I50.9", "Heart failure, unspecified", "Circulatory"),
    ("I48.9", "Atrial fibrillation and atrial flutter, unspecified", "Circulatory"), ("I63.9", "Cerebral infarction, unspecified", "Circulatory"),
    ("I64", "Stroke, not specified as haemorrhage or infarction", "Circulatory"), ("I83.9", "Varicose veins of lower extremities", "Circulatory"),
    ("I84.9", "Haemorrhoids, unspecified", "Circulatory"),
    ("J00", "Acute nasopharyngitis [common cold]", "Respiratory"), ("J02.9", "Acute pharyngitis, unspecified", "Respiratory"),
    ("J03.9", "Acute tonsillitis, unspecified", "Respiratory"), ("J06.9", "Acute upper respiratory infection, unspecified", "Respiratory"),
    ("J11.1", "Influenza with other respiratory manifestations, virus not identified", "Respiratory"),
    ("J18.9", "Pneumonia, unspecified", "Respiratory"), ("J20.9", "Acute bronchitis, unspecified", "Respiratory"),
    ("J32.9", "Chronic sinusitis, unspecified", "Respiratory"), ("J44.1", "Chronic obstructive pulmonary disease with acute exacerbation", "Respiratory"),
    ("J45.9", "Asthma, unspecified", "Respiratory"),
    ("K02.9", "Dental caries, unspecified", "Digestive"), ("K21.9", "Gastro-oesophageal reflux disease without oesophagitis", "Digestive"),
    ("K29.7", "Gastritis, unspecified", "Digestive"), ("K30", "Dyspepsia", "Digestive"), ("K35.8", "Acute appendicitis, other and unspecified", "Digestive"),
    ("K40.9", "Unilateral or unspecified inguinal hernia, without obstruction or gangrene", "Digestive"),
    ("K59.0", "Constipation", "Digestive"), ("K76.0", "Fatty (change of) liver, not elsewhere classified", "Digestive"),
    ("K80.2", "Calculus of gallbladder without cholecystitis", "Digestive"),
    ("L02.9", "Cutaneous abscess, furuncle and carbuncle, unspecified", "Skin"), ("L03.9", "Cellulitis, unspecified", "Skin"),
    ("L30.9", "Dermatitis, unspecified", "Skin"), ("L50.9", "Urticaria, unspecified", "Skin"), ("B35.4", "Tinea corporis", "Skin"),
    ("M17.9", "Gonarthrosis (osteoarthritis of knee), unspecified", "Musculoskeletal"), ("M54.5", "Low back pain", "Musculoskeletal"),
    ("M54.2", "Cervicalgia", "Musculoskeletal"), ("M79.1", "Myalgia", "Musculoskeletal"), ("M10.9", "Gout, unspecified", "Musculoskeletal"),
    ("N18.9", "Chronic kidney disease, unspecified", "Genitourinary"), ("N20.0", "Calculus of kidney", "Genitourinary"),
    ("N39.0", "Urinary tract infection, site not specified", "Genitourinary"), ("N40", "Hyperplasia of prostate", "Genitourinary"),
    ("N92.6", "Irregular menstruation, unspecified", "Genitourinary"), ("E28.2", "Polycystic ovarian syndrome", "Endocrine"),
    ("O80", "Single spontaneous delivery", "Pregnancy"), ("O82", "Single delivery by caesarean section", "Pregnancy"),
    ("O21.0", "Mild hyperemesis gravidarum", "Pregnancy"), ("O24.4", "Diabetes mellitus arising in pregnancy", "Pregnancy"),
    ("O13", "Gestational hypertension", "Pregnancy"), ("Z34.9", "Supervision of normal pregnancy, unspecified", "Factors"),
    ("P59.9", "Neonatal jaundice, unspecified", "Perinatal"),
    ("R05", "Cough", "Symptoms"), ("R10.4", "Other and unspecified abdominal pain", "Symptoms"), ("R50.9", "Fever, unspecified", "Symptoms"),
    ("R51", "Headache", "Symptoms"), ("R11", "Nausea and vomiting", "Symptoms"), ("R42", "Dizziness and giddiness", "Symptoms"),
    ("R07.4", "Chest pain, unspecified", "Symptoms"), ("R06.0", "Dyspnoea", "Symptoms"),
    ("S52.5", "Fracture of lower end of radius", "Injury"), ("S82.2", "Fracture of shaft of tibia", "Injury"),
    ("S93.4", "Sprain and strain of ankle", "Injury"), ("S06.0", "Concussion", "Injury"), ("T14.1", "Open wound of unspecified body region", "Injury"),
    ("T63.0", "Toxic effect of snake venom", "Injury"), ("T60.0", "Toxic effect of organophosphate insecticides", "Injury"),
    ("W54", "Bitten or struck by dog", "External causes"),
    ("Z00.0", "General medical examination", "Factors"), ("Z23", "Need for immunization against single bacterial diseases", "Factors"),
    ("Z09", "Follow-up examination after treatment", "Factors"),
]

CODE_RE = re.compile(r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")


def load_sample():
    added = 0
    for code, title, chapter in SAMPLE:
        if IcdCode.query.filter_by(code=code).first() is None:
            db.session.add(IcdCode(code=code, title=title, chapter=chapter, active=True))
            added += 1
    db.session.commit()
    return added


def _rows_from_upload(filename, data):
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        rows = [[("" if c is None else str(c)).strip() for c in r] for r in ws.iter_rows(values_only=True)]
    else:
        text = data.decode("utf-8-sig", errors="replace")
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text))]
    rows = [r for r in rows if any(r)]
    if rows and rows[0] and rows[0][0].lower() in ("code", "icd", "icd code", "icd-10"):
        rows = rows[1:]
    return rows


def import_codes(filename, data, dry_run=False):
    """Add new codes and update titles. Returns (added, updated, errors[list])."""
    added = updated = 0
    errors = []
    seen = set()
    for n, r in enumerate(_rows_from_upload(filename, data), start=1):
        code = (r[0] if r else "").upper().replace(" ", "")
        title = r[1] if len(r) > 1 else ""
        chapter = r[2] if len(r) > 2 else ""
        if not CODE_RE.match(code) or not title:
            if len(errors) < 20:
                errors.append(f"Row {n}: '{code}' / '{title[:40]}' is not a valid code and title")
            continue
        if code in seen:
            continue
        seen.add(code)
        row = IcdCode.query.filter_by(code=code).first()
        if row is None:
            if not dry_run:
                db.session.add(IcdCode(code=code, title=title[:255], chapter=chapter[:120], active=True))
            added += 1
        elif row.title != title[:255] or (chapter and row.chapter != chapter[:120]):
            if not dry_run:
                row.title, row.chapter = title[:255], chapter[:120] or row.chapter
            updated += 1
    if not dry_run:
        db.session.commit()
    return added, updated, errors


def search(q, limit=20):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    base = IcdCode.query.filter(IcdCode.active.is_(True))
    by_code = base.filter(IcdCode.code.ilike(q.replace(" ", "") + "%")).order_by(IcdCode.code).limit(limit).all()
    words = [w for w in re.split(r"\s+", q) if len(w) > 1][:4]
    by_title = base
    for w in words:
        by_title = by_title.filter(IcdCode.title.ilike(f"%{w}%"))
    by_title = by_title.order_by(db.func.length(IcdCode.title)).limit(limit).all() if words else []
    out, seen = [], set()
    for x in by_code + by_title:
        if x.id not in seen:
            seen.add(x.id)
            out.append(x)
    return out[:limit]


def find(code):
    """Exact code, else its parent category (J06.9 -> J06), else None."""
    code = (code or "").upper().replace(" ", "")
    row = IcdCode.query.filter_by(code=code, active=True).first()
    if row is None and "." in code:
        row = IcdCode.query.filter_by(code=code.split(".")[0], active=True).first()
    return row


def add_diagnosis(patient_id, icd, visit=None, admission=None, via="doctor"):
    """Add a coded diagnosis (no duplicates). The first one becomes the primary diagnosis."""
    q = Diagnosis.query.filter_by(visit_id=visit.id) if visit else Diagnosis.query.filter_by(admission_id=admission.id)
    if q.filter_by(code=icd.code).first():
        return None
    d = Diagnosis(patient_id=patient_id, visit_id=visit.id if visit else None, admission_id=admission.id if admission else None,
                  icd_id=icd.id, code=icd.code, title=icd.title, is_primary=q.count() == 0, via=via, added_by=g.user.id)
    db.session.add(d)
    return d


def for_visit(visit):
    return Diagnosis.query.filter_by(visit_id=visit.id).order_by(Diagnosis.is_primary.desc(), Diagnosis.id).all()


def for_admission(admission):
    return Diagnosis.query.filter_by(admission_id=admission.id).order_by(Diagnosis.is_primary.desc(), Diagnosis.id).all()
