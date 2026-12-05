"""Fictional data for a separate TRAINING copy of the system (never the live database)."""
from datetime import date, timedelta

from .extensions import db
from .models import Bed, Department, Item, LabTest, Patient, Payer, Service, Setting, Supplier, User

PASSWORD = "Training2026"


def load():
    if Patient.query.first() or User.query.filter(User.role != "admin").first():
        raise RuntimeError("This database already has data. Training data can only be loaded into an empty database.")
    if not Setting.get("hospital_name"):
        Setting.put("hospital_name", "Training Hospital (fictional)")
    depts = {}
    for code, name in [("GM", "General Medicine"), ("PED", "Paediatrics"), ("ORTH", "Orthopaedics"), ("GYN", "Obstetrics & Gynaecology")]:
        d = Department(code=code, name=name)
        db.session.add(d)
        depts[code] = d
    db.session.flush()
    staff = [("reception", "Meena (Reception)", "reception", None, 0), ("drrao", "Dr. A. Rao", "doctor", "GM", 500),
             ("drsharma", "Dr. P. Sharma", "doctor", "PED", 600), ("nurse", "Sister Anita", "nurse", None, 0),
             ("lab", "Ravi (Lab)", "lab", None, 0), ("pharmacy", "Kiran (Pharmacy)", "pharmacy", None, 0),
             ("billing", "Farah (Billing)", "billing", None, 0), ("manager", "D. Mehta (Management)", "management", None, 0)]
    for u, n, r, dcode, fee in staff:
        user = User(username=u, name=n, role=r, department_id=depts[dcode].id if dcode else None, consult_fee=fee, must_change_password=False)
        user.set_password(PASSWORD)
        db.session.add(user)
    for t in [("CBC", "Complete blood count", "Lab", "EDTA blood", "", "see report", 350), ("FBS", "Fasting blood sugar", "Lab", "Fluoride plasma", "mg/dL", "70-100", 120),
              ("CRP", "C-reactive protein", "Lab", "Serum", "mg/L", "0-6", 450), ("CXR", "Chest X-ray PA view", "Radiology", "X-ray", "", "", 600)]:
        db.session.add(LabTest(code=t[0], name=t[1], category=t[2], sample=t[3], unit=t[4], normal_range=t[5], price=t[6]))
    for it in [("PH001", "Paracetamol", "500 mg", "Tablet", 2, 800, 200), ("PH002", "Amoxicillin", "500 mg", "Capsule", 6.5, 300, 100),
               ("PH003", "Cetirizine", "10 mg", "Tablet", 1.5, 500, 100), ("PH004", "ORS sachet", "21 g", "Sachet", 20, 40, 50)]:
        db.session.add(Item(code=it[0], generic=it[1], strength=it[2], form=it[3], price=it[4], stock=it[5], reorder_level=it[6], gst_rate=12))
    for i in range(1, 7):
        db.session.add(Bed(ward="General Ward A", bed_no=f"GA-{i:02d}", bed_class="General", daily_rate=1500))
    db.session.add(Bed(ward="ICU", bed_no="ICU-01", bed_class="ICU", daily_rate=12000))
    db.session.add(Service(code="SRV-DRESS", name="Wound dressing", price=300))
    db.session.add(Service(code="SRV-ECG", name="ECG", price=250))
    db.session.add(Payer(code="PAY-001", name="Demo Health Insurance (fictional)", type="Insurer"))
    db.session.add(Supplier(code="SUP-001", name="Demo Pharma Distributors (fictional)"))
    for i, (n, g, allergy) in enumerate([("Priya S.", "F", ""), ("Rahul K.", "M", "Penicillin"), ("Anjali M.", "F", ""), ("Imran R.", "M", "")]):
        p = Patient(name=n, gender=g, phone=f"90000000{i:02d}", dob=date.today() - timedelta(days=365 * (25 + 7 * i)),
                    allergies=allergy, consent_given=True)
        db.session.add(p)
        db.session.flush()
        p.uhid = f"UH{p.id:07d}"
    db.session.commit()
