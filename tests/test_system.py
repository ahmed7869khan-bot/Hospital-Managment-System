"""Full system test: empty hospital -> setup -> Excel import -> one patient through every department.

Run from the hospital_app folder:   python tests/test_system.py
Uses a temporary database (built with the real migrations). Your live data is never touched.
"""
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp()

from flask_migrate import upgrade  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (Admission, AuditLog, Bed, Bill, Department, Item, LabOrder, LabTest, Patient,  # noqa: E402
                        Payer, Prescription, Service, User, Visit)

app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///" + os.path.join(TMP, "t.db").replace("\\", "/"),
                  "BACKUP_DIR": os.path.join(TMP, "backups"), "BRANDING_DIR": os.path.join(TMP, "branding"), "CLAIM_DOCS_DIR": os.path.join(TMP, "claims"), "TESTING": True})
with app.app_context():
    upgrade(directory=os.path.join(ROOT, "migrations"))

c = app.test_client()
passed = 0


def check(cond, msg):
    global passed
    if not cond:
        print("  FAILED -", msg)
        raise SystemExit(1)
    passed += 1
    print("  ok -", msg)


def csrf():
    with c.session_transaction() as s:
        return s.get("csrf", "")


def post(url, follow=True, **data):
    data["csrf"] = csrf()
    return c.post(url, data=data, follow_redirects=follow)


def q(fn):
    with app.app_context():
        return fn()


def login(username, password, new_password=None):
    post("/logout")
    c.get("/login")
    r = post("/login", follow=False, username=username, password=password)
    if r.status_code == 302 and "change-password" in r.headers.get("Location", ""):
        check(new_password is not None, f"{username} is asked to change the temporary password")
        r2 = post("/change-password", current=password, new=new_password, new2=new_password)
        check(b"Password changed" in r2.data, f"{username} sets their own password")
        return new_password
    return password


GOOD = "Hospital2026pw"

print("1. First-time setup")
r = c.get("/", follow_redirects=True)
check(b"First-time setup" in r.data, "an empty system opens the setup page")
r = post("/setup", hospital_name="Test Hospital", name="Admin One", username="admin", password="short", password2="short")
check(b"at least 10" in r.data, "weak admin password is refused")
r = post("/setup", hospital_name="Test Hospital", name="Admin One", username="admin", password="Secure2026pass", password2="Secure2026pass")
check(b"Setup complete" in r.data, "setup creates the hospital and the admin")
check(c.get("/setup", follow_redirects=True).request.path == "/login", "setup cannot be run a second time")
login("admin", "Secure2026pass")
check(c.get("/admin/masters").status_code == 200, "admin opens master data")

print("2. Import master data from the Excel template")
tpl = os.path.join(os.path.dirname(ROOT), "Hospital_300Bed_Master_Data_Templates.xlsx")
check(os.path.exists(tpl), "the Excel template exists")
wb = load_workbook(tpl)


def fill(sheet, rows):
    ws = wb[sheet]
    for i, row in enumerate(rows):
        for j, v in enumerate(row, start=1):
            ws.cell(row=4 + i, column=j, value=v)


fill("01 Departments", [["GM", "General Medicine"], ["ORTH", "Orthopaedics"]])
fill("02 Wards Beds", [["W1", "General Ward 1", "101", "W1-01", "General"], ["W1", "General Ward 1", "101", "W1-02", "General"],
                        ["ICU", "ICU", "1", "ICU-01", "ICU", "Y"]])
fill("03 Staff Users", [["D001", "Dr Test Doctor", "GM", "Consultant", "Doctor"], ["R001", "Rita Reception", "", "Front desk", "Reception"],
                        ["N001", "Nina Nurse", "", "Staff nurse", "Nurse"], ["L001", "Lal Lab", "", "Technician", "Lab"],
                        ["P001", "Pia Pharmacy", "", "Pharmacist", "Pharmacy"], ["B001", "Bob Billing", "", "Cashier", "Billing"],
                        ["M001", "Mona Manager", "", "Manager", "Management"], ["X001", "Bad Role", "", "", "Astronaut"]])
fill("05 Doctor Schedules", [["D001", "Dr Test Doctor", "GM", "Mon", "09:00", "13:00", 10, 600]])
fill("06 Services Tariff", [["SRV-ECG", "ECG", "GM", 250, 300, 350, 400, 0]])
fill("08 Lab Tests", [["CBC", "Complete blood count", "EDTA", "Analyser", "", "see report", "see report", "see report", 4, 350],
                      ["FBS", "Fasting blood sugar", "Plasma", "", "mg/dL", "70-100", "70-100", "60-100", 2, 120]])
fill("09 Radiology", [["CXR", "Chest X-ray PA", "X-ray", "Chest", "Remove metal", 2, 600]])
fill("10 Pharmacy Items", [["PH001", "Paracetamol", "Para", "500 mg", "Tablet", "30049099", 0.12, "None", "Strip", 200],
                           ["PH002", "Amoxicillin", "Amox", "500 mg", "Capsule", "30041010", 0.12, "H", "Strip", 50]])
fill("11 Opening Stock", [["PH001", "B1", "2027-12-31", 300, 1.2, 2, "Main"], ["PH001", "B2", "2028-06-30", 200, 1.2, 2, "Main"],
                          ["PH002", "A1", "2027-12-31", 20, 4, 6.5, "Main"], ["NOPE", "Z", "", 5, 1, 1, ""]])
fill("12 Suppliers", [["SUP-1", "Good Pharma", "29ABCDE1234F1Z5", "R K", "98", 30]])
fill("13 Payers", [["PAY-1", "Test Insurance Co", "Insurer", "Card 2026", "Y", "ID, policy"]])
filled = os.path.join(TMP, "filled.xlsx")
wb.save(filled)


def upload(dry):
    with open(filled, "rb") as fh:
        data = {"csrf": csrf(), "file": (fh, "filled.xlsx")}
        if dry:
            data["dry_run"] = "1"
        return c.post("/admin/import", data=data, content_type="multipart/form-data", follow_redirects=True)


r = upload(True)
check(b"nothing saved" in r.data and q(lambda: Department.query.count()) == 0, "check-only import saves nothing")
r = upload(False)
html = r.data.decode()
check("Import saved" in html, "real import runs")
check(q(lambda: Department.query.count()) == 2 and q(lambda: Bed.query.count()) == 3, "departments and beds imported")
check(q(lambda: LabTest.query.count()) == 3, "lab tests and radiology imported")
check(q(lambda: Item.query.filter_by(code="PH001").one().stock) == 500, "opening stock = total of both batches (300 + 200)")
check(q(lambda: Item.query.filter_by(code="PH001").one().gst_rate) == Decimal("12"), "GST 0.12 in Excel is read as 12%")
check("Astronaut" in html and "NOPE" in html, "rows with a bad role or unknown item are reported, not imported")
check(q(lambda: User.query.filter_by(username="d001").one().consult_fee) == Decimal("600"), "doctor fee imported")
temp = dict(re.findall(r"<td>([a-z]\d{3})</td><td>[^<]*</td><td>[a-z]+</td><td class=\"code\">([^<]+)</td>", html))
check(len(temp) == 7, "7 staff accounts created with one-time temporary passwords")
upload(False)
check(q(lambda: Department.query.count()) == 2 and q(lambda: User.query.count()) == 8, "importing the same file again does not duplicate")

print("3. Admin master data and users")
r = post("/admin/masters/services", code="SRV-ECG", name="Dup", price="1", gst_rate="0", active="1")
check(b"already exists" in r.data, "duplicate service code is refused")
r = post("/admin/masters/services", code="SRV-DRS", name="Wound dressing", price="300", gst_rate="0", active="1")
check(q(lambda: Service.query.count()) == 2, "admin adds a service")
r = post("/admin/masters/items", code="PH003", generic="Ibuprofen", price="-5", active="1")
check(b"cannot be negative" in r.data, "negative price is refused")

pw = {}
for u in temp:
    pw[u] = login(u, temp[u], GOOD)

print("4. Reception")
login("r001", pw["r001"])
r = post("/patients/new", name="Asha Test", phone="9811111111", gender="F", dob="1990-01-01", allergies="Penicillin")
check(b"consent" in r.data and q(lambda: Patient.query.count()) == 0, "registration without consent is refused")
r = post("/patients/new", name="Asha Test", phone="9811111111", gender="F", dob="2999-01-01", allergies="Penicillin", consent="1")
check(b"future" in r.data, "future date of birth is refused")
r = post("/patients/new", name="Asha Test", phone="9811111111", gender="F", dob="1990-01-01", allergies="Penicillin", consent="1")
pid = q(lambda: Patient.query.one().id)
check(q(lambda: Patient.query.one().uhid) == f"UH{pid:07d}", "patient registered with a UHID")
r = post("/patients/new", name="asha test", phone="9811111111", consent="1")
check(b"already exists" in r.data and q(lambda: Patient.query.count()) == 1, "possible duplicate patient is flagged")
doc_id = q(lambda: User.query.filter_by(username="d001").one().id)
r = post("/appointments/new", patient_id=pid, doctor_id=doc_id, date=(date.today() - timedelta(days=1)).isoformat(), time="10:00")
check(b"in the past" in r.data, "booking in the past is refused")
post("/appointments/new", patient_id=pid, doctor_id=doc_id, date=date.today().isoformat(), time="10:00", reason="Fever")
r = post("/appointments/new", patient_id=pid, doctor_id=doc_id, date=date.today().isoformat(), time="10:00")
check(b"already has an appointment" in r.data, "double booking is refused")
aid = q(lambda: __import__("hms.models", fromlist=["Appointment"]).Appointment.query.one().id)
post(f"/appointments/{aid}/checkin")
vid = q(lambda: Visit.query.one().id)
check(q(lambda: Bill.query.filter_by(visit_id=vid).one().total) == Decimal("600"), "check-in bills the doctor's fee")

print("5. Nurse, doctor, lab, pharmacy")
login("n001", pw["n001"])
post(f"/visits/{vid}/vitals", temp="101", bp="120/80")
check(q(lambda: db.session.get(Visit, vid).temp) == "101", "nurse records vitals")
login("d001", pw["d001"])
check(b"Asha Test" in c.get("/queue").data, "patient is in the doctor's queue")
check(b"Allergy: Penicillin" in c.get(f"/visits/{vid}").data, "doctor sees the allergy")
cbc, cxr = q(lambda: (LabTest.query.filter_by(code="CBC").one().id, LabTest.query.filter_by(code="CXR").one().id))
c.post(f"/visits/{vid}/lab", data={"csrf": csrf(), "test_id": [cbc, cxr]})
check(q(lambda: LabOrder.query.count()) == 2, "doctor orders a lab test and an X-ray")
amox, para = q(lambda: (Item.query.filter_by(code="PH002").one().id, Item.query.filter_by(code="PH001").one().id))
r = post(f"/visits/{vid}/rx", item_id=amox, qty="30", days="5", frequency="Three times a day", dose="1")
check(b"WARNING" in r.data, "amoxicillin for a penicillin allergy shows a warning")
post(f"/visits/{vid}/rx", item_id=para, qty="15", days="5", frequency="Three times a day", dose="1")
login("admin", "Secure2026pass")
lab_user = q(lambda: User.query.filter_by(username="l001").one())
post(f"/admin/users/{lab_user.id}", action="save", name=lab_user.name, role="lab", lab_signatory="1")
check(q(lambda: db.session.get(User, lab_user.id).lab_signatory), "admin marks the lab in-charge as a report signatory")
login("l001", pw["l001"])
o = q(lambda: LabOrder.query.order_by(LabOrder.id).first().id)
r = post(f"/lab/{o}/report", result="Normal")
check(b"Mark the sample collected" in r.data, "lab cannot report before the sample is collected")
for oid in q(lambda: [x.id for x in LabOrder.query.all()]):
    post(f"/lab/{oid}/collect")
    post(f"/lab/{oid}/report", result="Within limits", flag="", sign="1")
check(q(lambda: LabOrder.query.filter_by(status="reported").count()) == 2, "lab reports both orders")
login("p001", pw["p001"])
rx_amox, rx_para = q(lambda: (Prescription.query.filter_by(item_id=amox).one().id, Prescription.query.filter_by(item_id=para).one().id))
r = post(f"/pharmacy/{rx_amox}/dispense")
check(b"Not enough usable stock" in r.data and q(lambda: db.session.get(Item, amox).stock) == 20, "dispensing 30 with only 20 in stock is refused")
post(f"/pharmacy/{rx_amox}/cancel")
post(f"/pharmacy/{rx_para}/dispense")
check(q(lambda: db.session.get(Item, para).stock) == 485, "dispensing 15 paracetamol leaves 485")
login("d001", pw["d001"])
post(f"/visits/{vid}/close")
check(q(lambda: db.session.get(Visit, vid).status) == "closed", "doctor finishes the visit")

print("6. Billing")
login("b001", pw["b001"])
bill = q(lambda: Bill.query.filter_by(visit_id=vid).one().id)
check(q(lambda: db.session.get(Bill, bill).total) == Decimal("600") + 350 + 600 + 15 * 2, "bill = fee + CBC + X-ray + 15 tablets = 1580")
srv = q(lambda: Service.query.filter_by(code="SRV-ECG").one().id)
post(f"/billing/{bill}/charge", service_id=srv, qty="1")
total = q(lambda: db.session.get(Bill, bill).total)
check(total == Decimal("1830"), "billing adds an ECG charge (1830)")
r = post(f"/billing/{bill}/pay", amount=str(total + 1), mode="UPI")
check(b"Enter an amount" in r.data, "over-payment is refused")
post(f"/billing/{bill}/pay", amount="1000", mode="Cash")
check(q(lambda: db.session.get(Bill, bill).status) == "open", "part payment leaves the bill open")
post(f"/billing/{bill}/pay", amount="830", mode="UPI", reference="UPI123")
check(q(lambda: db.session.get(Bill, bill).status) == "paid", "paying the balance closes the bill")
payer = q(lambda: Payer.query.one().id)
post(f"/billing/{bill}/insurance", payer_id=payer, claim_status="Submitted", claim_ref="CLM-1")
check(q(lambda: db.session.get(Bill, bill).claim_status) == "Submitted", "insurance claim recorded")

print("7. Admission and discharge")
login("r001", pw["r001"])
bed = q(lambda: Bed.query.filter_by(bed_no="W1-01").one().id)
post("/admit", patient_id=pid, bed_id=bed, doctor_id=doc_id, reason="Observation")
check(q(lambda: db.session.get(Bed, bed).status) == "occupied", "patient admitted, bed occupied")
r = post("/admit", patient_id=pid, bed_id=q(lambda: Bed.query.filter_by(bed_no="W1-02").one().id), doctor_id=doc_id)
check(b"already admitted" in r.data, "same patient cannot be admitted twice")
adm = q(lambda: Admission.query.one().id)
post(f"/admissions/{adm}/discharge")
check(q(lambda: Bill.query.filter_by(admission_id=adm).one().total) == Decimal("0"), "bed class rate (not set in Excel) bills 0 - admin must set rates")
check(q(lambda: db.session.get(Bed, bed).status) == "cleaning", "bed goes to cleaning")
login("n001", pw["n001"])
post(f"/beds/{bed}/ready")
check(q(lambda: db.session.get(Bed, bed).status) == "free", "nurse marks bed ready")

print("8. Security")
login("l001", pw["l001"])
check(c.get("/billing/").status_code == 403, "lab staff cannot open billing")
check(c.post("/lab/1/collect", data={}).status_code == 400, "a form without its security token is refused")
r = c.get("/lab/")
check(r.headers.get("X-Frame-Options") == "DENY" and "no-store" in r.headers.get("Cache-Control", ""), "security headers set, pages not cached")
with c.session_transaction() as s:
    s["last_seen"] = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
r = c.get("/lab/", follow_redirects=True)
check(b"no activity" in r.data, "idle session is logged out")
post("/logout")
c.get("/login")
for _ in range(5):
    post("/login", username="b001", password="wrong-password-1")
r = post("/login", username="b001", password=pw["b001"])
check(b"Too many wrong passwords" in r.data, "account locks after 5 wrong passwords")
login("admin", "Secure2026pass")
uid = q(lambda: User.query.filter_by(username="b001").one().id)
post(f"/admin/users/{uid}", action="unlock")
post(f"/admin/users/{uid}", action="toggle")
login_r = (post("/logout"), c.get("/login"), post("/login", username="b001", password=pw["b001"]))[2]
check(b"Wrong username or password" in login_r.data, "deactivated user cannot log in")
check(q(lambda: AuditLog.query.filter_by(action="view", entity="patient").count()) >= 1, "opening a patient record is audited")

print("9. Management and backup")
login("m001", pw["m001"])
r = c.get("/dashboard")
check(r.status_code == 200 and b"Billed today" in r.data, "dashboard loads")
check(c.get("/admin/audit").status_code == 200, "management reads the audit log")
login("admin", "Secure2026pass")
r = post("/admin/backup")
check(b"Backup saved" in r.data and len(os.listdir(os.path.join(TMP, "backups"))) == 1, "backup file created")

print("10. Printing (Phase 2)")
from hms.numbering import financial_year, rupees_in_words  # noqa: E402
from hms.models import Appointment, Payment  # noqa: E402
check(rupees_in_words(0) == "Rupees Zero Only", "amount in words: zero")
check(rupees_in_words(Decimal("1830")) == "Rupees One Thousand Eight Hundred Thirty Only", "amount in words: 1,830")
check(rupees_in_words(Decimal("123456789.50")) ==
      "Rupees Twelve Crore Thirty Four Lakh Fifty Six Thousand Seven Hundred Eighty Nine and Fifty Paise Only",
      "amount in words uses crore and lakh, with paise")
check(financial_year(date(2027, 3, 31)) == "2026-27" and financial_year(date(2027, 4, 1)) == "2027-28", "financial year turns over on 1 April")
fy = financial_year()
numbers = q(lambda: [b.number for b in Bill.query.order_by(Bill.id).all()])
check(numbers == [f"INV/{fy}/000001", f"INV/{fy}/000002"], "bills are numbered INV/<year>/000001, 000002 in order")
receipts = q(lambda: [p.number for p in Payment.query.order_by(Payment.id).all()])
check(receipts == [f"RCPT/{fy}/000001", f"RCPT/{fy}/000002"], "payments get receipt numbers in order")
login("admin", "Secure2026pass")
r = c.get(f"/print/bill/{bill}")
check(r.status_code == 200 and b"Test Hospital" in r.data and numbers[0].encode() in r.data, "bill prints on the letterhead with its number")
check(b"Rupees One Thousand Eight Hundred Thirty Only" in r.data, "printed bill shows the amount in words")
pay_id = q(lambda: Payment.query.order_by(Payment.id).first().id)
r = c.get(f"/print/receipt/{pay_id}")
check(r.status_code == 200 and receipts[0].encode() in r.data and b"80mm" in r.data, "receipt prints in 80 mm size by default")
check(b"size: A4" in c.get(f"/print/receipt/{pay_id}?size=a4").data, "receipt can also print on A4")
login("d001", pw["d001"])
r = c.get(f"/print/prescription/{vid}")
check(r.status_code == 200 and b"Paracetamol" in r.data and b"Amoxicillin" not in r.data, "prescription prints, without the cancelled medicine")
check(b"Allergies: Penicillin" in r.data, "prescription shows the allergy")
r = c.get(f"/print/lab/{vid}")
check(r.status_code == 200 and b"Within limits" in r.data and b"Chest X-ray PA" in r.data, "lab report prints all reported tests")
post(f"/admissions/{adm}/summary", final_diagnosis="Viral fever", hospital_course="Treated with fluids.",
     discharge_condition="Stable", discharge_meds="Paracetamol 500 mg if fever", discharge_advice="Rest, fluids", follow_up="OPD in 7 days")
r = c.get(f"/print/discharge/{adm}")
check(r.status_code == 200 and b"Viral fever" in r.data and b"OPD in 7 days" in r.data, "doctor writes and prints the discharge summary")
login("n001", pw["n001"])
check(c.post(f"/admissions/{adm}/summary", data={"csrf": csrf(), "final_diagnosis": "x"}).status_code == 403, "a nurse cannot change the discharge summary")
check(c.get(f"/admissions/{adm}/summary").status_code == 200, "a nurse can open it to print")
login("r001", pw["r001"])
r = c.get(f"/print/token/{aid}")
check(r.status_code == 200 and b"OPD token" in r.data, "reception prints the token slip")
login("l001", pw["l001"])
check(c.get(f"/print/bill/{bill}").status_code == 403, "lab staff cannot print bills")
login("admin", "Secure2026pass")
png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
r = c.post("/admin/settings", data={"csrf": csrf(), "hospital_name": "Test Hospital", "print_footer": "Get well soon",
                                    "logo": (__import__("io").BytesIO(png), "logo.png")}, content_type="multipart/form-data", follow_redirects=True)
check(b"Settings saved" in r.data and c.get("/print/logo").mimetype == "image/png", "admin uploads the hospital logo")
r = c.post("/admin/settings", data={"csrf": csrf(), "hospital_name": "Test Hospital",
                                    "logo": (__import__("io").BytesIO(b"not an image"), "evil.png")}, content_type="multipart/form-data", follow_redirects=True)
check(b"must be a PNG, JPEG or WebP" in r.data, "a file that is not really an image is refused")
check(b"Get well soon" in c.get(f"/print/bill/{bill}").data, "custom footer appears on printouts")
check(q(lambda: AuditLog.query.filter_by(action="print").count()) >= 8, "every printout is recorded in the audit log")

print("11. Inpatient care (Phase 3)")
from types import SimpleNamespace  # noqa: E402
from hms.ipd_schedule import dose_rows, scheduled_times, vital_alerts  # noqa: E402
from hms.models import BedStay, MedAdministration, MedicationOrder, NursingNote, VitalSign  # noqa: E402
d0 = datetime(2026, 5, 10, 0, 0)
fake = SimpleNamespace(frequency="TDS", start_at=d0 + timedelta(hours=10), end_at=d0 + timedelta(days=2, hours=10), stopped_at=None, administrations=[])
times = scheduled_times(fake, d0, d0 + timedelta(days=3))
check([t.strftime("%d %H") for t in times] == ["10 14", "10 20", "11 08", "11 14", "11 20", "12 08"], "TDS started at 10:00 runs 14:00, 20:00, then 8/14/20 until the course ends")
rows = dose_rows(fake, d0 + timedelta(days=1), d0 + timedelta(days=1, hours=23, minutes=59), now=d0 + timedelta(days=1, hours=14, minutes=10))
check([s for _t, _a, s in rows] == ["overdue", "due", "later"], "doses show as overdue / due now / later at 14:10")
check(vital_alerts(SimpleNamespace(temp=Decimal("102.2"), pulse=130, bp_sys=120, bp_dia=80, rr=18, spo2=90, sugar=None, pain=2))
      == "Fever 102.2°F, Pulse 130, SpO2 90%", "abnormal vitals are named")
check(vital_alerts(SimpleNamespace(temp=Decimal("98.6"), pulse=80, bp_sys=120, bp_dia=80, rr=16, spo2=98, sugar=110, pain=1)) == "", "normal vitals raise no alert")

login("admin", "Secure2026pass")
for bed_no, rate, cls in (("W1-02", "1500", "General"), ("ICU-01", "8000", "ICU")):
    bid_ = q(lambda: Bed.query.filter_by(bed_no=bed_no).one().id)
    post(f"/admin/masters/beds/{bid_}", ward="Ward", bed_no=bed_no, bed_class=cls, daily_rate=rate, active="1")
check(q(lambda: Bed.query.filter_by(bed_no="ICU-01").one().daily_rate) == Decimal("8000"), "admin sets bed rates")
login("r001", pw["r001"])
w2 = q(lambda: Bed.query.filter_by(bed_no="W1-02").one().id)
post("/admit", patient_id=pid, bed_id=w2, doctor_id=doc_id, reason="Fever, dehydration")
adm2 = q(lambda: Admission.query.filter_by(status="admitted").one().id)
check(q(lambda: BedStay.query.filter_by(admission_id=adm2).one().rate) == Decimal("1500"), "admission starts a bed stay at the bed's rate")

login("d001", pw["d001"])
check(b"Asha Test" in c.get("/ipd/ward").data, "patient appears on the doctor's ward list")
check(c.get(f"/ipd/{adm2}").status_code == 200, "doctor opens the inpatient chart")
r = post(f"/ipd/{adm2}/orders", item_id=para, dose="1 tab", route="Oral", frequency="TDS", days="3", instructions="after food")
tds = q(lambda: MedicationOrder.query.filter_by(admission_id=adm2, frequency="TDS").one())
check(q(lambda: db.session.get(Prescription, tds.prescription_id).qty) == 9, "TDS for 3 days sends 9 tablets to the pharmacy")
r = post(f"/ipd/{adm2}/orders", item_id=amox, dose="500 mg", route="Oral", frequency="BD", days="5")
check(b"WARNING" in r.data, "ordering amoxicillin for a penicillin allergy warns the doctor")
amox_order = q(lambda: MedicationOrder.query.filter_by(admission_id=adm2, item_id=amox).one().id)
post(f"/ipd/{adm2}/orders", item_id=para, dose="1 tab", route="Oral", frequency="SOS", qty="4", instructions="if fever above 100")
sos = q(lambda: MedicationOrder.query.filter_by(admission_id=adm2, frequency="SOS").one())
check(q(lambda: db.session.get(Prescription, sos.prescription_id).qty) == 4, "an as-needed order sends the asked quantity")
r = post(f"/ipd/{adm2}/orders", item_id=para, dose="1", route="Oral", frequency="TDS", days="0")
check(b"number of days" in r.data, "a regular order without days is refused")
post(f"/ipd/orders/{amox_order}/stop")
check(q(lambda: db.session.get(MedicationOrder, amox_order).status) == "stopped", "doctor stops the amoxicillin order")
check(q(lambda: Prescription.query.filter_by(id=q(lambda: db.session.get(MedicationOrder, amox_order).prescription_id)).one().status) == "cancelled",
      "stopping an order cancels its pending pharmacy request")

yday = date.today() - timedelta(days=1)
with app.app_context():
    o = db.session.get(MedicationOrder, tds.id)
    o.start_at = datetime.combine(yday, datetime.min.time())
    o.end_at = o.start_at + timedelta(days=3)
    db.session.commit()
login("n001", pw["n001"])
check(c.post(f"/ipd/{adm2}/orders", data={"csrf": csrf(), "item_id": para, "dose": "1", "frequency": "OD", "days": "1"}).status_code == 403,
      "a nurse cannot write medicine orders")
r = c.get(f"/ipd/{adm2}?day={yday.isoformat()}")
check(r.data.count(b">overdue<") == 3, "yesterday's 3 unrecorded TDS doses show as overdue")
at8 = datetime.combine(yday, datetime.min.time()).replace(hour=8).isoformat()
at14 = datetime.combine(yday, datetime.min.time()).replace(hour=14).isoformat()
post(f"/ipd/orders/{tds.id}/dose", scheduled_at=at8, status="given")
r = post(f"/ipd/orders/{tds.id}/dose", scheduled_at=at8, status="given")
check(b"already recorded" in r.data and q(lambda: MedAdministration.query.count()) == 1, "the same dose cannot be recorded twice")
r = post(f"/ipd/orders/{tds.id}/dose", scheduled_at=at14, status="held")
check(b"reason" in r.data, "holding a dose needs a reason")
post(f"/ipd/orders/{tds.id}/dose", scheduled_at=at14, status="held", note="Patient vomiting, doctor informed")
post(f"/ipd/orders/{sos.id}/dose", status="given", note="Temp 101.2")
check(q(lambda: MedAdministration.query.count()) == 3, "nurse records given, held and as-needed doses")
r = c.get(f"/ipd/{adm2}?day={yday.isoformat()}")
check(r.data.count(b">overdue<") == 1 and b">given<" in r.data and b">held<" in r.data, "chart shows given, held and the one still overdue")
r = post(f"/ipd/{adm2}/vitals", temp="102.4", pulse="128", bp_sys="110", bp_dia="70", spo2="91")
check(b"ALERT" in r.data and b"Fever 102.4" in r.data, "abnormal vitals raise an alert")
r = post(f"/ipd/{adm2}/vitals", temp="200")
check(b"out of the possible range" in r.data and q(lambda: VitalSign.query.count()) == 1, "an impossible temperature is refused")
post(f"/ipd/{adm2}/vitals", temp="99.1", pulse="88", spo2="97")
r = post(f"/ipd/{adm2}/notes", shift="Night", note="")
check(b"Write the note" in r.data, "an empty nursing note is refused")
post(f"/ipd/{adm2}/notes", shift="Night", note="Slept well. Oral intake improving.")
check(q(lambda: NursingNote.query.count()) == 1, "nurse writes a shift note")
check(b"99.1" in c.get("/ipd/ward").data, "ward list shows the latest vitals")

login("p001", pw["p001"])
post(f"/pharmacy/{tds.prescription_id}/dispense")
abill = q(lambda: Bill.query.filter_by(admission_id=adm2).one())
check(any(i.source == "Pharmacy" for i in q(lambda: Bill.query.filter_by(admission_id=adm2).one().items)), "IPD medicines bill to the admission bill")

login("n001", pw["n001"])
icu = q(lambda: Bed.query.filter_by(bed_no="ICU-01").one().id)
post(f"/ipd/{adm2}/transfer", bed_id=icu)
stays = q(lambda: [(s.bed_id, s.rate, s.end_at is None) for s in BedStay.query.filter_by(admission_id=adm2).order_by(BedStay.id).all()])
check(stays == [(w2, Decimal("1500"), False), (icu, Decimal("8000"), True)], "transfer closes the ward stay and opens an ICU stay")
check(q(lambda: db.session.get(Bed, w2).status) == "cleaning" and q(lambda: db.session.get(Admission, adm2).bed_id) == icu, "old bed goes to cleaning")
with app.app_context():
    s1, s2 = BedStay.query.filter_by(admission_id=adm2).order_by(BedStay.id).all()
    t0 = datetime.now()
    s1.start_at, s1.end_at, s2.start_at = t0 - timedelta(days=3), t0 - timedelta(days=1), t0 - timedelta(days=1)
    db.session.commit()
login("d001", pw["d001"])
post(f"/admissions/{adm2}/discharge")
bed_lines = q(lambda: sorted((str(i.qty.normalize()), i.amount) for i in Bill.query.filter_by(admission_id=adm2).one().items if i.source == "Bed"))
check(bed_lines == [("1", Decimal("8000")), ("2", Decimal("3000"))], "discharge bills 2 ward days at 1,500 and 1 ICU day at 8,000")
check(q(lambda: MedicationOrder.query.filter_by(admission_id=adm2, status="active").count()) == 0, "discharge stops remaining medicine orders")
login("n001", pw["n001"])
check(c.post(f"/ipd/orders/{sos.id}/dose", data={"csrf": csrf(), "status": "given"}).status_code == 400, "no doses can be recorded after discharge")
check(c.get(f"/ipd/{adm2}").status_code == 200, "the chart stays readable after discharge")
login("l001", pw["l001"])
check(c.get("/ipd/ward").status_code == 403, "lab staff cannot open the ward")

print("12. Decision support: safety alerts, protocols, AI assistant")
import json  # noqa: E402
from hms.safety import news2  # noqa: E402
from hms.models import AIConsult, DrugInteraction, Protocol  # noqa: E402
V = lambda **k: SimpleNamespace(**{**dict(rr=16, spo2=97, on_oxygen=False, bp_sys=120, bp_dia=80, pulse=80, avpu="A", temp=Decimal("98.6")), **k})  # noqa: E731
check(news2(V())[:2] == (0, "low"), "NEWS2: normal vitals score 0")
check(news2(V(rr=24, spo2=93, bp_sys=100, pulse=115, temp=Decimal("101.3")))[:2] == (9, "high"), "NEWS2: RR 24, SpO2 93, BP 100, pulse 115, 101.3F scores 9 (high)")
check(news2(V(spo2=91))[:2] == (3, "low-medium"), "NEWS2: a single parameter scoring 3 triggers urgent review")
check(news2(V(rr=None))[1] == "incomplete", "NEWS2 is not calculated when a parameter is missing")

login("admin", "Secure2026pass")
for code, generic in (("PH010", "Warfarin"), ("PH011", "Aspirin")):
    post("/admin/masters/items", code=code, generic=generic, strength="5 mg", form="Tablet", price="1", reorder_level="10", active="1")
post("/admin/masters/interactions", generic_a="warfarin", generic_b="aspirin", severity="Major", note="Bleeding risk.", active="1")
check(q(lambda: DrugInteraction.query.count()) == 1, "admin adds a drug interaction")
warf, asp = q(lambda: (Item.query.filter_by(code="PH010").one().id, Item.query.filter_by(code="PH011").one().id))
login("r001", pw["r001"])
post("/appointments/new", patient_id=pid, doctor_id=doc_id, date=date.today().isoformat(), time="23:30", reason="Fever again")
aid3 = q(lambda: __import__("hms.models", fromlist=["Appointment"]).Appointment.query.filter_by(time="23:30").one().id)
post(f"/appointments/{aid3}/checkin")
vid3 = q(lambda: Visit.query.filter_by(appointment_id=aid3).one().id)
login("d001", pw["d001"])
r = post(f"/visits/{vid3}/rx", item_id=warf, qty="10", days="10", frequency="Once a day", dose="5 mg")
check(b"WARNING" not in r.data, "first medicine: no warning")
r = post(f"/visits/{vid3}/rx", item_id=asp, qty="10", days="10", frequency="Once a day", dose="75 mg")
check(b"INTERACTION (Major)" in r.data, "aspirin with warfarin raises an interaction warning")
r = post(f"/visits/{vid3}/rx", item_id=warf, qty="10", days="10", frequency="Once a day", dose="5 mg")
check(b"DUPLICATE" in r.data, "prescribing warfarin twice raises a duplicate warning")

post("/protocols/new", code="VIRAL", name="Viral fever", keywords="viral fever", setting="Both")
proto = q(lambda: Protocol.query.filter_by(code="VIRAL").one().id)
post(f"/protocols/{proto}/items", kind="test", test_id=cbc, preselect="1")
post(f"/protocols/{proto}/items", kind="medicine", item_id=para, dose="500 mg", route="Oral", frequency="TDS", days="3", preselect="0")
check(q(lambda: len(db.session.get(Protocol, proto).items)) == 2, "doctor builds a protocol with a test and a medicine")
post(f"/visits/{vid3}/notes", complaints="Fever 3 days, body ache", diagnosis="Viral fever", notes="Asha Test reports chills")
check(b"Protocol: Viral fever" not in c.get(f"/visits/{vid3}").data, "a draft protocol is never offered to doctors")
check(c.post(f"/protocols/{proto}/status", data={"csrf": csrf(), "status": "approved"}).status_code == 403, "a doctor cannot approve a protocol")
login("n001", pw["n001"])
check(c.post("/protocols/new", data={"csrf": csrf(), "code": "X", "name": "X"}).status_code == 403, "a nurse cannot write protocols")
login("admin", "Secure2026pass")
post("/protocols/new", code="EMPTY", name="Empty")
r = post(f"/protocols/{q(lambda: Protocol.query.filter_by(code='EMPTY').one().id)}/status", status="approved")
check(b"at least one test" in r.data, "an empty protocol cannot be approved")
post(f"/protocols/{proto}/status", status="approved")
check(q(lambda: db.session.get(Protocol, proto).status) == "approved", "admin approves the protocol")
login("d001", pw["d001"])
r = c.get(f"/visits/{vid3}")
check(b"Protocol: Viral fever" in r.data, "the approved protocol is offered when the diagnosis matches")
labs_before = q(lambda: LabOrder.query.filter_by(visit_id=vid3).count())
line_cbc = q(lambda: next(x.id for x in db.session.get(Protocol, proto).items if x.kind == "test"))
post(f"/protocols/{proto}/apply/visit/{vid3}", line=line_cbc)
check(q(lambda: LabOrder.query.filter_by(visit_id=vid3).count()) == labs_before + 1, "doctor orders only the ticked protocol line (CBC)")
check(q(lambda: Prescription.query.filter_by(visit_id=vid3, item_id=para).count()) == 0, "the unticked medicine is not ordered")
post(f"/protocols/{proto}", name="Viral fever", keywords="viral fever", setting="Both", guidance="Fluids, rest")
check(q(lambda: db.session.get(Protocol, proto).status) == "draft", "editing an approved protocol sends it back to draft")
login("admin", "Secure2026pass")
post(f"/protocols/{proto}/status", status="approved")

calls = []
AI_ANSWER = {"summary": "Likely viral fever; rule out dengue.", "differential": [
    {"condition": "Viral fever", "likelihood": "high", "reasoning": "Fever, myalgia"},
    {"condition": "Dengue", "likelihood": "moderate", "reasoning": "Season, myalgia"}],
    "red_flags": ["Bleeding or persistent vomiting"], "suggested_tests": [{"test_code": "CBC", "reason": "Platelets"},
                                                                          {"test_code": "XYZ", "reason": "Not stocked"}],
    "suggested_medicines": [{"generic_name": "Paracetamol", "strength": "500 mg", "dose": "500 mg", "route": "Oral", "frequency": "Q6H",
                             "days": 3, "reason": "Fever", "caution": "Max 4 g/day"},
                            {"generic_name": "Unobtainium", "strength": "1 g", "dose": "1 g", "route": "Oral", "frequency": "OD",
                             "days": 1, "reason": "test", "caution": ""}],
    "non_drug_care": ["Oral fluids 3 L/day"], "missing_information": ["Weight"], "protocol_match": "Viral fever"}
mode = {"stop": "end_turn", "text": json.dumps(AI_ANSWER)}


class FakeClient:
    def __init__(self):
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        calls.append(kw)
        return SimpleNamespace(stop_reason=mode["stop"], content=[SimpleNamespace(type="text", text=mode["text"])], _request_id="req_test")


app.config["AI_CLIENT_FACTORY"] = FakeClient
login("d001", pw["d001"])
check(b"Ask AI for suggestions" not in c.get(f"/visits/{vid3}").data, "AI button is hidden while the AI is switched off")
login("admin", "Secure2026pass")
r = post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="")
check(b"Enter who approved" in r.data, "AI cannot be switched on without recording who approved it")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director")
login("d001", pw["d001"])
check(b"Ask AI for suggestions" in c.get(f"/visits/{vid3}").data, "AI button appears once enabled")
r = post(f"/ai/visit/{vid3}")
check(q(lambda: AIConsult.query.one().status) == "ok" and b"Likely viral fever" in r.data, "doctor asks the AI and sees its suggestions")
sent = calls[-1]
user_text = sent["messages"][0]["content"]
check("Asha" not in user_text and "9811111111" not in user_text and f"UH{pid:07d}" not in user_text, "no name, phone or UHID is sent to the AI")
check("[patient] reports chills" in user_text and "Penicillin" in user_text, "names typed in notes are blanked; allergies are sent")
check(sent["model"] == "claude-opus-5-5" and sent["output_config"]["format"]["type"] == "json_schema" and sent["fallbacks"] == "default",
      "AI request uses Claude Opus 5.5 with a fixed JSON answer format and safety fallback")
check(b"not in the hospital" in r.data and b"XYZ" in r.data, "suggestions not stocked by the hospital are shown as unavailable")
cid = q(lambda: AIConsult.query.one().id)
cxr_id = cxr
before_lab, before_rx = q(lambda: (LabOrder.query.filter_by(visit_id=vid3).count(), Prescription.query.filter_by(visit_id=vid3).count()))
c.post(f"/ai/{cid}/order", data={"csrf": csrf(), "test": [cbc, cxr_id], "med": ["0", "1"]})
check(q(lambda: LabOrder.query.filter_by(visit_id=vid3).count()) == before_lab + 1, "only the AI-suggested test is ordered (a test the AI did not suggest is ignored)")
check(q(lambda: Prescription.query.filter_by(visit_id=vid3).count()) == before_rx + 1, "the ticked, stocked medicine is prescribed; the unstocked one is not")
check(json.loads(q(lambda: db.session.get(AIConsult, cid).accepted))["medicines"] == ["PH001"], "what the doctor accepted is recorded")
mode.update(stop="refusal", text="")
post(f"/ai/visit/{vid3}")
check(q(lambda: AIConsult.query.order_by(AIConsult.id.desc()).first().status) == "refused", "an AI refusal is shown, not hidden")
mode.update(stop="end_turn", text="not json")
r = post(f"/ai/visit/{vid3}")
check(b"could not be read" in r.data, "an unreadable AI answer is reported safely")
mode.update(stop="end_turn", text=json.dumps(AI_ANSWER))
login("n001", pw["n001"])
check(c.post(f"/ai/visit/{vid3}", data={"csrf": csrf()}).status_code == 403, "nurses cannot run the AI assistant")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-fable-5-2")
login("d001", pw["d001"])
post(f"/ai/visit/{vid3}")
check(calls[-1]["model"] == "claude-fable-5-2" and q(lambda: AIConsult.query.order_by(AIConsult.id.desc()).first().model) == "claude-fable-5-2",
      "admin can switch the AI to Claude Fable 5.2; the model used is recorded")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="not-a-model")
check(q(lambda: __import__("hms.ai", fromlist=["current_model"]).current_model()) == "claude-fable-5-2", "an unknown model name is ignored")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
login("d001", pw["d001"])
r = c.get("/ai/")
check(r.status_code == 200 and b"AI assistant is ON" in r.data and b"Setup checklist" in r.data, "AI Assistant page shows the setup checklist and ON status")
mode.update(stop="end_turn", text="Paracetamol 15 mg/kg every 6 hours; maximum 60 mg/kg/day.")
r = post("/ai/", question="Paracetamol dose for 20 kg child with dengue? mother's mobile 9876543210")
check(b"15 mg/kg" in r.data, "doctor asks a general medical question and gets an answer")
check("9876543210" not in calls[-1]["messages"][0]["content"] and "[number removed]" in calls[-1]["messages"][0]["content"],
      "phone numbers typed into a general question are removed before sending")
mode.update(stop="end_turn", text=json.dumps(AI_ANSWER))
login("l001", pw["l001"])
check(c.get("/ai/").status_code == 403, "lab staff cannot open the AI Assistant page")

login("r001", pw["r001"])
post("/admit", patient_id=pid, bed_id=w2 if q(lambda: db.session.get(Bed, w2).status) == "free" else q(lambda: Bed.query.filter_by(status="free").first().id),
     doctor_id=doc_id, reason="Viral fever, monitoring")
adm3 = q(lambda: Admission.query.filter_by(status="admitted").one().id)
login("n001", pw["n001"])
r = post(f"/ipd/{adm3}/vitals", temp="101.3", pulse="115", bp_sys="100", bp_dia="60", rr="24", spo2="93", avpu="A", on_oxygen="0")
check(b"NEWS2 9 (high)" in r.data and b"EMERGENCY" in r.data, "vitals with NEWS2 9 raise an emergency alert")
r = c.get("/ipd/alerts")
check(b"Alerts (1)" in r.data and b"EMERGENCY" in r.data, "alerts page and menu badge show the deteriorating patient")
login("d001", pw["d001"])
check(b"Protocol: Viral fever" in c.get(f"/ipd/{adm3}").data, "the inpatient chart offers the matching protocol too")
login("l001", pw["l001"])
crit_visit = q(lambda: Visit.query.filter_by(appointment_id=aid3).one())
o = q(lambda: LabOrder.query.filter_by(visit_id=vid3, status="ordered").first().id)
post(f"/lab/{o}/collect")
post(f"/lab/{o}/report", result="Platelets 18,000", flag="Critical", sign="1")
login("n001", pw["n001"])
check(b"Platelets 18,000" in c.get("/ipd/alerts").data, "a critical lab result appears on the alerts page")
check(c.post(f"/ipd/lab/{o}/acknowledge", data={"csrf": csrf()}).status_code == 403, "only a doctor can acknowledge a critical result")
login("d001", pw["d001"])
post(f"/ipd/lab/{o}/acknowledge")
check(q(lambda: db.session.get(LabOrder, o).acknowledged_at) is not None and b"Platelets 18,000" not in c.get("/ipd/alerts").data,
      "after the doctor acknowledges it, the critical result leaves the list")

with app.app_context():
    from hms.starter_content import load_interactions, load_protocol_drafts
    msg = load_protocol_drafts()
    n_drafts = Protocol.query.filter(Protocol.code.like("DRAFT-%")).count()
    all_draft = all(p.status == "draft" for p in Protocol.query.filter(Protocol.code.like("DRAFT-%")))
    load_interactions()
    n_int = DrugInteraction.query.count()
check(n_drafts == 3 and all_draft and "not usable until" in msg, "starter protocols are loaded as drafts only")
check(n_int == 7, "starter interaction list is added without duplicating the pair the admin already entered")

print("13. Pharmacy purchase and inventory (Phase 4)")
from hms.models import GoodsReceipt, ItemBatch, PurchaseOrder, StockMove, Supplier  # noqa: E402
from hms.inventory import batch_total  # noqa: E402
b1, b2 = q(lambda: [(b.batch_no, b.qty) for b in ItemBatch.query.filter_by(item_id=para).order_by(ItemBatch.expiry).all()][:2])
dispensed_para = q(lambda: -sum(m.qty for m in StockMove.query.filter_by(item_id=para, kind="dispense").all()))
check(b1 == ("B1", 300 - dispensed_para) and b2 == ("B2", 200) and dispensed_para == 15 + 9,
      "Excel opening stock became batches; all 24 tablets dispensed came from the earlier-expiring batch B1")
check(any("batch B1" in i.description for i in q(lambda: Bill.query.filter_by(visit_id=vid).one().items)), "the bill line names the batch given")
with app.app_context():
    cet = Item(code="PH020", generic="Cetirizine", strength="10 mg", form="Tablet", price=2, stock=50, reorder_level=10, gst_rate=12)
    db.session.add(cet)
    db.session.flush()
    db.session.add(ItemBatch(item_id=cet.id, batch_no="OLD1", expiry=date.today() - timedelta(days=1), qty=50, mrp=2))
    db.session.commit()
    cet_id = cet.id
login("d001", pw["d001"])
post(f"/visits/{vid3}/rx", item_id=cet_id, qty="10", days="5", frequency="Once a day", dose="1")
login("p001", pw["p001"])
rx_cet = q(lambda: Prescription.query.filter_by(item_id=cet_id).one().id)
r = post(f"/pharmacy/{rx_cet}/dispense")
check(b"Not enough usable stock" in r.data and q(lambda: db.session.get(Item, cet_id).stock) == 50, "expired stock is never dispensed")
r = c.get("/pharmacy/stock?view=expired")
check(r.status_code == 200 and b"Cetirizine" in r.data, "the stock page lists expired stock")

sup = q(lambda: Supplier.query.filter_by(code="SUP-1").one().id)
post("/pharmacy/po/new", supplier_id=sup, fill="low")
po = q(lambda: PurchaseOrder.query.one())
fy = financial_year()
amox_line = q(lambda: next((l.qty for l in PurchaseOrder.query.one().lines if l.item_id == amox), None))
check(po.number == f"PO/{fy}/000001" and amox_line == 80, "'order low stock' fills a PO: amoxicillin 20 usable, reorder 50 -> order 80")
post(f"/pharmacy/po/{po.id}", action="add", item_id=para, qty="100", rate="1.2")
post(f"/pharmacy/po/{po.id}", action="send", expected_date=(date.today() + timedelta(days=3)).isoformat())
check(q(lambda: db.session.get(PurchaseOrder, po.id).status) == "sent", "PO is sent")
r = c.get(f"/print/po/{po.id}")
check(r.status_code == 200 and po.number.encode() in r.data and b"Good Pharma" in r.data, "PO prints for the supplier")
r = post(f"/pharmacy/po/{po.id}", action="add", item_id=para, qty="5", rate="1")
check(b"Only a draft order" in r.data, "a sent PO cannot be changed")

lines = q(lambda: [(l.id, l.item_id) for l in PurchaseOrder.query.one().lines])
next_year = (date.today() + timedelta(days=400)).isoformat()
form = {"po_id": po.id, "invoice_no": "INV-77", "invoice_date": date.today().isoformat()}
for i, (lid, iid) in enumerate(lines):
    form.update({f"item_{i}": iid, f"poline_{i}": lid, f"batch_{i}": f"N{i}", f"expiry_{i}": next_year,
                 f"qty_{i}": "80" if iid == amox else "100", f"free_{i}": "10" if iid == amox else "0",
                 f"rate_{i}": "4" if iid == amox else "1.2", f"mrp_{i}": "6.5" if iid == amox else "2", f"gst_{i}": "12"})
bad = dict(form, invoice_no="INV-78", **{"expiry_0": (date.today() - timedelta(days=2)).isoformat()})
r = post("/pharmacy/grn/new", **bad)
check(b"already expired" in r.data and q(lambda: GoodsReceipt.query.count()) == 0, "an expired batch in a delivery is refused")
r = post("/pharmacy/grn/new", **dict(form, invoice_no=""))
check(b"invoice number" in r.data, "a delivery needs the supplier's invoice number")
amox_before, para_before = q(lambda: (db.session.get(Item, amox).stock, db.session.get(Item, para).stock))
r = post("/pharmacy/grn/new", **form)
grn = q(lambda: GoodsReceipt.query.one())
check(grn.number == f"GRN/{fy}/000001", "goods receipt numbered GRN/<year>/000001")
check(q(lambda: db.session.get(Item, amox).stock) == amox_before + 90, "received 80 + 10 free amoxicillin -> stock up by 90")
check(q(lambda: db.session.get(Item, para).stock) == para_before + 100, "received 100 paracetamol")
check(q(lambda: db.session.get(PurchaseOrder, po.id).status) == "received", "PO is marked received")
nb = q(lambda: ItemBatch.query.filter_by(item_id=amox, batch_no=[f"N{i}" for i, (_l, iid) in enumerate(lines) if iid == amox][0]).one())
check(nb.cost == Decimal("3.56") and nb.mrp == Decimal("6.5"), "batch cost includes free goods (80 x 4 / 90 = 3.56)")
r = post("/pharmacy/grn/new", **form)
check(b"already been received" in r.data and q(lambda: GoodsReceipt.query.count()) == 1, "the same supplier invoice cannot be entered twice")

r = post(f"/pharmacy/items/{amox}/adjust", batch_id=nb.id, direction="out", qty="5", reason="Damaged / broken", note="")
check(q(lambda: db.session.get(Item, amox).stock) == amox_before + 85, "damaged stock is removed with a reason")
r = post(f"/pharmacy/items/{amox}/adjust", batch_id=nb.id, direction="out", qty="5", reason="Other", note="")
check(b"Write what happened" in r.data, "'Other' needs a note")
r = post(f"/pharmacy/items/{amox}/adjust", batch_id=nb.id, direction="out", qty="99999", reason="Damaged / broken")
check(b"has only" in r.data, "cannot remove more than the batch holds")
r = c.get(f"/pharmacy/items/{amox}")
check(r.status_code == 200 and b"receipt" in r.data and b"adjustment" in r.data, "item page shows batches and the movement history")
check(q(lambda: all(i.stock == batch_total(i.id) for i in Item.query.all())), "every item's stock equals the total of its batches")
check(q(lambda: StockMove.query.filter_by(kind="dispense").count()) >= 2, "every dispense is recorded against a batch (recall tracing)")

login("admin", "Secure2026pass")
opd_bill = q(lambda: Bill.query.filter_by(visit_id=vid).one().id)
r = c.get(f"/print/pharmacy-invoice/{opd_bill}")
check(r.status_code == 200 and b"26.79" in r.data and b"3.21" in r.data and b"CGST" in r.data,
      "GST invoice: Rs 30 of 12% medicine = 26.79 taxable + 3.21 GST, split CGST/SGST")
login("m001", pw["m001"])
check(c.get("/pharmacy/stock").status_code == 200, "management can see pharmacy stock")
login("l001", pw["l001"])
check(c.get("/pharmacy/stock").status_code == 403, "lab staff cannot open pharmacy stock")

print("14. Public website, online booking and reception inbox")
from hms.models import Appointment, AppointmentRequest, Enquiry, HealthPackage  # noqa: E402

login("admin", "Secure2026pass")
dept = q(lambda: Department.query.filter_by(active=True).order_by(Department.id).first())
doc = q(lambda: User.query.filter_by(username="d001").one())
post(f"/admin/masters/departments/{dept.id}", code=dept.code, name=dept.name, active="1", show_on_website="1",
     name_ur="شعبہ ٹیسٹ", description="Care for the whole family.", description_ur="پورے خاندان کی دیکھ بھال۔")
post(f"/admin/users/{doc.id}", action="save", name=doc.name, role="doctor", department_id=dept.id, consult_fee="600",
     qualifications="MBBS, MD Medicine", experience_years="12", opd_timings="Mon - Sat 10am - 2pm", bio="Treats fever and diabetes.",
     show_on_website="1")
r = post("/admin/masters/packages", code="PKG1", name="Full body check-up", price="2499", for_whom="Adults over 30", active="1")
check(q(lambda: HealthPackage.query.count()) == 1, "admin adds a health package")
pk = q(lambda: HealthPackage.query.one().id)
post(f"/admin/masters/packages/{pk}", code="PKG1", name="Full body check-up", price="2499", for_whom="Adults over 30", active="1",
     includes="CBC\nLipid profile\nSugar fasting")
r = post("/admin/settings", hospital_name="Test Hospital", whatsapp_number="+91 98765 43210", emergency_number="108",
         map_link="javascript:alert(1)", site_hero_title="Your health, our care", site_hero_title_ur="آپ کی صحت، ہماری فکر")
post("/logout")

r = c.get("/")
check(r.status_code == 200 and b"Your health, our care" in r.data and b"Book appointment" in r.data, "the website home page is public")
check(dept.name.encode() in r.data and doc.name.encode() in r.data, "home shows specialties and doctors from the app")
check(b"wa.me/919876543210" in r.data and b"tel:108" in r.data, "floating WhatsApp and emergency call buttons use the Settings numbers")
check(b"javascript:" not in c.get("/contact").data, "an unsafe map link is never shown")
check(b"MBBS, MD Medicine" in c.get(f"/doctors/{doc.id}").data, "doctor profile shows qualifications")
check(doc.name.encode() in c.get(f"/doctors?specialty={dept.id}").data, "find a doctor filters by specialty")
check(b"Lipid profile" in c.get("/packages").data and b"2,499" in c.get("/packages").data, "health packages page lists what is included")
check(doc.name.encode() in c.get("/search?q=MBBS").data, "search finds doctors")
check(c.get("/staff", follow_redirects=False).status_code == 302, "staff pages still need a login")
check(b"Patients" not in c.get("/").data, "no staff menu or patient data on the public site")
r = c.get("/lang/ur?next=/", follow_redirects=True)
check(b'dir="rtl"' in r.data and "آپ کی صحت، ہماری فکر".encode() in r.data and "اپائنٹمنٹ".encode() in r.data, "Urdu version is right-to-left and translated")
check("شعبہ ٹیسٹ".encode() in c.get("/specialties").data, "specialty names use the Urdu text in Urdu")
c.get("/lang/en")
check(c.get("/lang/en?next=//evil.example", follow_redirects=False).headers["Location"].endswith("/"), "language switch cannot redirect to another site")

c.get("/book")
r = post("/book", name="Ravi Online", mobile="98200 11111", doctor_id=doc.id, preferred_date=date.today().isoformat())
check(b"privacy note" in r.data and q(lambda: AppointmentRequest.query.count()) == 0, "booking without agreeing to the privacy note is refused")
r = post("/book", name="Ravi Online", mobile="123", consent="1")
check(b"valid mobile" in r.data, "a wrong mobile number is refused")
r = post("/book", name="Ravi Online", mobile="98200 11111", consent="1", preferred_date=(date.today() - timedelta(days=1)).isoformat())
check(b"from today" in r.data, "a past date is refused")
r = post("/book", name="Bot", mobile="9999999999", consent="1", website="http://spam")
check(q(lambda: AppointmentRequest.query.count()) == 0, "spam bots filling the hidden field are ignored")
r = post("/book", name="Ravi Online", mobile="98200 11111", doctor_id=doc.id, consent="1",
         preferred_date=(date.today() + timedelta(days=1)).isoformat(), message="Fever for 3 days")
check(b"request has been received" in r.data and q(lambda: AppointmentRequest.query.count()) == 1, "online booking request is saved")
check(c.post("/book", data={"name": "x", "mobile": "9999999999", "consent": "1"}).status_code == 400, "website forms need the CSRF token")
r = post("/contact", name="Meena", mobile="9811122233", message="Do you have a dentist on Sunday?")
check(b"get back to you" in r.data and q(lambda: Enquiry.query.count()) == 1, "contact form saves the enquiry")
c.get("/book")
post("/book", name="Second Person", mobile="9811100000", consent="1")
post("/book", name="Third Person", mobile="9811100001", consent="1")
post("/book", name="Fourth Person", mobile="9811100002", consent="1")
r = post("/book", name="Fifth Person", mobile="9811100003", consent="1")
check(b"Too many requests" in r.data and q(lambda: AppointmentRequest.query.count()) == 4, "more than 5 forms an hour from one computer are refused")

login("n001", pw["n001"])
check(c.get("/staff/requests/").status_code == 403, "nurses cannot open online requests")
login("r001", pw["r001"])
r = c.get("/staff/requests/")
check(r.status_code == 200 and b"Ravi Online" in r.data and b"Do you have a dentist" in r.data, "reception sees online requests and messages")
req = q(lambda: AppointmentRequest.query.filter_by(name="Ravi Online").one().id)
d1 = (date.today() + timedelta(days=1)).isoformat()
r = post(f"/staff/requests/{req}/book", doctor_id=doc.id, date=d1, time="11:30")
a = q(lambda: Appointment.query.filter_by(time="11:30").one())
p = q(lambda: db.session.get(Patient, a.patient_id))
check(b"Booked Ravi Online" in r.data and a.doctor_id == doc.id and p.consent_given and p.uhid, "reception books the request: patient + appointment created")
check(q(lambda: AppointmentRequest.query.get(req).status) == "booked", "the request is marked booked")
r = post(f"/staff/requests/{req}/book", doctor_id=doc.id, date=d1, time="12:00")
check(b"already handled" in r.data, "a request cannot be booked twice")
other = q(lambda: AppointmentRequest.query.filter_by(name="Second Person").one().id)
r = post(f"/staff/requests/{other}/book", doctor_id=doc.id, date=d1, time="11:30")
check(b"already has an appointment" in r.data, "double booking the doctor's slot is refused")
r = post(f"/staff/requests/{other}/reject", note="")
check(b"Write the reason" in r.data, "rejecting needs a reason")
post(f"/staff/requests/{other}/reject", note="Duplicate")
check(q(lambda: AppointmentRequest.query.get(other).status) == "rejected", "reception rejects a request with a reason")
post(f"/staff/requests/enquiry/{q(lambda: Enquiry.query.one().id)}/done")
check(q(lambda: Enquiry.query.one().status) == "done", "reception marks a message done")
check(q(lambda: AuditLog.query.filter_by(action="book online request").count()) == 1, "booking from the website is in the audit log")

login("admin", "Secure2026pass")
post(f"/admin/users/{doc.id}", action="save", name=doc.name, role="doctor", department_id=dept.id, consult_fee="600")
post("/logout")
check(c.get(f"/doctors/{doc.id}").status_code == 404 and doc.name.encode() not in c.get("/doctors").data,
      "a doctor switched off for the website is hidden")

print("15. Website: starter content, specialty FAQ, doctor profile, referrals, careers, health tips")
from hms.models import Article, JobApplication, JobOpening, Referral, Testimonial  # noqa: E402
from hms.website_starter import load_website_starter  # noqa: E402

msg = q(load_website_starter)
check("specialties" in msg and q(lambda: Department.query.filter_by(code="CARDIO").count()) == 1, "starter specialties are added")
check(q(lambda: Payer.query.filter_by(code="STAR").one().show_on_website) is False, "starter insurers are hidden until the hospital ticks them")
check(q(lambda: Article.query.filter_by(published=True).count()) == 0, "starter health tips are drafts, not published")
check(q(lambda: HealthPackage.query.filter_by(code="PKG-FULL").count()) == 1, "starter health packages are added")
n_dept = q(lambda: Department.query.count())
q(load_website_starter)
check(q(lambda: Department.query.count()) == n_dept, "loading the starter content twice adds nothing")
check(q(lambda: Department.query.filter_by(id=dept.id).one().description) == "Care for the whole family.", "starter never overwrites what the hospital typed")

cardio = q(lambda: Department.query.filter_by(code="CARDIO").one().id)
r = c.get(f"/specialties/{cardio}")
check(b"Treatments and services" in r.data and b"echocardiography" in r.data and b"<details" in r.data, "specialty page shows services and FAQ")
check(b"Cardiology" in c.get("/").data and b"ws-mega" in c.get("/").data, "header has the specialties menu")
check(c.get(f"/insurance/{q(lambda: Payer.query.filter_by(code='STAR').one().id)}").status_code == 404, "a hidden insurer has no public page")
r = c.get("/packages")
check(b"Full Body Check-up" in r.data and b"cat-1" in r.data, "packages page is grouped by category")
pfull = q(lambda: HealthPackage.query.filter_by(code="PKG-FULL").one().id)
check(b"Thyroid profile" in c.get(f"/packages/{pfull}").data, "package detail page lists all tests")
check(b"Full Body" in c.get("/search?q=thyroid").data, "search finds packages by test name")
for u in ("/about", "/patient-guide", "/privacy", "/terms", "/sitemap", "/health-tips", "/careers", "/refer"):
    check(c.get(u).status_code == 200, f"{u} page opens")

login("admin", "Secure2026pass")
post(f"/admin/users/{doc.id}", action="save", name=doc.name, role="doctor", department_id=dept.id, consult_fee="600", show_on_website="1",
     languages="English, Hindi, Urdu", expertise="Diabetes\nFever", education="MBBS - Test Medical College", is_head="1")
import io  # noqa: E402
png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
r = c.post(f"/admin/users/{doc.id}", data={"csrf": csrf(), "action": "save", "name": doc.name, "role": "doctor", "department_id": dept.id,
                                           "consult_fee": "600", "show_on_website": "1", "languages": "English, Hindi, Urdu",
                                           "photo": (io.BytesIO(png), "d.png")}, content_type="multipart/form-data", follow_redirects=True)
check(b"written permission" in r.data, "a doctor photo needs the doctor's written permission")
c.post(f"/admin/users/{doc.id}", data={"csrf": csrf(), "action": "save", "name": doc.name, "role": "doctor", "department_id": dept.id,
                                       "consult_fee": "600", "show_on_website": "1", "languages": "English, Hindi, Urdu", "is_head": "1",
                                       "expertise": "Diabetes\nFever", "photo_consent": "1", "photo": (io.BytesIO(png), "d.png")},
       content_type="multipart/form-data")
post("/admin/masters/testimonials", name="R. Sharma", rating="5", consent="0", active="1", text="")
check(q(lambda: Testimonial.query.count()) == 0, "a testimonial needs the patient's words")
post("/admin/masters/testimonials", name="R. Sharma", rating="9", consent="1", active="1", text="Very caring nurses.")
post("/admin/masters/testimonials", name="No Consent", rating="4", consent="0", active="1", text="Quick service.")
check(q(lambda: Testimonial.query.filter_by(name="R. Sharma").one().rating) == 5, "testimonial stars are kept between 1 and 5")
post("/admin/masters/articles", title="Winter care", category="Health tips", published="1", summary="Keep warm")
post("/admin/masters/jobs", title="Staff Nurse", department_id=dept.id, location="Day shift", active="1")
check(q(lambda: JobOpening.query.count()) == 1 and q(lambda: Article.query.filter_by(published=True).count()) == 1, "admin adds a job opening and a health tip")
post("/logout")

r = c.get(f"/doctors/{doc.id}")
check(b"Head of department" in r.data and b"Hindi" in r.data and b"Diabetes" in r.data, "doctor profile shows languages, expertise, head badge")
check(f"/doctor-photo/{doc.id}".encode() in r.data and c.get(f"/doctor-photo/{doc.id}").status_code == 200, "doctor photo shown with consent")
check(doc.name.encode() in c.get("/doctors?language=Hindi").data and doc.name.encode() not in c.get("/doctors?language=Tamil").data,
      "find a doctor filters by language")
check(b"Winter care" in c.get("/").data and b"Winter care" in c.get("/health-tips").data, "published health tips appear on the website")
check(b"Staff Nurse" in c.get("/careers").data, "careers page lists openings")
home = c.get("/").data
check(b"Very caring nurses" in home and b"Quick service" not in home, "testimonials are shown only with the patient's permission")

with app.app_context():  # fresh hour for the form limit
    for m in (AppointmentRequest, Enquiry):
        m.query.update({m.ip: "10.0.0.9"})
    db.session.commit()
c.get("/refer")
r = post("/refer", doctor_name="Dr Out", doctor_mobile="9822200000", patient_name="Pat One", patient_mobile="9822200001", timeframe="Within 24 hours")
check(b"agreed to be referred" in r.data and q(lambda: Referral.query.count()) == 0, "a referral needs the patient's agreement")
r = post("/refer", doctor_name="Dr Out", doctor_mobile="9822200000", patient_name="Pat One", patient_mobile="9822200001",
         timeframe="Within 24 hours", department_id=cardio, consent="1", reason="Chest pain on exertion")
check(b"referral has been received" in r.data and q(lambda: Referral.query.one().timeframe) == "Within 24 hours", "doctor refers a patient")
job = q(lambda: JobOpening.query.one().id)
r = post("/careers", opening_id=job, name="Nisha", mobile="9822200002", qualification="GNM", experience_years="3", consent="1")
check(b"Thank you for applying" in r.data and q(lambda: JobApplication.query.one().opening_id) == job, "job application is saved")
c.get("/book")
r = post("/book", name="Pack Person", mobile="9822200003", consent="1", package_id=pfull, source="Google search")
rq = q(lambda: AppointmentRequest.query.filter_by(name="Pack Person").one())
check(rq.package_id == pfull and rq.source == "Google search", "booking saves the package and how they heard about us")
login("r001", pw["r001"])
r = c.get("/staff/requests/")
check(b"Chest pain on exertion" in r.data and b"Nisha" in r.data and b"Full Body" in r.data, "reception sees referrals, applications and package requests")
post(f"/staff/requests/referral/{q(lambda: Referral.query.one().id)}/done")
check(q(lambda: Referral.query.one().status) == "done", "reception marks a referral done")
check(c.post("/staff/requests/nothing/1/done", data={"csrf": csrf()}).status_code == 404, "unknown inbox type is refused")

print("16. Website photos")
post("/logout")
r = c.get("/")
check(b"art hexes" in r.data and b"/static/img/photos/CARDIO.jpg" in r.data, "home banner shows the honeycomb of specialty photos")
check(b"/static/img/photos/" in c.get("/specialties").data, "specialty cards show photos")
check(c.get("/static/img/photos/CARDIO.jpg").status_code == 200, "bundled photos are served")
cd = q(lambda: Department.query.filter_by(code="CARDIO").one())
r = c.post(f"/admin/masters/departments/{cd.id}", data={"csrf": csrf(), "code": cd.code, "name": cd.name,
                                                       "photo": (io.BytesIO(png), "x.png")}, content_type="multipart/form-data")
check(r.status_code == 302 and c.get(f"/specialty-photo/{cd.id}").status_code == 404, "changing a specialty photo needs a staff login")
login("admin", "Secure2026pass")
c.post(f"/admin/masters/departments/{cd.id}", data={"csrf": csrf(), "code": cd.code, "name": cd.name, "active": "1", "show_on_website": "1",
                                                   "photo": (io.BytesIO(b"<svg onload=x>"), "x.png")}, content_type="multipart/form-data")
check(c.get(f"/specialty-photo/{cd.id}").status_code == 404, "a file that is not a real image is refused")
c.post(f"/admin/masters/departments/{cd.id}", data={"csrf": csrf(), "code": cd.code, "name": cd.name, "active": "1", "show_on_website": "1",
                                                   "photo": (io.BytesIO(png), "c.png")}, content_type="multipart/form-data")
post("/logout")
check(f"/specialty-photo/{cd.id}".encode() in c.get(f"/specialties/{cd.id}").data and c.get(f"/specialty-photo/{cd.id}").status_code == 200,
      "an uploaded specialty photo replaces the standard one")

print("17. Website: slider, offers, centres, compare packages, timing tables, doctor paging")
from hms.models import Centre, Promotion  # noqa: E402
msg = q(load_website_starter)
check(q(lambda: Centre.query.count()) == 6 and q(lambda: Promotion.query.count()) == 3, "starter centres and banner slides are added")
heart = q(lambda: Centre.query.filter_by(code="HEART").one())
check(q(lambda: Department.query.filter_by(code="ICU").one().centre_id) == heart.id, "ICU belongs to the Heart Centre")
r = c.get("/")
check(b'class="wrap slide"' in r.data and b"ws-dots" in r.data and b"Health check-up packages" in r.data, "home banner has extra slides")
check(b"Offers and camps" in r.data and b"Centres of excellence" in r.data, "home shows offers and centres")
r = c.get(f"/centres/{heart.id}")
check(r.status_code == 200 and b"Cardiology" in r.data, "centre page lists its specialties")
login("admin", "Secure2026pass")
r = post("/admin/masters/promotions", title="Bad link", placement="Offer", link="javascript:alert(1)", active="1")
check(b"button link must be" in r.data, "an unsafe button link is refused")
r = post("/admin/masters/promotions", title="Old camp", placement="Offer", link="/book", active="1",
         starts_on="2020-01-01", ends_on="2020-01-31")
r = post("/admin/masters/promotions", title="Eye camp", placement="Offer", link="/book", active="1",
         ends_on=(date.today() + timedelta(days=10)).isoformat(), photo="EYE")
check(q(lambda: Promotion.query.filter_by(title="Eye camp").one().ends_on) == date.today() + timedelta(days=10), "admin adds an offer with an end date")
post(f"/admin/masters/departments/{cardio}", code="CARDIO", name="Cardiology", active="1", show_on_website="1",
     opd_hours="Mon - Fri | 9:00am - 5:00pm\nSat | 9:00am - 1:00pm\nSun | Closed", centre_id=heart.id)
post("/logout")
r = c.get("/offers")
check(b"Eye camp" in r.data and b"Old camp" not in r.data and b"Valid till" in r.data, "expired offers disappear on their own")
r = c.get(f"/specialties/{cardio}")
check(b"ws-hours" in r.data and b"Sat</th>" in r.data and b"Closed" in r.data, "specialty shows a weekday timing table")
ids = q(lambda: [k.id for k in HealthPackage.query.order_by(HealthPackage.id).limit(2)])
r = c.get(f"/packages/compare?id={ids[0]}&id={ids[1]}")
check(r.status_code == 200 and b"ws-cmp" in r.data and b"yes" in r.data, "two packages are compared side by side")
check(c.get(f"/packages/compare?id={ids[0]}").status_code == 302, "comparing needs at least 2 packages")
check(b'name="id"' in c.get("/packages").data, "packages page has compare checkboxes")
check(b"Showing 1 / 1" in c.get("/doctors").data, "doctors list shows how many are shown")

print("18. Lab workflow: sample number, sign-off, amendment, AI explanation")
from hms.views.lab import auto_flag  # noqa: E402
check(auto_flag("145", "70 - 110") == "High" and auto_flag("60", "70-110") == "Low" and auto_flag("90", "70 to 110") == ""
      and auto_flag("Negative", "Negative") is None, "auto flag reads numeric results against the normal range")
login("admin", "Secure2026pass")
post(f"/admin/users/{lab_user.id}", action="save", name=lab_user.name, role="lab")  # technician, not a signatory
doc_user = q(lambda: User.query.filter_by(username="d001").one())
post(f"/admin/users/{doc_user.id}", action="save", name=doc_user.name, role="doctor", department_id=doc_user.department_id or "",
     consult_fee="600", show_on_website="1", lab_signatory="1")
with app.app_context():
    lt = LabTest.query.filter_by(code="CBC").one()
    lt.normal_range, lt.unit = "4000 - 11000", "/cumm"
    v = db.session.get(Visit, vid3)
    o1 = LabOrder(visit_id=v.id, patient_id=v.patient_id, test_id=lt.id, ordered_by=doc_user.id)
    o2 = LabOrder(visit_id=v.id, patient_id=v.patient_id, test_id=lt.id, ordered_by=doc_user.id)
    db.session.add_all([o1, o2])
    db.session.commit()
    o1, o2 = o1.id, o2.id
login("l001", pw["l001"])
r = post(f"/lab/{o1}/collect")
sno = q(lambda: db.session.get(LabOrder, o1).sample_no)
check(sno.startswith("S") and sno.encode() in r.data, "collecting a sample gives it a sample number")
r = post(f"/lab/{o1}/reject", reason="Haemolysed")
check(q(lambda: (db.session.get(LabOrder, o1).status, db.session.get(LabOrder, o1).rejected_reason)) == ("ordered", "Haemolysed"),
      "a haemolysed sample is rejected and goes back to be collected again")
post(f"/lab/{o1}/collect")
r = post(f"/lab/{o1}/report", result="15200", flag="auto", sign="1")
o = q(lambda: db.session.get(LabOrder, o1))
check(o.status == "resulted" and o.flag == "High", "technician's result is flagged High automatically and waits for sign-off")
check(c.get(f"/print/lab/{vid3}?order={o1}").status_code == 404, "an unsigned result cannot be printed")
check(c.post(f"/lab/{o1}/sign", data={"csrf": csrf()}).status_code == 403, "a technician cannot sign off")
login("d001", pw["d001"])
check(b"preliminary" in c.get(f"/visits/{vid3}").data, "the doctor sees the result marked preliminary")
r = post(f"/lab/{o1}/sign", action="back", note="")
check(b"Write why" in r.data, "sending back needs a reason")
post(f"/lab/{o1}/sign", action="sign", note="Reactive leucocytosis likely")
o = q(lambda: db.session.get(LabOrder, o1))
check(o.status == "reported" and o.reported_by == doc_user.id, "the pathologist signs off the report")
r = c.get(f"/print/lab/{vid3}?order={o1}")
check(r.status_code == 200 and sno.encode() in r.data and doc_user.name.encode() in r.data and b"Reactive leucocytosis" in r.data,
      "printed report shows the sample number, who signed it and the comment")
r = post(f"/lab/{o1}/amend", result="15200", flag="High", reason="no change")
check(b"Nothing changed" in r.data, "an amendment must change something")
post(f"/lab/{o1}/amend", result="25200", flag="Critical", reason="Typing error, rechecked on analyser")
o = q(lambda: db.session.get(LabOrder, o1))
check(o.result == "25200" and "'15200' High -> '25200' Critical" in o.amend_log and o.amended_at, "amendment keeps the old value and the reason")
check(b"AMENDED" in c.get(f"/print/lab/{vid3}?order={o1}").data, "the printed report says it was amended")
check(b"25200" in c.get("/ipd/alerts").data, "an amended critical value raises a new alert")
login("l001", pw["l001"])
post(f"/lab/{o2}/collect")
post(f"/lab/{o2}/report", result="3000", flag="Critical")
check(q(lambda: db.session.get(LabOrder, o2).status) == "resulted", "a critical result is saved before sign-off")
login("n001", pw["n001"])
check(b"3000" in c.get("/ipd/alerts").data and b"preliminary" in c.get("/ipd/alerts").data, "a critical value alerts at once, before sign-off")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
login("d001", pw["d001"])
calls.clear()
mode.update(stop="end_turn", text="1. Marked leucocytosis. 2. Consider infection. 3. Repeat CBC with smear.")
r = post(f"/lab/{o1}/explain")
check(b"Consider infection" in r.data, "doctor gets an AI explanation of the abnormal result")
sent = calls[-1]["messages"][0]["content"]
check("Asha" not in sent and "9811111111" not in sent and "25200" in sent, "the AI gets the result but not the name or phone")
check(sno not in sent and "UH" not in sent, "no sample number or UHID is sent to the AI")
check(q(lambda: AIConsult.query.filter_by(lab_order_id=o1).count()) == 1, "the AI explanation is stored with the lab order")
login("l001", pw["l001"])
check(c.get(f"/lab/{o1}/explain").status_code == 403, "only doctors can ask the AI about results")

print("19. Billing: finalise, approvals, credit notes, refunds, missed charges")
from hms.models import BillAdjustment, BillItem  # noqa: E402
b3 = q(lambda: Bill.query.filter_by(visit_id=vid3).one().id)
login("admin", "Secure2026pass")
post(f"/admin/users/{uid}", action="toggle")  # the billing user was deactivated in the security tests
login("b001", pw["b001"])
r = c.get(f"/billing/{b3}/check")
check(b"Complete blood count" in r.data and b"has no charge" in r.data, "missed-charge check finds tests done but not billed")
before = q(lambda: db.session.get(Bill, b3).total)
missing = q(lambda: [x.id for x in LabOrder.query.filter_by(visit_id=vid3).all()
                     if not BillItem.query.filter_by(ref_type="lab_order", ref_id=x.id).first()])
post(f"/billing/{b3}/add-missed", kind="lab", id=missing[0])
check(q(lambda: db.session.get(Bill, b3).total) > before, "billing adds the missed test charge")
r = post(f"/billing/{b3}/add-missed", kind="lab", id=missing[0])
check(b"no longer missing" in r.data, "the same missed charge cannot be added twice")
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"possible_missed_charges": [
    {"service_code": "SRV-DRS", "quantity": 2, "evidence": "dressing done twice", "confidence": "high"},
    {"service_code": "MADE-UP", "quantity": 1, "evidence": "x", "confidence": "low"}], "other_observations": ["Check duplicate CBC"]}))
r = post(f"/billing/{b3}/check")
check(b"Wound dressing" in r.data and b"MADE-UP" not in r.data and b"Check duplicate CBC" in r.data,
      "AI bill check suggests only services from the hospital's own list")
sent = calls[-1]["messages"][0]["content"]
bill_no = q(lambda: db.session.get(Bill, b3).number)
check("Asha" not in sent and "9811111111" not in sent and bill_no not in sent and "SRV-DRS" in sent,
      "the bill check sends no name, phone or bill number")
check(calls[-1]["output_config"]["format"]["type"] == "json_schema", "AI bill check uses a fixed answer format")

line = q(lambda: BillItem.query.filter(BillItem.bill_id == b3, BillItem.source == "Lab", BillItem.amount > 0).first())
r = post(f"/billing/{b3}/request", kind="cancel_item", item_id=line.id, reason="no")
check(b"Write the reason" in r.data, "a cancellation needs a proper reason")
post(f"/billing/{b3}/request", kind="cancel_item", item_id=line.id, reason="Test not done, sample not collected")
check(q(lambda: BillAdjustment.query.filter_by(status="pending").count()) == 1 and not q(lambda: db.session.get(BillItem, line.id).reversed),
      "the cancellation waits for approval and the bill is unchanged")
r = post(f"/billing/{b3}/request", kind="cancel_item", item_id=line.id, reason="Test not done, sample not collected")
check(b"already waiting" in r.data, "the same request cannot be sent twice")
r = post(f"/billing/{b3}/finalise")
check(b"waiting for approval" in r.data and q(lambda: db.session.get(Bill, b3).finalised_at) is None, "a bill with pending requests cannot be finalised")
check(c.get("/billing/approvals").status_code == 403, "billing staff cannot approve their own desk's requests")
total_before = q(lambda: db.session.get(Bill, b3).total)
login("m001", pw["m001"])
adj = q(lambda: BillAdjustment.query.filter_by(status="pending").one().id)
r = post(f"/billing/adjustments/{adj}/decide", decision="reject", note="")
check(b"Write why" in r.data, "rejecting needs a note")
post(f"/billing/adjustments/{adj}/decide", decision="approve", note="OK")
check(q(lambda: db.session.get(Bill, b3).total) == total_before - line.amount and q(lambda: db.session.get(BillItem, line.id).reversed),
      "approval adds a cancelling line; the original line is kept")
login("b001", pw["b001"])
pharm = q(lambda: BillItem.query.filter_by(source="Pharmacy").first())
r = post(f"/billing/{pharm.bill_id}/request", kind="cancel_item", item_id=pharm.id, reason="Patient returned medicine")
check(b"pharmacy return" in r.data, "medicine lines are not cancelled at the billing desk")
post(f"/billing/{b3}/finalise")
check(q(lambda: db.session.get(Bill, b3).finalised_at) is not None, "billing finalises the bill")
check(b"Final bill" in c.get(f"/print/bill/{b3}").data, "the printed bill says Final bill")
bal = q(lambda: db.session.get(Bill, b3).balance)
post(f"/billing/{b3}/pay", amount=str(bal), mode="UPI", reference="UPI123")
check(q(lambda: db.session.get(Bill, b3).status) == "paid", "the final bill is paid in full")
r = post(f"/billing/{b3}/request", kind="cancel_bill", reason="Patient left without treatment")
check(b"Refund the payments first" in r.data, "a paid bill cannot be cancelled")
post(f"/billing/{b3}/request", kind="discount", amount="100", reason="Staff family concession")
login("admin", "Secure2026pass")
adj = q(lambda: BillAdjustment.query.filter_by(status="pending").one().id)
post(f"/billing/adjustments/{adj}/decide", decision="approve")
a = q(lambda: db.session.get(BillAdjustment, adj))
check(a.status == "approved" and a.credit_note_no.startswith("CN/"), "a discount on a final bill gets a credit note number")
r = c.get(f"/print/credit-note/{adj}")
check(r.status_code == 200 and b"Credit note" in r.data and b"100.00" in r.data and b"Staff family concession" in r.data, "the credit note prints")
login("b001", pw["b001"])
r = post(f"/billing/{b3}/request", kind="refund", amount="500", mode="Cash", reason="Discount after payment")
check(b"more than the" in r.data, "cannot refund more than the patient paid extra")
post(f"/billing/{b3}/request", kind="refund", amount="100", mode="Cash", reason="Discount after payment")
login("admin", "Secure2026pass")
post("/billing/" + str(b3) + "/request", kind="discount", amount="1", reason="Admin own request test")
own = q(lambda: BillAdjustment.query.filter_by(reason="Admin own request test").one().id)
r = post(f"/billing/adjustments/{own}/decide", decision="approve")
check(b"cannot approve your own" in r.data, "nobody can approve their own request")
login("m001", pw["m001"])
refund_adj = q(lambda: BillAdjustment.query.filter_by(kind="refund").one().id)
post(f"/billing/adjustments/{refund_adj}/decide", decision="approve")
post(f"/billing/adjustments/{own}/decide", decision="reject", note="Not needed")
rp = q(lambda: Payment.query.filter(Payment.bill_id == b3, Payment.amount < 0).one())
check(rp.amount == Decimal("-100") and rp.number.startswith("RFND/"), "the approved refund is a numbered refund voucher")
login("b001", pw["b001"])
check(b"Refund voucher" in c.get(f"/print/receipt/{rp.id}").data, "the refund voucher prints")
check(q(lambda: db.session.get(Bill, b3).balance) == 0, "after the refund the bill balances to zero")
r = post(f"/billing/{b3}/charge", service_id=srv, qty="1")
check(b"re-opened" in r.data and q(lambda: db.session.get(Bill, b3).finalised_at) is None, "a new charge re-opens a final bill")
check(q(lambda: AuditLog.query.filter(AuditLog.action.like("approve %")).count()) >= 3, "every approval is in the audit log")

print("20. Coded diagnoses (ICD-10) and AI code suggestions")
from hms.models import Diagnosis, IcdCode  # noqa: E402
with app.app_context():
    v = Visit(patient_id=pid, doctor_id=doc_user.id, status="open", complaints="Fever 3 days, body ache",
              diagnosis="Dengue fever with low platelets")
    db.session.add(v)
    db.session.commit()
    dvid = v.id
login("d001", pw["d001"])
check(b"code list is empty" in c.get(f"/visits/{dvid}").data, "the visit screen says when the code list is empty")
login("admin", "Secure2026pass")
check(c.get("/icd/import").status_code == 200, "admin opens the ICD import page")
post("/icd/import", action="sample")
n_sample = q(lambda: IcdCode.query.count())
check(n_sample > 100, "admin loads the sample ICD-10 codes")
csv_data = b"code,title,chapter\nA90,Dengue fever (classical dengue),Infectious\nZ99.9,Dependence on unspecified enabling machine,Factors\nBAD,,x\n"
r = c.post("/icd/import", data={"csrf": csrf(), "dry_run": "1", "file": (io.BytesIO(csv_data), "codes.csv")},
           content_type="multipart/form-data")
check(b"would add" in r.data and q(lambda: IcdCode.query.count()) == n_sample, "a check-only import saves nothing")
r = c.post("/icd/import", data={"csrf": csrf(), "file": (io.BytesIO(csv_data), "codes.csv")}, content_type="multipart/form-data")
check(q(lambda: IcdCode.query.count()) == n_sample + 1 and b"Row 3" in r.data, "import adds new codes and reports bad rows")
check(q(lambda: IcdCode.query.filter_by(code="A90").one().title) == "Dengue fever (classical dengue)", "import updates existing titles")
login("d001", pw["d001"])
rows = c.get("/icd/search?q=dengue").get_json()
check(any(x["code"] == "A90" for x in rows), "doctor searches codes by words")
check(any(x["code"] == "J06.9" for x in c.get("/icd/search?q=J06").get_json()), "doctor searches codes by code")
r = post(f"/visit/{dvid}/dx", code="A90 Dengue fever (classical dengue)")
check(q(lambda: Diagnosis.query.filter_by(visit_id=dvid).one().is_primary), "the first code added is the primary diagnosis")
r = post(f"/visit/{dvid}/dx", code="XYZ.1 made up")
check(b"not in the hospital" in r.data, "a code that is not in the list is refused")
post(f"/visit/{dvid}/dx", code="D69.6")
d2 = q(lambda: Diagnosis.query.filter_by(visit_id=dvid, code="D69.6").one().id)
post(f"/dx/{d2}/primary")
check(q(lambda: Diagnosis.query.filter_by(visit_id=dvid, is_primary=True).one().code) == "D69.6", "doctor changes the primary diagnosis")
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"suggestions": [
    {"code": "A91", "title": "Dengue haemorrhagic fever", "reason": "dengue with low platelets", "primary": True},
    {"code": "R50.9", "title": "Fever", "reason": "fever", "primary": False},
    {"code": "Q99.9", "title": "Not in list", "reason": "x", "primary": False}]}))
r = post(f"/visit/{dvid}/dx/ai")
check(b"Add A91" in r.data and b"not in your code list" in r.data, "AI suggests codes; codes not in the hospital list cannot be added")
sent = calls[-1]["messages"][0]["content"]
check("Asha" not in sent and "9811111111" not in sent and "Dengue fever with low platelets" in sent, "only the de-identified diagnosis text is sent")
post(f"/visit/{dvid}/dx", code="A91", via="ai")
check(q(lambda: Diagnosis.query.filter_by(visit_id=dvid, code="A91").one().via) == "ai", "a code chosen from an AI suggestion is marked")
check(b"Ask AI for suggestions" in c.get(f"/visits/{dvid}").data and q(lambda: AIConsult.query.filter_by(visit_id=dvid, purpose="").count()) == 0,
      "code suggestions do not replace the treatment suggestions panel")
r = c.get(f"/print/prescription/{dvid}")
check(b"ICD-10" in r.data and b"A90" in r.data and b"D69.6" in r.data, "the prescription prints the ICD-10 codes")
post(f"/admission/{adm}/dx", code="A01.0")
r = c.get(f"/print/discharge/{adm}")
check(b"A01.0" in r.data and b"Typhoid" in r.data, "the discharge summary prints the ICD-10 codes")
with app.app_context():
    db.session.get(Visit, dvid).status = "closed"
    db.session.commit()
r = post(f"/visit/{dvid}/dx", code="R51")
check(b"visit is closed" in r.data, "codes cannot be changed on a closed visit")
login("n001", pw["n001"])
check(c.post(f"/visit/{dvid}/dx", data={"csrf": csrf(), "code": "R51"}).status_code == 403, "nurses cannot add diagnosis codes")

print("21. Operation theatre: booking, WHO checklist, operation note, charges")
from hms.models import Surgery, Theatre  # noqa: E402
login("admin", "Secure2026pass")
post("/admin/masters/theatres", code="OT1", name="OT 1 (Main)", active="1")
post("/admin/masters/theatres", code="OT2", name="OT 2", active="1")
post("/admin/masters/services", code="SRV-LAPCHOLE", name="Laparoscopic cholecystectomy", price="45000", gst_rate="0", active="1")
post("/admin/masters/services", code="SRV-GA", name="General anaesthesia", price="8000", gst_rate="0", active="1")
with app.app_context():
    a = Admission.query.filter_by(status="admitted").first()
    if a is None:
        bed = Bed.query.filter_by(status="free", active=True).first()
        a = Admission(patient_id=pid, bed_id=bed.id, doctor_id=doc_user.id, reason="Gallstones")
        bed.status = "occupied"
        db.session.add(a)
        db.session.commit()
    ot_adm, ot_pid = a.id, a.patient_id
    ot1, ot2 = Theatre.query.filter_by(code="OT1").one().id, Theatre.query.filter_by(code="OT2").one().id
    lap = Service.query.filter_by(code="SRV-LAPCHOLE").one().id
    ga = Service.query.filter_by(code="SRV-GA").one().id
    others = [u.id for u in User.query.filter_by(role="doctor").all() if u.id != doc_user.id]
tomorrow = (date.today() + timedelta(days=1)).isoformat()
login("n001", pw["n001"])
check(c.get("/ot/book").status_code == 403, "nurses cannot book surgeries")
check(c.get("/ot/").status_code == 200, "nurses see the OT board")
login("d001", pw["d001"])
form = dict(admission_id=ot_adm, procedure="Laparoscopic cholecystectomy", side="Not applicable", theatre_id=ot1,
            scheduled_at=f"{tomorrow}T09:00", minutes="90", priority="Elective", surgeon_id=doc_user.id, anaesthesia="General",
            service_id=lap, anaesthesia_service_id=ga, pre_op_diagnosis="Symptomatic cholelithiasis")
r = post("/ot/book", **form)
sid = q(lambda: Surgery.query.one().id)
check(b"Surgery booked" in r.data, "doctor books a surgery for an admitted patient")
r = post("/ot/book", **dict(form, scheduled_at=f"{tomorrow}T10:00"))
check(b"Clash" in r.data and q(lambda: Surgery.query.count()) == 1, "a theatre double-booking is refused")
r = post("/ot/book", **dict(form, theatre_id=ot2, scheduled_at=f"{tomorrow}T09:30"))
check(b"surgeon busy" in r.data, "a surgeon cannot be in two theatres at once")
r = post("/ot/book", **dict(form, scheduled_at=f"{tomorrow}T10:00", priority="Emergency", override_reason="Ruptured ectopic, cannot wait"))
check(q(lambda: Surgery.query.count()) == 2, "an emergency can override a clash with a written reason")
emerg = q(lambda: Surgery.query.order_by(Surgery.id.desc()).first().id)
r = c.get(f"/ot/?day={tomorrow}")
check(b"Laparoscopic cholecystectomy" in r.data and b"OT 1 (Main)" in r.data, "the OT board shows the day's list per theatre")
check(b"Consent not recorded" in c.get(f"/ot/{sid}").data, "missing consent is shown")
r = post(f"/ot/{sid}/status", action="start")
check(b"Complete Sign in and Time out" in r.data, "surgery cannot start before the checklist")
login("n001", pw["n001"])
r = post(f"/ot/{sid}/check/time_out", **{f"i{n}": "1" for n in range(7)})
check(b"first" in r.data, "checklist steps must be done in order")
r = post(f"/ot/{sid}/check/sign_in", **{f"i{n}": "1" for n in range(6)}, consent="1")
check(b"Every item must be checked" in r.data, "every checklist item must be ticked")
r = post(f"/ot/{sid}/check/sign_in", **{f"i{n}": "1" for n in range(7)})
check(b"consent is not recorded" in r.data, "sign in needs consent")
post(f"/ot/{sid}/check/sign_in", **{f"i{n}": "1" for n in range(7)}, consent="1")
post(f"/ot/{sid}/check/time_out", **{f"i{n}": "1" for n in range(7)})
check(q(lambda: db.session.get(Surgery, sid).consent) and "time_out" in json.loads(q(lambda: db.session.get(Surgery, sid).checklist)),
      "nurse completes Sign in (with consent) and Time out")
login("d001", pw["d001"])
post(f"/ot/{sid}/status", action="start")
check(q(lambda: db.session.get(Surgery, sid).status) == "in_progress", "surgery starts after Time out")
r = post(f"/ot/{sid}/status", action="complete")
check(b"Complete Sign out" in r.data, "surgery cannot finish before Sign out")
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"post_op_diagnosis": "Chronic calculous cholecystitis", "findings": "Distended GB, multiple stones",
                                              "procedure_details": "1. Pneumoperitoneum created. 2. Four ports. 3. Cystic duct and artery clipped.",
                                              "implants": "None", "complications": "None", "specimen": "Gallbladder to histopathology",
                                              "post_op_orders": "NPO 6 h (standard - confirm)", "blood_loss_ml": 20}))
r = post(f"/ot/{sid}/note/ai", points="lap chole 4 ports GB distended multiple stones, clipped, EBL 20 ml")
check(b"Draft ready" in r.data, "surgeon gets an AI draft of the operation note")
sent = calls[-1]["messages"][0]["content"]
check("Asha" not in sent and doc_user.name not in sent and "lap chole" in sent, "the AI gets the surgeon's points but no patient or staff names")
check(q(lambda: db.session.get(Surgery, sid).note_at) is None, "the AI draft is not saved by itself")
r = c.get(f"/ot/{sid}?use=ai")
check(b"Chronic calculous cholecystitis" in r.data and b"Check every line" in r.data, "the draft fills the form for the surgeon to check")
post(f"/ot/{sid}/note", from_ai="1", pre_op_diagnosis="Symptomatic cholelithiasis", post_op_diagnosis="Chronic calculous cholecystitis",
     findings="Distended GB", procedure_details="1. Four ports. 2. Clipped and divided. 3. GB removed in bag.", blood_loss_ml="20",
     complications="None", specimen="Gallbladder", post_op_orders="NPO 6 h")
s = q(lambda: db.session.get(Surgery, sid))
check(s.note_at and s.note_ai and s.blood_loss_ml == 20, "the surgeon saves the checked note (marked as AI-assisted)")
login("n001", pw["n001"])
post(f"/ot/{sid}/check/sign_out", **{f"i{n}": "1" for n in range(5)})
bill_before = q(lambda: Bill.query.filter_by(admission_id=ot_adm).first().total if Bill.query.filter_by(admission_id=ot_adm).first() else Decimal(0))
post(f"/ot/{sid}/status", action="complete")
check(q(lambda: db.session.get(Surgery, sid).status) == "completed", "surgery completed after Sign out")
check(q(lambda: Bill.query.filter_by(admission_id=ot_adm).one().total) == bill_before + Decimal("53000"),
      "surgery and anaesthesia charges go to the admission bill once")
r = c.get(f"/print/op-note/{sid}")
check(r.status_code == 200 and b"Operation note" in r.data and b"Chronic calculous" in r.data and b"done by" in r.data,
      "the operation note prints with the checklist record")
login("d001", pw["d001"])
r = post(f"/ot/{emerg}/status", action="cancel", reason="")
check(b"Write why" in r.data, "cancelling needs a reason")
post(f"/ot/{emerg}/status", action="cancel", reason="Patient unfit - high potassium")
check(q(lambda: db.session.get(Surgery, emerg).status) == "cancelled", "a surgery is cancelled with a reason")

post("/logout")
c.get("/refer")
r = post("/refer", doctor_name="Dr X", doctor_mobile="9822200000", patient_name="P", patient_mobile="9822200001", department_id=cardio)
check(r.status_code == 200, "the referral form shows its errors without crashing (form re-filled)")

print("22. Insurance / TPA: rate card, package, pre-authorisation, documents, claim, settlement")
from hms.models import ClaimDocument, PayerPackage, PayerRate, PreAuth  # noqa: E402
from hms.billing import bill_for_visit, charge as add_line  # noqa: E402
login("admin", "Secure2026pass")
py = q(lambda: db.session.get(Payer, payer))
post(f"/admin/masters/payers/{payer}", code=py.code, name=py.name, type="TPA", preauth_required="1", active="1",
     documents="Policy card, Discharge summary")
r = post("/admin/masters/payer_rates", payer_id=payer, service_id=srv, rate="200", active="1")
check(q(lambda: PayerRate.query.count()) == 1, "admin adds an insurer rate for a service")
r = post("/admin/masters/payer_rates", payer_id=payer, service_id=srv, lab_test_id=cbc, rate="1", active="1")
check(b"either one service or one lab test" in r.data, "a rate is for one service or one test")
post("/admin/masters/payer_packages", payer_id=payer, code="PKG-FEVER", name="Fever management package", rate="5000", los_days="3", active="1")
check(q(lambda: PayerPackage.query.count()) == 1, "admin adds an insurer package")
with app.app_context():
    from flask import g as _g
    _g.user = db.session.get(User, doc_user.id)
    v = Visit(patient_id=pid, doctor_id=doc_user.id, status="open", complaints="High fever", diagnosis="Typhoid fever")
    db.session.add(v)
    db.session.flush()
    ib = bill_for_visit(v)
    add_line(ib, "Service", "ECG", 1, 250, "service", srv)
    add_line(ib, "Consultation", "Consultation", 1, 600, "visit", v.id)
    db.session.commit()
    ibid, ivid = ib.id, v.id
login("b001", pw["b001"])
post(f"/claims/bill/{ibid}/payer", payer_id=payer, policy_no="POL-777", member_id="M-1")
check(q(lambda: db.session.get(Bill, ibid).payer_id) == payer, "billing sets the insurer and policy on the bill")
r = c.get(f"/claims/bill/{ibid}")
check(r.status_code == 200 and b"Apply insurer rates" in r.data and b"must fix" in r.data, "insurance desk shows rate differences and open problems")
before = q(lambda: db.session.get(Bill, ibid).total)
post(f"/claims/bill/{ibid}/rates")
check(q(lambda: db.session.get(Bill, ibid).total) == before - 50, "existing lines are re-priced at the insurer's rate")
post(f"/claims/bill/{ibid}/rates")
check(q(lambda: db.session.get(Bill, ibid).total) == before - 50, "re-pricing twice changes nothing")
post(f"/billing/{ibid}/charge", service_id=srv, qty="1")
check(q(lambda: BillItem.query.filter_by(bill_id=ibid).order_by(BillItem.id.desc()).first().unit_price) == Decimal("200"),
      "new charges use the insurer's rate automatically")
post(f"/claims/bill/{ibid}/preauth", kind="Initial", requested_amount="6000", procedure="Medical management of typhoid")
pa = q(lambda: PreAuth.query.one().id)
r = post(f"/claims/preauth/{pa}", status="Submitted", justification="")
check(b"Write the medical justification" in r.data, "a pre-auth cannot be submitted without a justification")
calls.clear()
mode.update(stop="end_turn", text="Patient presented with high-grade fever for 5 days. [please add: Widal / blood culture result]. Admission needed for IV antibiotics.")
r = post(f"/claims/preauth/{pa}/ai")
p_ = q(lambda: db.session.get(PreAuth, pa))
check(p_.justification_ai and "please add" in p_.justification, "AI drafts the pre-auth justification and marks what is missing")
sent = calls[-1]["messages"][0]["content"]
check("Asha" not in sent and "POL-777" not in sent and "9811111111" not in sent, "no name, phone or policy number is sent to the AI")
post(f"/claims/preauth/{pa}", status="Submitted", justification=p_.justification.replace("[please add: Widal / blood culture result]", "Widal positive."))
post(f"/claims/preauth/{pa}", status="Approved", approved_amount="4500", ref_no="PA-99")
p_ = q(lambda: db.session.get(PreAuth, pa))
check(p_.status == "Partially approved" and p_.approved_amount == Decimal("4500"), "an approval below the request is recorded as partial")
items = q(lambda: [i.id for i in BillItem.query.filter(BillItem.bill_id == ibid, BillItem.amount > 0, BillItem.ref_type != "rate_adj").all()])
post(f"/claims/bill/{ibid}/package", package_id=q(lambda: PayerPackage.query.one().id), item=items)
pk_id, tot = q(lambda: (db.session.get(Bill, ibid).package_id, db.session.get(Bill, ibid).total))
check(pk_id and tot == Decimal("5000"), "applying the package replaces the covered charges with the package rate")
r = post(f"/claims/bill/{ibid}/docs", doc_type="Policy / e-card")
check(b"Choose a file" in r.data, "upload needs a file")
r = c.post(f"/claims/bill/{ibid}/docs", data={"csrf": csrf(), "doc_type": "Policy / e-card", "file": (io.BytesIO(b"<html>x</html>"), "x.pdf")},
           content_type="multipart/form-data", follow_redirects=True)
check(b"Only PDF" in r.data, "a file that is not a real PDF / image is refused")
c.post(f"/claims/bill/{ibid}/docs", data={"csrf": csrf(), "doc_type": "Policy / e-card", "file": (io.BytesIO(b"%PDF-1.4 test"), "card.pdf")},
       content_type="multipart/form-data")
did = q(lambda: ClaimDocument.query.one().id)
check(c.get(f"/claims/doc/{did}").data.startswith(b"%PDF"), "billing opens the uploaded document")
post(f"/billing/{ibid}/finalise")
r = post(f"/claims/bill/{ibid}/claim", action="submit")
check(b"Document missing: Discharge summary" in r.data and q(lambda: db.session.get(Bill, ibid).claim_status) == "Prepared",
      "a claim with a missing required document cannot be submitted")
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"ready_to_submit": False, "missing_documents": ["Discharge summary"],
    "risks": [{"issue": "Bill above approved amount", "severity": "high", "fix": "Request enhancement"}], "likely_non_payable": ["Registration fee"]}))
r = post(f"/claims/bill/{ibid}/ai-check")
check(b"Bill above approved amount" in r.data and b"Registration fee" in r.data, "AI pre-check lists rejection risks and non-payable items")
check("POL-777" not in calls[-1]["messages"][0]["content"] and "Asha" not in calls[-1]["messages"][0]["content"], "the claim pre-check is de-identified")
c.post(f"/claims/bill/{ibid}/docs", data={"csrf": csrf(), "doc_type": "Discharge summary", "file": (io.BytesIO(b"%PDF-1.4 ds"), "ds.pdf")},
       content_type="multipart/form-data")
r = post(f"/claims/bill/{ibid}/claim", action="submit", claim_amount="4500")
check(q(lambda: db.session.get(Bill, ibid).claim_status) == "Submitted", "the claim is submitted once required documents are there")
r = post(f"/claims/bill/{ibid}/payer", payer_id="", policy_no="")
check(b"already submitted" in r.data, "the insurer cannot be changed after submission")
post(f"/claims/bill/{ibid}/claim", action="decision", status="Approved", approved_amount="4200", note="Non-medical items deducted")
check(q(lambda: db.session.get(Bill, ibid).claim_status) == "Partially approved", "the insurer's partial approval is recorded")
post(f"/claims/bill/{ibid}/claim", action="settle", settled_amount="4200", utr="UTR123")
st, bal, bnum = q(lambda: (db.session.get(Bill, ibid).claim_status, db.session.get(Bill, ibid).balance, db.session.get(Bill, ibid).number))
check(st == "Settled" and bal == Decimal("800") and
      q(lambda: Payment.query.filter_by(bill_id=ibid, mode="Insurance").one().amount) == Decimal("4200"),
      "settlement is recorded as an insurance payment; the deduction stays with the patient")
check(bnum.encode() in c.get("/claims/").data, "the claims list shows the claim")
login("n001", pw["n001"])
check(c.get(f"/claims/doc/{did}").status_code == 403, "nurses cannot open claim documents")

print("23. Permission matrix and custom roles")
from hms.models import CustomRole, Permission, PermissionLog  # noqa: E402
login("n001", pw["n001"])
check(c.get("/admin/permissions").status_code == 403, "only the admin can change permissions")
check(c.get("/appointments").status_code == 200, "by default a nurse can open appointments")
login("admin", "Secure2026pass")
check(c.get("/admin/permissions").status_code == 200, "admin opens the permission matrix")
post("/admin/permissions", **{"p:nurse:opd": "0"})
check(q(lambda: Permission.query.filter_by(role="nurse", module="opd").one().level) == 0, "admin sets nurse / appointments to No access")
login("n001", pw["n001"])
r = c.get("/appointments")
check(r.status_code == 403, "the nurse can no longer open appointments")
check(b'href="/appointments"' not in c.get("/ipd/ward").data, "the menu hides what the role cannot open")
login("admin", "Secure2026pass")
post("/admin/permissions", **{"p:nurse:opd": ""})
check(q(lambda: Permission.query.filter_by(role="nurse", module="opd").count()) == 0, "setting back to Default removes the rule")
login("n001", pw["n001"])
check(c.get("/appointments").status_code == 200, "back to the built-in rule")
login("l001", pw["l001"])
check(c.get("/dashboard").status_code == 403, "by default lab staff cannot open the dashboard")
login("admin", "Secure2026pass")
post("/admin/permissions", **{"p:lab:dashboard": "1", "p:pharmacy:billing": "1", "p:billing:billing": "2"})
login("l001", pw["l001"])
check(c.get("/dashboard").status_code == 200, "admin can grant a role access to a module")
login("p001", pw["p001"])
check(c.get("/billing/").status_code == 200, "view access opens the pages")
check(c.post(f"/billing/{ibid}/pay", data={"csrf": csrf(), "amount": "1", "mode": "Cash"}).status_code == 403,
      "view access cannot save anything")
login("b001", pw["b001"])
check(c.get(f"/billing/{ibid}").status_code == 200 and c.post(f"/billing/{ibid}/finalise", data={"csrf": csrf()}).status_code != 403,
      "edit access can save")
login("admin", "Secure2026pass")
post("/admin/permissions", **{"p:billing:dashboard": "1"})
post("/admin/permissions", action="new_role", name="OT nurse", code="ot_nurse", base_role="nurse")
r = post("/admin/permissions", action="new_role", name="Dup", code="ot_nurse", base_role="nurse")
check(b"already used" in r.data, "custom role codes are unique")
post("/admin/permissions", **{"p:ot_nurse:ot": "2", "p:ot_nurse:opd": "0"})
cr = q(lambda: CustomRole.query.filter_by(code="ot_nurse").one().id)
nurse = q(lambda: User.query.filter_by(username="n001").one())
post(f"/admin/users/{nurse.id}", action="save", name=nurse.name, role="nurse", custom_role_id=cr)
check(q(lambda: db.session.get(User, nurse.id).custom_role_id) == cr, "admin gives a nurse the custom role")
r = post(f"/admin/users/{lab_user.id}", action="save", name=lab_user.name, role="lab", lab_signatory="1", custom_role_id=cr)
check(b"different standard role" in r.data and q(lambda: db.session.get(User, lab_user.id).custom_role_id) is None,
      "a custom role can only go to users of its base role")
login("n001", pw["n001"])
check(c.get("/appointments").status_code == 403 and c.get("/ot/").status_code == 200, "the custom role's permissions apply")
check(c.get("/ipd/ward").status_code == 200, "where the custom role is Default, the standard role's rules apply")
check(c.post(f"/admin/permissions", data={"csrf": csrf(), "p:nurse:admin": "3"}).status_code == 403, "nobody but the admin can open Administration")
check(q(lambda: PermissionLog.query.count()) >= 7, "every permission change is in the history")
login("admin", "Secure2026pass")
check(b"OT nurse" in c.get("/admin/permissions").data and b"Approve" in c.get("/admin/permissions").data, "the matrix lists custom roles")
post("/admin/permissions", **{"p:lab:dashboard": "", "p:pharmacy:billing": "", "p:billing:billing": "", "p:billing:dashboard": "",
                               "p:ot_nurse:ot": "", "p:ot_nurse:opd": ""})
post(f"/admin/users/{nurse.id}", action="save", name=nurse.name, role="nurse")

print("24. AI drafts: discharge summary and nursing shift handover")
from hms.models import NursingNote  # noqa: E402
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
login("d001", pw["d001"])
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"final_diagnosis": "Chronic calculous cholecystitis (K80.2)",
    "hospital_course": "Admitted with gallstones. Underwent laparoscopic cholecystectomy. [please add: post-op day 1 status]",
    "discharge_condition": "Stable", "discharge_meds": "Tab Paracetamol 500 mg oral 1-1-1 x 5 days", "discharge_advice": "Soft diet",
    "follow_up": "Surgery OPD after 7 days"}))
r = post(f"/admissions/{ot_adm}/summary/ai")
check(b"Draft ready" in r.data and b"Chronic calculous cholecystitis (K80.2)" in r.data and b"from_ai" in r.data,
      "doctor gets an AI draft of the discharge summary filled into the form")
sent = calls[-1]["messages"][0]["content"]
check("Asha" not in sent and "9811111111" not in sent and "Laparoscopic cholecystectomy" in sent and doc_user.name not in sent,
      "the discharge draft uses the de-identified chart (with the operation) and no names")
check(calls[-1]["output_config"]["format"]["type"] == "json_schema", "the discharge draft has a fixed answer format")
check(q(lambda: db.session.get(Admission, ot_adm).hospital_course) in ("", None) or "please add" not in q(lambda: db.session.get(Admission, ot_adm).hospital_course),
      "the AI draft is not saved by itself")
post(f"/admissions/{ot_adm}/summary", from_ai="1", final_diagnosis="Chronic calculous cholecystitis (K80.2)",
     hospital_course="Admitted with gallstones. Underwent laparoscopic cholecystectomy. Uneventful recovery.",
     discharge_condition="Stable", discharge_meds="Tab Paracetamol 500 mg 1-1-1 x 5 days", discharge_advice="Soft diet", follow_up="OPD 7 days")
check(q(lambda: db.session.get(Admission, ot_adm).summary_ai), "the saved summary is marked as started from an AI draft")
login("n001", pw["n001"])
check(c.post(f"/admissions/{ot_adm}/summary/ai", data={"csrf": csrf()}).status_code == 403, "nurses cannot draft discharge summaries")
calls.clear()
mode.update(stop="end_turn", text=json.dumps({"situation": "URGENT: none. 45 y female, day 2 after lap chole, NEWS2 1.",
    "background": "Gallstones; allergy penicillin.", "assessment": "Vitals stable; paracetamol given 06:00.",
    "recommendation": "Next paracetamol due 14:00; encourage walking."}))
r = post(f"/ipd/{ot_adm}/handover/ai", hours="12")
check(b"SBAR handover drafted" in r.data and b"S - Situation" in r.data and b"R - Recommendation" in r.data,
      "nurse gets an SBAR handover draft in the note box")
check("Asha" not in calls[-1]["messages"][0]["content"] and '"handover_window_hours": 12' in calls[-1]["messages"][0]["content"],
      "the handover uses only the last shift's de-identified chart")
n_before = q(lambda: NursingNote.query.filter_by(admission_id=ot_adm).count())
post(f"/ipd/{ot_adm}/notes", shift="Morning", from_ai="1", note="S - Situation: day 2 after lap chole, stable.\nR - Recommendation: paracetamol due 14:00.")
check(q(lambda: NursingNote.query.filter_by(admission_id=ot_adm).count()) == n_before + 1 and
      q(lambda: NursingNote.query.filter_by(admission_id=ot_adm).order_by(NursingNote.id.desc()).first().ai),
      "the checked handover is saved as the shift note, marked as AI-assisted")
check(b"from AI draft" in c.get(f"/ipd/{ot_adm}").data, "the chart shows which notes came from an AI draft")
check(q(lambda: AIConsult.query.filter_by(admission_id=ot_adm, purpose="").count()) == 0, "the drafts do not replace the treatment suggestions")

print("25. Go-live kit: checklist, restore drill, help, HTTPS header")
from hms.models import Setting  # noqa: E402
login("n001", pw["n001"])
check(c.get("/admin/go-live").status_code == 403, "only the admin opens the go-live checklist")
r = c.get("/help")
check(r.status_code == 200 and b"your role" in r.data and b"NEWS2" in r.data, "every role has a help page, own role first")
check(b'href="/help"' in c.get("/ipd/ward").data, "Help is in everyone's menu")
login("admin", "Secure2026pass")
r = c.get("/admin/go-live")
check(r.status_code == 200 and b"HTTPS switched on" in r.data and b"restore drill" in r.data, "admin sees the go-live checklist")
post("/admin/go-live", action="manual", golive_training="1", golive_dpdp="1")
check(q(lambda: Setting.get("golive_training")) == "1" and q(lambda: Setting.get("golive_urdu")) == "", "manual go-live items are saved")
r = post("/admin/go-live", action="drill")
check(b"Restore drill passed" in r.data, "the restore drill restores the newest backup and the app starts on it")
from hms.golive import last_drill  # noqa: E402
drill = q(last_drill)
check(drill["ok"] and any("integrity" in s["step"] for s in drill["steps"]) and any("version" in s["step"] for s in drill["steps"]),
      "the drill checks integrity and the database version")
check(os.path.exists(os.path.join(TMP, "backups", "restore_drills.log")), "every drill is written to the drill log")
check(b"successful restore drill" in c.get("/admin/go-live").data, "the checklist shows the drill result")
check("Strict-Transport-Security" not in c.get("/admin/go-live").headers, "no HTTPS-only header while running on plain HTTP")

print("26. Doctors list import (one row per doctor, with website profile)")
from openpyxl import Workbook as _WB  # noqa: E402
wbk = _WB()
wsd = wbk.active
wsd.title = "14 Doctors"
heads = ["Full name*", "Username / Employee ID*", "Department*", "Consultation fee* (Rs)", "Qualifications", "Registration no.",
         "Experience (years)", "Languages", "OPD timings", "Mobile", "Head of department", "Show on website", "Can sign lab reports",
         "About (website profile)"]
for j, h in enumerate(heads, start=1):
    wsd.cell(row=2, column=j, value=h)
    wsd.cell(row=3, column=j, value="example")
for i, row in enumerate([["Dr. Import One", "d911", "Cardiology", 900, "MBBS, DM", "MP-9", 20, "English, Urdu",
                          "Mon - Fri | 9am - 1pm; Sat | 9am - 12pm", "", "Yes", "Yes", "No", "Heart doctor."],
                         ["Dr. Wrong Dept", "d912", "Astrology", 100]], start=4):
    for j, v in enumerate(row, start=1):
        wsd.cell(row=i, column=j, value=v)
buf = io.BytesIO()
wbk.save(buf)
login("admin", "Secure2026pass")
r = c.post("/admin/import", data={"csrf": csrf(), "file": (io.BytesIO(buf.getvalue()), "doctors.xlsx")}, content_type="multipart/form-data",
           follow_redirects=True)
dr = q(lambda: User.query.filter_by(username="d911").first())
check(dr is not None and dr.role == "doctor" and dr.consult_fee == Decimal("900") and dr.is_head and dr.languages == "English, Urdu",
      "the doctors sheet creates doctors with fee and website profile")
check(q(lambda: db.session.get(User, dr.id).opd_timings) == "Mon - Fri | 9am - 1pm\nSat | 9am - 12pm", "OPD timings become a timing table")
check(b"Astrology" in r.data and q(lambda: User.query.filter_by(username="d912").count()) == 0, "a doctor with an unknown department is reported, not added")
check(b"d911" in r.data and b"Temp" in r.data, "the import shows each new doctor's temporary password once")
check(b"Dr. Import One" in c.get(f"/doctors/{dr.id}").data, "the imported doctor appears on the website")

print("27. Waiting-room token display")
login("admin", "Secure2026pass")
r = c.get("/admin/settings")
key = re.search(rb'/display/([A-Za-z0-9_\-]+)"', r.data).group(1).decode()
check(b"Waiting-room TV" in r.data and len(key) > 15, "settings shows the waiting-room TV link")
post(f"/admin/users/{dr.id}", action="save", name="Dr. Import One", role="doctor", department_id=dr.department_id, consult_fee="900",
     show_on_website="1", opd_room="Room 7")
with app.app_context():
    p0 = Patient.query.first()
    db.session.add_all([Appointment(patient_id=p0.id, doctor_id=dr.id, date=date.today(), time="09:00", status="in_consult", token=4),
                        Appointment(patient_id=p0.id, doctor_id=dr.id, date=date.today(), time="09:10", status="checked_in", token=5),
                        Appointment(patient_id=p0.id, doctor_id=dr.id, date=date.today(), time="09:20", status="checked_in", token=6)])
    db.session.commit()
    pname = p0.name
post("/logout")
check(c.get("/display/wrong-key").status_code == 404, "the TV page needs the secret link")
r = c.get(f"/display/{key}")
check(r.status_code == 200 and b"OPD" in r.data, "the TV page opens without a login")
data = c.get(f"/display/{key}/data").get_json()
row = next(x for x in data["rows"] if x["doctor"] == "Dr. Import One")
check(row["now"] == 4 and row["next"] == [5, 6] and row["waiting"] == 2 and row["room"] == "Room 7",
      "the TV shows the token now being seen, the next tokens and the room")
check(pname not in json.dumps(data), "no patient names are shown on the TV")
login("admin", "Secure2026pass")
post("/admin/display-link")
check(c.get(f"/display/{key}").status_code == 404, "making a new link switches the old one off")

print("28. Doctor templates (favourite prescriptions)")
from hms.models import RxTemplate  # noqa: E402
with app.app_context():
    v1 = Visit(patient_id=pid, doctor_id=doc_user.id, status="open", complaints="Sore throat", diagnosis="Acute tonsillitis", notes="Warm saline gargles")
    v2 = Visit(patient_id=pid, doctor_id=doc_user.id, status="open", complaints="Sore throat")
    db.session.add_all([v1, v2])
    db.session.commit()
    tv1, tv2 = v1.id, v2.id
login("d001", pw["d001"])
post(f"/visits/{tv1}/rx", item_id=amox, qty="15", days="5", frequency="Three times a day", dose="500 mg")
post(f"/visits/{tv1}/lab", test_id=cbc)
r = post(f"/visits/{tv1}/template/save", name="Tonsillitis - adult")
t = q(lambda: RxTemplate.query.filter_by(name="Tonsillitis - adult").one())
check(t.diagnosis == "Acute tonsillitis" and json.loads(t.medicines)[0]["dose"] == "500 mg" and json.loads(t.tests) == [cbc],
      "doctor saves a visit as a template (diagnosis, advice, medicines, tests)")
r = post(f"/visits/{tv1}/template/save", name="Tonsillitis - adult")
check(b"already have a template" in r.data, "template names are unique per doctor")
r = post(f"/visits/{tv2}/template/apply", template_id=t.id)
check(q(lambda: Prescription.query.filter_by(visit_id=tv2).count()) == 1 and q(lambda: LabOrder.query.filter_by(visit_id=tv2).count()) == 1,
      "applying the template adds the medicines and tests")
check(q(lambda: db.session.get(Visit, tv2).diagnosis) == "Acute tonsillitis" and "saline" in q(lambda: db.session.get(Visit, tv2).notes),
      "the diagnosis and advice are filled in")
check(b"WARNING" in r.data and b"allergy" in r.data.lower(), "safety checks still run (penicillin allergy warning)")
check(q(lambda: BillItem.query.filter_by(ref_type="lab_order", ref_id=LabOrder.query.filter_by(visit_id=tv2).one().id).count()) == 1,
      "tests from a template are billed like any order")
post(f"/visits/{tv2}/template/apply", template_id=t.id)
check(q(lambda: Prescription.query.filter_by(visit_id=tv2).count()) == 1 and q(lambda: LabOrder.query.filter_by(visit_id=tv2).count()) == 1,
      "applying twice does not duplicate medicines or tests")
check(b"Tonsillitis - adult" in c.get("/templates").data, "the doctor sees their templates")
other = q(lambda: User.query.filter_by(username="d911").one())
with app.app_context():
    u = db.session.get(User, other.id)
    u.set_password(GOOD)
    u.must_change_password = False
    db.session.commit()
post("/templates", template_id=t.id, action="share")
login("d911", GOOD)
check(b"Tonsillitis - adult" in c.get("/templates").data, "a shared template is visible to other doctors")
check(b"Stop sharing" not in c.get("/templates").data, "other doctors cannot change someone else's template")

print("29. Hindi / Urdu prescription printout")
login("d001", pw["d001"])
r = c.get(f"/print/prescription/{tv1}?lang=hi")
check(r.status_code == 200 and "दिन में तीन बार".encode() in r.data and "सुबह".encode() in r.data and b"Amoxicillin" in r.data,
      "Hindi prescription: medicine name in English, when-to-take in Hindi, morning/afternoon/night boxes")
r = c.get(f"/print/prescription/{tv1}?lang=ur")
check("دن میں تین بار".encode() in r.data and b'class="loc rtl"' in r.data, "Urdu prescription is written right-to-left")
r = c.get(f"/print/prescription/{tv1}")
check("सुबह".encode() not in r.data and b"How often" in r.data, "the normal printout stays in English")
check(c.get(f"/print/prescription/{tv1}?lang=xx").status_code == 200, "an unknown language falls back to English")
check("हिंदी".encode() in c.get(f"/visits/{tv1}").data, "the visit screen has Hindi and Urdu print buttons")

print("30. Vaccination card and antenatal (ANC) card")
from hms.models import AncVisit, Pregnancy, Vaccination, Vaccine  # noqa: E402
with app.app_context():
    baby = Patient(name="Baby Test", gender="M", dob=date.today() - timedelta(days=80), consent_given=True, phone="9811100099")
    mom = Patient(name="Mother Test", gender="F", dob=date(1995, 5, 5), consent_given=True, phone="9811100098")
    db.session.add_all([baby, mom])
    db.session.flush()
    baby.uhid, mom.uhid = f"UH{baby.id:07d}", f"UH{mom.id:07d}"
    db.session.commit()
    bid, mid = baby.id, mom.id
login("n001", pw["n001"])
r = c.get(f"/patients/{bid}/vaccines")
check(r.status_code == 200 and q(lambda: Vaccine.query.count()) >= 25, "the vaccination schedule is loaded (India UIP starter list)")
check(b"Overdue" in r.data and b"BCG" in r.data, "an 80-day-old with nothing recorded shows birth and 6-week vaccines overdue")
bcg = q(lambda: Vaccine.query.filter_by(code="BCG").one().id)
post(f"/patients/{bid}/vaccines", vaccine_id=bcg, given_on=(date.today() - timedelta(days=79)).isoformat(), batch_no="B123", site="Left arm")
check(q(lambda: Vaccination.query.filter_by(patient_id=bid, vaccine_id=bcg).one().batch_no) == "B123", "the nurse records a vaccine with batch and site")
r = post(f"/patients/{bid}/vaccines", vaccine_id=bcg, given_on=date.today().isoformat())
check(b"already recorded" in r.data, "a vaccine cannot be recorded twice")
r = post(f"/patients/{bid}/vaccines", vaccine_id=q(lambda: Vaccine.query.filter_by(code="OPV1").one().id),
         given_on=(date.today() + timedelta(days=1)).isoformat())
check(b"valid date" in r.data, "a future date is refused")
r = c.get(f"/patients/{bid}/vaccines/print")
check(r.status_code == 200 and b"Vaccination card" in r.data and b"B123" in r.data, "the vaccination card prints")
r = post(f"/patients/{mid}/anc", lmp=(date.today() - timedelta(days=200)).isoformat(), gravida="2", para="1", living="1")
pr = q(lambda: Pregnancy.query.filter_by(patient_id=mid).one())
check(pr.edd == pr.lmp + timedelta(days=280) and b"EDD" in r.data, "registering a pregnancy works out the due date (LMP + 280 days)")
r = post(f"/patients/{mid}/anc", lmp=date.today().isoformat())
check(b"already an active pregnancy" in r.data, "only one active pregnancy per patient")
r = post(f"/anc/{pr.id}/visit", weight="62.5", bp_sys="150", bp_dia="96", hb="9.2", urine_albumin="+", urine_sugar="nil", fhr="140", td_dose="Td-1")
v = q(lambda: AncVisit.query.filter_by(pregnancy_id=pr.id).one())
check("High BP" in v.flags and "Pre-eclampsia" in v.flags and "Anaemia" in v.flags and b"ALERT" in r.data,
      "high BP with urine albumin and low Hb are flagged automatically")
r = c.get(f"/patients/{mid}/anc")
check(b"28w 4d" in r.data and b"G2 P1 L1" in r.data, "the ANC page shows weeks of pregnancy and obstetric history")
check(b"Antenatal card" in c.get(f"/anc/{pr.id}/print").data, "the ANC card prints")
r = post(f"/anc/{pr.id}/close", status="delivered", outcome="")
check(b"write the outcome" in r.data, "closing needs the outcome")
post(f"/anc/{pr.id}/close", status="delivered", outcome="Normal delivery, live male baby 3.1 kg")
check(q(lambda: db.session.get(Pregnancy, pr.id).status) == "delivered", "the pregnancy is closed with the outcome")
login("b001", pw["b001"])
check(c.post(f"/anc/{pr.id}/visit", data={"csrf": csrf()}).status_code == 403, "billing staff cannot write clinical cards")

print("31. Voice dictation (off by default, needs approval)")
login("d001", pw["d001"])
check(b"voice.js" not in c.get(f"/visits/{tv1}").data, "voice dictation is off by default")
login("admin", "Secure2026pass")
r = post("/admin/settings", hospital_name="Test Hospital", voice_enabled="1", voice_approved_by="")
check(b"before switching voice dictation on" in r.data, "voice dictation cannot be switched on without recording who approved it")
post("/admin/settings", hospital_name="Test Hospital", voice_enabled="1", voice_approved_by="Dr M, Medical Director", voice_lang="hi-IN",
     ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
check(q(lambda: AuditLog.query.filter_by(action="voice dictation enabled").count()) == 1, "switching it on is in the audit log")
login("d001", pw["d001"])
r = c.get(f"/visits/{tv1}")
check(b"voice.js" in r.data and b'data-lang="hi-IN"' in r.data, "doctors get the dictate button, in the chosen default language")
login("b001", pw["b001"])
check(b'data-dictate=""' in c.get("/billing/").data, "non-clinical staff do not get dictation (only voice search / commands)")
check(c.get("/static/voice.js").status_code == 200, "the dictation script is served")

print("32. Video consultation")
login("r001", pw["r001"])
tomorrow2 = (date.today() + timedelta(days=2)).isoformat()
r = post("/appointments/new", patient_id=pid, doctor_id=doc_user.id, date=tomorrow2, time="16:00", reason="Follow-up", mode="Video")
check(b"agreed to a teleconsultation" in r.data, "a video appointment needs the patient's teleconsultation consent")
r = post("/appointments/new", patient_id=pid, doctor_id=doc_user.id, date=tomorrow2, time="16:00", reason="Follow-up", mode="Video", tele_consent="1")
va = q(lambda: Appointment.query.filter_by(time="16:00", mode="Video").one())
check(va.tele_consent and len(va.video_room) >= 12 and b"Video consultation booked" in r.data, "reception books a video consultation with a private room")
other_room = q(lambda: Appointment.query.filter(Appointment.mode == "Video").count())
r = c.get(f"/appointments?date={tomorrow2}")
check(b"Send link on WhatsApp" in r.data and b"wa.me/919811111111?text=" in r.data and b"meet.jit.si/HMS-" in r.data, "reception sends the video link to the patient on WhatsApp")
check(q(lambda: db.session.get(Appointment, va.id).video_url).startswith("https://meet.jit.si/HMS-"), "the default video server is Jitsi")
login("admin", "Secure2026pass")
r = post("/admin/settings", hospital_name="Test Hospital", video_server="http://insecure.example", voice_enabled="1", voice_approved_by="Dr M",
         ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
check(b"must start with https" in r.data, "the video server must use https")
post("/admin/settings", hospital_name="Test Hospital", video_server="https://video.cmc.local/", voice_enabled="1", voice_approved_by="Dr M",
     ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5")
check(q(lambda: db.session.get(Appointment, va.id).video_url).startswith("https://video.cmc.local/HMS-"), "the hospital can use its own video server")
with app.app_context():
    a = db.session.get(Appointment, va.id)
    vv = Visit(patient_id=a.patient_id, doctor_id=a.doctor_id, appointment_id=a.id, status="open", complaints="Follow-up on video")
    db.session.add(vv)
    db.session.commit()
    vvid = vv.id
login("d001", pw["d001"])
check(b"Start video call" in c.get(f"/visits/{vvid}").data, "the doctor starts the video call from the visit")
check(b"Teleconsultation" in c.get(f"/print/prescription/{vvid}").data, "the prescription says it was a teleconsultation")
check(b"Teleconsultation" not in c.get(f"/print/prescription/{tv1}").data, "in-person prescriptions are not marked")

print("33. Patient messages (confirmation, reminder, report ready)")
from hms.models import Message  # noqa: E402
login("r001", pw["r001"])
d3 = (date.today() + timedelta(days=1)).isoformat()
post("/appointments/new", patient_id=pid, doctor_id=doc_user.id, date=d3, time="17:30", reason="Check-up")
ap = q(lambda: Appointment.query.filter_by(time="17:30", date=date.today() + timedelta(days=1)).one())
m = q(lambda: Message.query.filter_by(kind="confirm", ref_id=ap.id).one())
check(m.status == "queued" and "17:30" in m.text and "Asha" in m.text and "Penicillin" not in m.text,
      "booking makes a confirmation message (time and doctor, no medical details)")
r = c.get("/messages/")
check(b"wa.me/919811111111?text=" in r.data and b"To send" in r.data, "the outbox offers one-click WhatsApp sending")
post(f"/messages/{m.id}/sent")
check(q(lambda: db.session.get(Message, m.id).status) == "sent", "staff mark a message as sent")
before = q(lambda: Message.query.filter_by(kind="reminder").count())
r = post("/messages/reminders")
n1 = q(lambda: Message.query.filter_by(kind="reminder").count())
check(n1 > before and b"reminder(s)" in r.data, "reminders are prepared for tomorrow's appointments")
post("/messages/reminders")
check(q(lambda: Message.query.filter_by(kind="reminder").count()) == n1, "preparing reminders twice does not duplicate them")
with app.app_context():
    pt = db.session.get(Patient, pid)
    pt_name, pt_phone = pt.name, pt.phone
post(f"/patients/{pid}/edit", name=pt_name, phone=pt_phone, gender="F", dob="1990-01-01", allergies="Penicillin", consent="1", no_messages="1")
check(q(lambda: db.session.get(Patient, pid).messages_ok) is False, "a patient can opt out of messages")
post("/appointments/new", patient_id=pid, doctor_id=doc_user.id, date=d3, time="18:00", reason="Check-up")
ap2 = q(lambda: Appointment.query.filter_by(time="18:00", date=date.today() + timedelta(days=1)).one())
check(q(lambda: Message.query.filter_by(ref_type="appointment", ref_id=ap2.id).count()) == 0, "no messages go to a patient who opted out")
post(f"/patients/{pid}/edit", name=pt_name, phone=pt_phone, gender="F", dob="1990-01-01", allergies="Penicillin", consent="1")
with app.app_context():
    vr = Visit(patient_id=pid, doctor_id=doc_user.id, status="open", complaints="test")
    db.session.add(vr)
    db.session.flush()
    lo = LabOrder(visit_id=vr.id, patient_id=pid, test_id=cbc, ordered_by=doc_user.id, status="collected", sample_no="S1")
    db.session.add(lo)
    db.session.commit()
    vrid, loid = vr.id, lo.id
login("d001", pw["d001"])
with app.app_context():
    o = db.session.get(LabOrder, loid)
    o.status, o.result, o.result_at = "resulted", "13.2", datetime.now()
    db.session.commit()
post(f"/lab/{loid}/sign", action="sign")
rm = q(lambda: Message.query.filter_by(kind="report", ref_type="visit", ref_id=vrid).first())
check(rm is not None and "report is ready" in rm.text and "13.2" not in rm.text, "'report ready' is prepared when every test is signed off - without the result")
login("admin", "Secure2026pass")
r = post("/admin/settings", hospital_name="Test Hospital", sms_provider="http", sms_url="http://insecure.example/send?to={to}",
         ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5", voice_enabled="1", voice_approved_by="Dr M")
check(b"must start with https" in r.data, "the SMS gateway must use https")

print("34. Patient portal (mobile + one-time SMS code)")
from hms.models import PortalOtp  # noqa: E402
sms_out = []
post("/logout")
check(b"not available yet" in c.get("/my/").data, "the portal is off until the admin switches it on and SMS works")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", portal_enabled="1", ai_enabled="1", ai_approved_by="Dr M, Medical Director",
     ai_model="claude-opus-5-5", voice_enabled="1", voice_approved_by="Dr M")
post("/logout")
check(b"not available yet" in c.get("/my/").data, "switched on but no SMS gateway: still off (the code could not reach the patient)")
app.config["OTP_SENDER"] = lambda mobile, text: sms_out.append((mobile, text)) or True
pc = app.test_client()


def pcsrf():
    with pc.session_transaction() as s:
        return s.get("csrf", "")


pc.get("/my/login")
r = pc.post("/my/login", data={"csrf": pcsrf(), "mobile": "98111 11111"}, follow_redirects=True)
check(b"6-digit code has been sent" in r.data and len(sms_out) == 1 and sms_out[0][0] == "9811111111", "a registered mobile gets an SMS code")
code = re.search(r"code is (\d{6})", sms_out[0][1]).group(1)
check(q(lambda: PortalOtp.query.order_by(PortalOtp.id.desc()).first().code_hash) != code, "only a hash of the code is stored")
r = pc.post("/my/login", data={"csrf": pcsrf(), "mobile": "9811111111", "code": "000000" if code != "000000" else "111111"}, follow_redirects=True)
check(b"Wrong code" in r.data, "a wrong code is refused")
r = pc.post("/my/login", data={"csrf": pcsrf(), "mobile": "9811111111", "code": code}, follow_redirects=True)
check(b"My records" in r.data and b"Asha Test" in r.data and b"Prescription" in r.data, "the patient logs in and sees their records")
pv = q(lambda: Visit.query.filter_by(patient_id=pid).first().id)
check(pc.get(f"/my/prescription/{pv}").status_code == 200, "the patient downloads their prescription")
with app.app_context():
    ov = Visit(patient_id=bid, doctor_id=doc_user.id, status="closed", complaints="other patient")
    db.session.add(ov)
    db.session.commit()
    other_visit = ov.id
check(pc.get(f"/my/prescription/{other_visit}").status_code == 404, "a patient cannot open someone else's records")
check(pc.get("/patients/").status_code == 302, "the portal login does not open staff pages")
n = len(sms_out)
pc2 = app.test_client()
pc2.get("/my/login")
with pc2.session_transaction() as s:
    t2 = s.get("csrf", "")
r = pc2.post("/my/login", data={"csrf": t2, "mobile": "9000000000"}, follow_redirects=True)
check(b"If this mobile number is registered" in r.data and len(sms_out) == n, "an unknown number gets the same answer and no SMS (no hint who is a patient)")
for _ in range(3):
    pc2.post("/my/login", data={"csrf": t2, "mobile": "9811111111"})
r = pc2.post("/my/login", data={"csrf": t2, "mobile": "9811111111"}, follow_redirects=True)
check(b"Too many codes" in r.data, "codes are limited to 3 per mobile per hour")
check(q(lambda: AuditLog.query.filter(AuditLog.action.like("portal %")).count()) >= 3, "portal logins and downloads are in the audit log")
pc.post("/my/logout", data={"csrf": pcsrf()})
check(pc.get("/my/").status_code == 302, "after logout the records are closed")
app.config.pop("OTP_SENDER")

print("35. Online payment links (Razorpay, simulated)")
from hms.models import PaymentLink  # noqa: E402
rz = {"calls": [], "paid": 0, "status": "created"}


def fake_razorpay(method, path, body):
    rz["calls"].append((method, path, body))
    if method == "POST" and path == "/payment_links":
        return {"id": "plink_TEST1", "short_url": "https://rzp.io/i/test1", "status": "created", "amount": body["amount"]}
    if method == "GET" and path == "/payment_links/plink_TEST1":
        return {"id": "plink_TEST1", "status": rz["status"], "amount_paid": rz["paid"],
                "payments": [{"payment_id": "pay_ABC", "status": "captured", "amount": rz["paid"]}] if rz["paid"] else None}
    raise RuntimeError("unexpected call")


login("b001", pw["b001"])
check(b"Send payment link" not in c.get(f"/billing/{b3}").data, "online payment is hidden until it is set up")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", online_pay_enabled="1", ai_enabled="1", ai_approved_by="Dr M, Medical Director",
     ai_model="claude-opus-5-5", voice_enabled="1", voice_approved_by="Dr M")
app.config["RAZORPAY_CLIENT"] = fake_razorpay
login("b001", pw["b001"])
bal = q(lambda: db.session.get(Bill, b3).balance)
r = post(f"/billing/{b3}/paylink", amount=str(bal + 1))
check(b"between 1 and the balance" in r.data, "a payment link cannot be for more than the balance")
r = post(f"/billing/{b3}/paylink", amount=str(bal))
body = [x for x in rz["calls"] if x[0] == "POST"][-1][2]
check(b"rzp.io/i/test1" in r.data and body["amount"] == int(bal * 100) and body["currency"] == "INR" and body["notify"]["sms"] is False,
      "billing creates a payment link for the balance (amount in paise)")
check(q(lambda: Message.query.filter_by(ref_type="paylink").count()) == 1, "the link goes to the outbox for WhatsApp")
rz.update(status="paid", paid=int(bal * 100))
r = post(f"/billing/{b3}/paylink/check")
op = q(lambda: Payment.query.filter_by(bill_id=b3, mode="Online").all())
check(len(op) == 1 and op[0].amount == bal and "plink_TEST1" in op[0].reference and b"received and recorded" in r.data,
      "after Razorpay confirms, the payment is recorded with its Razorpay reference")
check(q(lambda: db.session.get(Bill, b3).balance) == 0, "the bill balance is cleared")
post(f"/billing/{b3}/paylink/check")
check(q(lambda: Payment.query.filter_by(bill_id=b3, mode="Online").count()) == 1, "checking again never records the payment twice")
ob = q(lambda: next(x.id for x in Bill.query.filter(Bill.status == "open").all() if x.balance >= 1))
post(f"/billing/{ob}/pay", amount="1", mode="Online")
check(q(lambda: Payment.query.filter_by(mode="Online").count()) == 1
      and q(lambda: Payment.query.filter_by(bill_id=ob).order_by(Payment.id.desc()).first().mode) == "Cash",
      "staff cannot record an 'Online' payment by hand (it is saved as Cash)")
app.config.pop("RAZORPAY_CLIENT")

print("36. Offsite backup copies and copy-database")
from hms.backup import offsite_status, run_backup  # noqa: E402
from hms.golive import checks as golive_checks  # noqa: E402
off_ok = os.path.join(TMP, "offsite")
gone = next(d for d in "QRSTUVWXYZ" if not os.path.exists(d + ":\\")) + ":\\HMS-offsite"
app.config.update(OFFSITE_DIRS=[off_ok, gone], OFFSITE_KEEP=2)
with app.app_context():
    paths = []
    for _ in range(3):
        paths.append(run_backup(app))
        import time
        time.sleep(1.1)  # backup file names have one-second resolution
    st = offsite_status(app)
    copies = sorted(os.listdir(off_ok))
    check(st[off_ok]["ok"] and copies == sorted(os.path.basename(x) for x in paths[-2:]),
          "the backup is copied offsite and only the newest copies are kept")
    with open(paths[-1], "rb") as f1, open(os.path.join(off_ok, os.path.basename(paths[-1])), "rb") as f2:
        check(f1.read() == f2.read(), "the offsite copy is identical to the backup")
    check(not st[gone]["ok"] and "not connected" in st[gone]["error"] and os.path.exists(paths[-1]),
          "an unplugged USB drive is reported but never stops the main backup")
    row = next(x for x in golive_checks(app) if x["item"].startswith("An offsite copy"))
    check(row["ok"] and "FAILED" in row["fix"], "the go-live checklist shows the offsite result per folder")
    app.config.update(OFFSITE_DIRS=[])
from hms.dbcopy import copy_database  # noqa: E402
with app.app_context():
    try:
        copy_database(db.metadata, app.config["SQLALCHEMY_DATABASE_URI"], "sqlite:///" + os.path.join(TMP, "empty.db").replace("\\", "/"))
        refused = False
    except RuntimeError as e:
        refused = "no tables" in str(e)
    check(refused, "copy-database refuses a target without the tables (migrations first)")

print("37. ABDM phase 1: ABHA / HPR / HFR identifiers and readiness")
login("admin", "Secure2026pass")
r = post("/patients/new", name="Abha Test", phone="9822222222", gender="M", dob="1980-05-05", consent="1", abha="12 3456 7890")
check(b"must have 14 digits" in r.data, "a short ABHA number is refused")
r = post("/patients/new", name="Abha Test", phone="9822222222", gender="M", dob="1980-05-05", consent="1",
         abha="12345678901234", abha_address="Abha.Test@ABDM")
pa = q(lambda: Patient.query.filter_by(phone="9822222222").first())
check(pa and pa.abha == "12-3456-7890-1234" and pa.abha_address == "abha.test@abdm", "ABHA number and address are saved in the standard format")
r = post("/patients/new", name="Other Person", phone="9833333333", gender="F", dob="1985-01-01", consent="1", abha="12-3456-7890-1234")
check(b"already on patient" in r.data and q(lambda: Patient.query.filter_by(phone="9833333333").count()) == 0,
      "the same ABHA number cannot be put on two patients")
r = post("/patients/new", name="Other Person", phone="9833333333", gender="F", dob="1985-01-01", consent="1", abha_address="bad address")
check(b"ABHA address looks wrong" in r.data, "a wrongly written ABHA address is refused")
check(b"Abha Test" in c.get("/patients/?q=abha.test@").data, "patients can be found by ABHA address")
old_id = q(lambda: Patient.query.filter(Patient.id != pa.id).first().id)
with app.app_context():
    op = db.session.get(Patient, old_id)
    op.abha = "12345"  # entered before the format check
    db.session.commit()
r = post(f"/patients/{old_id}/edit", name=q(lambda: db.session.get(Patient, old_id).name), phone=q(lambda: db.session.get(Patient, old_id).phone),
         consent="1", abha="12345", address="new address")
check(q(lambda: db.session.get(Patient, old_id).address) == "new address", "an older ABHA entry does not block editing other details")
r = c.get("/admin/abdm")
check(r.status_code == 200 and b"ABHA numbers to correct" in r.data and b"not yet verified" in r.data, "the ABDM page lists old ABHA entries to correct")
doc_id = q(lambda: User.query.filter_by(role="doctor").first().id)
r = c.get(f"/admin/users/{doc_id}")
check(b'name="hpr_id"' in r.data, "the user form has the HPR ID field")
post("/admin/settings", hospital_name="Test Hospital", abdm_hfr_id="IN 1234", abdm_public_url="http://x", ai_enabled="1",
     ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5", voice_enabled="1", voice_approved_by="Dr M")
check(q(lambda: Setting.get("abdm_hfr_id")) != "IN1234", "an ABDM callback address without https is refused")
post("/admin/settings", hospital_name="Test Hospital", abdm_hfr_id="IN 1234", abdm_public_url="", abdm_privacy_ok="1", abdm_privacy_by="",
     ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5", voice_enabled="1", voice_approved_by="Dr M")
check(q(lambda: Setting.get("abdm_hfr_id")) == "IN1234" and q(lambda: Setting.get("abdm_privacy_ok")) == "0",
      "the HFR ID is saved; the privacy confirmation needs a name")
check(b"IN1234" in c.get("/admin/abdm").data, "the readiness page shows the HFR ID")

print("38. Clinical lead desk")
login("admin", "Secure2026pass")
r = c.get("/clinical-lead/")
check(b"No clinical lead named yet" in r.data, "the desk shows that no clinical lead is named (never assumed)")
d1 = q(lambda: User.query.filter_by(username="d001").one().id)
post("/clinical-lead/", action="set_lead", lead_id=str(d1))
check(q(lambda: Setting.get("clinical_lead_id")) == str(d1), "the admin names the clinical lead")
r = post("/clinical-lead/", sign="interactions")
check(r.status_code == 403, "the admin cannot sign off clinical lists")
login("b001", pw["b001"])
check(c.get("/clinical-lead/").status_code == 403, "billing staff cannot open the clinical lead desk")
login("d001", pw["d001"])
r = c.get("/clinical-lead/")
check(r.status_code == 200 and b"I have reviewed this" in r.data and b"not reviewed" in r.data, "the clinical lead sees the lists to sign off")
r = post("/clinical-lead/", sign="interactions", note="checked with pharmacist")
check(b"review recorded" in r.data and b"checked with pharmacist" in r.data, "the clinical lead signs off a list with a comment")
check(q(lambda: AuditLog.query.filter_by(action="clinical review").count()) == 1, "the sign-off is in the audit log")
with app.app_context():
    db.session.add(DrugInteraction(generic_a="Testdrug A", generic_b="Testdrug B", severity="Major", note="test"))
    db.session.commit()
check(b"changed since review" in c.get("/clinical-lead/").data, "a list changed after sign-off is flagged for review again")
login("admin", "Secure2026pass")
row = q(lambda: next(x for x in golive_checks(app) if x["item"].startswith("A clinical lead")))
check(row["ok"], "the go-live checklist shows the clinical lead is named")

print("39. More AI helpers: patient explanation, tidy note, website message themes, stock forecast")
app.config["AI_CLIENT_FACTORY"] = FakeClient
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5",
     voice_enabled="1", voice_approved_by="Dr M")
pv = q(lambda: db.session.get(Visit, vid3).patient)
mode.update(stop="end_turn", text=json.dumps({"about_illness": "आपको वायरल बुखार है।", "medicines": [
    {"medicine": "Paracetamol 500 mg", "how_to_take": "1 गोली दिन में 3 बार, 3 दिन", "why": "बुखार के लिए"}],
    "tests": "", "advice": "खूब पानी पिएं।", "warning_signs": ["खून बहना"], "follow_up": "3 दिन बाद आएं।"}, ensure_ascii=False))
login("d001", pw["d001"])
check(b"Explain to patient (AI)" in c.get(f"/visits/{vid3}").data, "the visit page offers the AI patient explanation")
r = post(f"/ai/explain/visit/{vid3}", lang="hi")
sent = json.dumps(calls[-1]["messages"], ensure_ascii=False)
check("आपको वायरल बुखार है" in r.data.decode() and "simple Hindi" in calls[-1]["system"], "the explanation is drafted in Hindi for the doctor to check")
check(pv.name not in sent and pv.uhid not in sent and pv.phone not in sent, "the explanation request has no name, UHID or phone")
cid = q(lambda: AIConsult.query.filter_by(purpose="explain:hi").order_by(AIConsult.id.desc()).first().id)
r = post(f"/ai/explain/{cid}/print", text="checked text")
check(b"tick" in r.data and b"checked text" not in r.data, "it cannot be printed until the doctor ticks that they checked it")
r = post(f"/ai/explain/{cid}/print", text="आपको वायरल बुखार है। (corrected)", checked="1")
check("(corrected)" in r.data.decode() and b"checked by" in r.data, "the doctor's corrected text is printed, marked as checked")
mode.update(text=json.dumps({"note": "Complaints: fever 3 days.\nFindings: BP 120/80.", "unclear": ["'bukhar' read as fever"]}))
r = post("/ai/tidy", text=f"pt {pv.name} c/o bukhar 3 din, bp 120/80, call 9876543210", target=f"visit:{vid3}")
sent = json.dumps(calls[-1]["messages"], ensure_ascii=False)
check(r.status_code == 200 and r.get_json()["note"].startswith("Complaints") and "9876543210" not in sent and pv.name not in sent,
      "a rough note is tidied, with the patient's name and phone number removed before sending")
r = post("/ai/tidy", text="short", target=f"visit:{vid3}")
check(r.status_code == 400, "an empty note is not sent to the AI")
check(b"ai_tidy.js" in c.get(f"/visits/{vid3}").data, "doctors get the Tidy with AI button")
login("b001", pw["b001"])
check(post("/ai/tidy", text="some long text here", target=f"visit:{vid3}").status_code == 403, "billing staff cannot use the note tidier")
with app.app_context():
    db.session.add(Enquiry(name="Ramesh Gupta", mobile="9812345678", message="Ramesh Gupta here, waited 2 hours for OPD, call 9812345678"))
    db.session.commit()
mode.update(text=json.dumps({"summary": "Waiting time complaints.", "themes": [{"theme": "OPD waiting", "count": 1, "example": "waited 2 hours"}],
                             "urgent": [], "actions": ["Add a second OPD token counter"]}))
login("admin", "Secure2026pass")
r = post("/ai/feedback", days="30")
sent = json.dumps(calls[-1]["messages"], ensure_ascii=False)
check(b"OPD waiting" in r.data and "Ramesh" not in sent and "9812345678" not in sent, "website messages are grouped into themes without names or phone numbers")
login("p001", pw["p001"])
r = c.get("/pharmacy/forecast")
check(r.status_code == 200 and b"Days of stock left" in r.data and b"Use / day" in r.data, "the pharmacy sees the stock forecast")
check(b"Paracetamol" in r.data or b"No dispensing" in r.data, "the forecast lists the dispensed medicines")
app.config.pop("AI_CLIENT_FACTORY")

print("40. Voice search and voice commands")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5",
     voice_enabled="1", voice_approved_by="Dr M")


def say(text):
    return post("/voice/command", text=text).get_json()


login("r001", pw["r001"])
r = c.get("/patients/")
check(b'id="voice-cmd"' in r.data and b'data-dictate=""' in r.data, "reception gets voice search and commands, but not note dictation")
check("/appointments" in (say("today's appointments")["url"] or ""), "'today's appointments' opens the appointment list")
d = say("tomorrow appointments")
check((date.today() + timedelta(days=1)).isoformat() in (d["url"] or ""), "'tomorrow appointments' opens tomorrow's list")
check("/appointments" in (say("आज के अपॉइंटमेंट")["url"] or ""), "a Hindi command is understood")
check("/patients/new" in (say("new patient")["url"] or ""), "'new patient' opens registration")
check("/pharmacy/" not in (say("stock forecast")["url"] or ""), "a page the user may not open is never offered")
pvx = q(lambda: db.session.get(Visit, vid3).patient)
uh_spoken = "U H " + " ".join(pvx.uhid[2:].lstrip("0"))
d = say(f"{uh_spoken} prescription")
check("prescription" in (d["url"] or ""), "a spoken UHID with 'prescription' opens the latest prescription")
d = say(" ".join(re.sub(r"\D", "", pvx.phone)))
check(d["url"] and f"/patients/{pvx.id}" in d["url"], "a spoken mobile number opens that patient")
d = say("Nobodyknown Personname")
check("No patient found" in d["say"], "an unknown name says no patient was found")
login("p001", pw["p001"])
check("/pharmacy/forecast" in (say("stock forecast")["url"] or ""), "the pharmacist's 'stock forecast' opens the forecast")
check(q(lambda: AuditLog.query.filter_by(action="voice command").count()) >= 7, "voice commands are in the audit log")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5",
     voice_enabled="0", voice_approved_by="Dr M")
login("r001", pw["r001"])
check(post("/voice/command", text="billing").status_code == 400 and b'id="voice-cmd"' not in c.get("/patients/").data,
      "with voice switched off there is no voice button and commands are refused")

print("41. Home services and ambulance (website) and extra specialties (switched off)")
from hms.models import HomeRequest  # noqa: E402
import hms.views.site as site_mod  # noqa: E402
from hms.website_starter import load_more_specialties  # noqa: E402
site_mod.MAX_FORMS_PER_HOUR = 1000  # earlier sections used up the per-computer limit
post("/logout")
check(c.get("/home-services").status_code == 404, "the home services page is hidden until a service is switched on")
check(b"Ambulance" not in c.get("/contact").data, "no ambulance button without an ambulance number")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5",
     home_form="1", home_services=["lab", "medicines", "hack"], home_area="within 10 km", ambulance_number="108")
check(q(lambda: Setting.get("home_services")) == "lab,medicines", "only known home services can be switched on")
post("/logout")
r = c.get("/home-services")
check(r.status_code == 200 and b"Blood test sample collection at home" in r.data and b"Nursing care at home" not in r.data,
      "the website shows only the home services that are switched on")
home = c.get("/").data
check(b"tel:108" in home and b"/home-services" in home,
      "ambulance and care-at-home links show on the website")
post("/home-services", kind="nursing", name="Asha", mobile="9876500011", address="12 Lake Road, Sector 4", consent="1")
check(q(lambda: HomeRequest.query.count()) == 0, "a service that is switched off cannot be requested")
post("/home-services", kind="lab", name="Asha", mobile="9876500011", address="short", consent="1")
check(q(lambda: HomeRequest.query.count()) == 0, "a request needs the full address")
post("/home-services", kind="lab", name="Asha Verma", mobile="9876500011", address="12 Lake Road, Sector 4", pincode="110 001",
     preferred_date=(date.today() + timedelta(days=1)).isoformat(), preferred_time="Morning (7 - 10 am)", details="Fasting sugar, HbA1c",
     consent="1")
hr = q(lambda: HomeRequest.query.first())
check(hr is not None and hr.kind == "lab" and hr.pincode == "110001" and hr.status == "new", "a home sample collection request is saved")
login("r001", pw["r001"])
r = c.get("/staff/requests/")
check(b"Home service requests" in r.data and b"Asha Verma" in r.data, "reception sees home service requests in Online requests")
post(f"/staff/requests/home/{hr.id}/done")
check(q(lambda: db.session.get(HomeRequest, hr.id).status) == "done", "reception marks a home request done")
login("admin", "Secure2026pass")
post("/admin/settings", hospital_name="Test Hospital", ai_enabled="1", ai_approved_by="Dr M, Medical Director", ai_model="claude-opus-5-5",
     home_form="1", ambulance_number="")
post("/logout")
check(c.get("/home-services").status_code == 404 and b"tel:108" not in c.get("/").data,
      "switching everything off hides the page and buttons again")
before = q(lambda: Department.query.filter_by(active=True, show_on_website=True).count())
msg = q(load_more_specialties)
check("SWITCHED OFF" in msg and q(lambda: Department.query.filter_by(code="ONCO").first().active) is False,
      "extra specialties are added switched off")
check(q(lambda: Department.query.filter_by(active=True, show_on_website=True).count()) == before and b"Oncology" not in c.get("/specialties").data,
      "extra specialties do not appear on the website until switched on")
n = q(lambda: Department.query.count())
q(load_more_specialties)
check(q(lambda: Department.query.count()) == n, "loading the extra specialties again adds nothing twice")

print("42. Doctor designation on the website")
login("admin", "Secure2026pass")
doc = q(lambda: User.query.filter_by(username="d001").one())
post(f"/admin/users/{doc.id}", action="save", name=doc.name, role="doctor", department_id=doc.department_id, consult_fee="600",
     qualifications="MBBS, MD Medicine", experience_years="12", opd_timings="Mon - Sat 10am - 2pm", bio="Treats fever and diabetes.",
     designation="  Senior Consultant  ", show_on_website="1", active="1")
check(q(lambda: db.session.get(User, doc.id).designation) == "Senior Consultant", "admin saves the doctor's designation")
check(b'value="Senior Consultant"' in c.get(f"/admin/users/{doc.id}").data, "the designation shows on the doctor's edit page")
post("/logout")
r = c.get(f"/doctors/{doc.id}")
check(r.status_code == 200 and b"Senior Consultant" in r.data, "the designation shows on the doctor's profile page")
check(b"Senior Consultant" in c.get("/doctors").data, "the designation shows on the doctor's card in Find a doctor")
c.get("/lang/ur")
check("سینئر کنسلٹنٹ" in c.get(f"/doctors/{doc.id}").get_data(as_text=True), "a standard designation is shown in Urdu on the Urdu site")
c.get("/lang/en")
login("admin", "Secure2026pass")
post(f"/admin/users/{doc.id}", action="save", name=doc.name, role="doctor", department_id=doc.department_id, consult_fee="600",
     qualifications="MBBS, MD Medicine", experience_years="12", opd_timings="Mon - Sat 10am - 2pm", bio="Treats fever and diabetes.",
     designation="", show_on_website="1", active="1")
post("/logout")
check(b'class="ws-dsg"' not in c.get(f"/doctors/{doc.id}").data, "with no designation nothing extra is shown")

print("43. Time-slot booking: doctor schedule, free slots, held online slots, leave days")
from hms.models import Appointment, AppointmentRequest, DoctorLeave, DoctorSchedule, Patient  # noqa: E402
sd = date.today() + timedelta(days=7)
wd = sd.weekday()
doc = q(lambda: User.query.filter_by(username="d001").one())
login("admin", "Secure2026pass")
r = post(f"/admin/users/{doc.id}", action="schedule", slot_minutes="15", update_timings="1", **{f"s{wd}_1": "10:00", f"e{wd}_1": "11:00"})
check(q(lambda: DoctorSchedule.query.filter_by(doctor_id=doc.id).count()) == 1 and b"Schedule saved" in r.data, "admin saves a doctor's weekly OPD schedule")
check("10:00 - 11:00" in q(lambda: db.session.get(User, doc.id).opd_timings), "the website OPD timings are written from the schedule")
r = post(f"/admin/users/{doc.id}", action="schedule", slot_minutes="15", **{f"s{wd}_1": "10:00", f"e{wd}_1": "11:00", f"s{wd}_2": "10:30", f"e{wd}_2": "12:00"})
check(b"overlap" in r.data and q(lambda: DoctorSchedule.query.filter_by(doctor_id=doc.id).count()) == 1, "overlapping sessions are refused")
r = post(f"/admin/users/{doc.id}", action="schedule", slot_minutes="7", **{f"s{wd}_1": "10:00", f"e{wd}_1": "11:00"})
check(q(lambda: DoctorSchedule.query.filter_by(doctor_id=doc.id).first().slot_minutes) == 15, "only the offered slot lengths are accepted")
post("/logout")
base = q(lambda: Appointment.query.filter(Appointment.doctor_id == doc.id, Appointment.date == sd, Appointment.status != "cancelled").count())
j = c.get(f"/book/slots?doctor={doc.id}&date={sd.isoformat()}").get_json()
check(j["scheduled"] and j["slots"] == ["10:00", "10:15", "10:30", "10:45"] and base == 0, "the website lists the doctor's free 15-minute slots")
check(not c.get(f"/book/slots?doctor={doc.id}&date={(sd + timedelta(days=1)).isoformat()}").get_json()["slots"], "no slots on a day without OPD")
check(not c.get(f"/book/slots?doctor={doc.id}&date={(date.today() - timedelta(days=1)).isoformat()}").get_json()["slots"], "no slots in the past")
check(not c.get(f"/book/slots?doctor={doc.id}&date={(date.today() + timedelta(days=70)).isoformat()}").get_json()["slots"],
      "the website offers slots only up to 30 days ahead")
other = q(lambda: User.query.filter(User.role == "doctor", User.id != doc.id, User.active.is_(True)).first())
if other:
    check(c.get(f"/book/slots?doctor={other.id}&date={sd.isoformat()}").get_json()["scheduled"] is False,
          "a doctor without a schedule is booked the old way (reception calls back)")
js = c.get(f"/book/slots?doctor={doc.id}&date={sd.isoformat()}").get_data(as_text=True)
check("name" not in js and "mobile" not in js, "the slots answer shows only times, never who booked")
check(b'name="preferred_time"' in c.get(f"/book?doctor={doc.id}").data, "the booking form has a time picker")
nreq = q(lambda: AppointmentRequest.query.count())
r = post("/book", name="Slot Patient", mobile="9876512345", doctor_id=str(doc.id), preferred_date=sd.isoformat(), preferred_time="10:15", consent="1")
rq = q(lambda: AppointmentRequest.query.order_by(AppointmentRequest.id.desc()).first())
check(rq.preferred_time == "10:15" and b"holding this time" in r.data, "a patient picks a free slot on the website and it is held")
check("10:15" not in c.get(f"/book/slots?doctor={doc.id}&date={sd.isoformat()}").get_json()["slots"], "a held slot is not offered to anyone else")
post("/book", name="Second Person", mobile="9876512346", doctor_id=str(doc.id), preferred_date=sd.isoformat(), preferred_time="10:15", consent="1")
post("/book", name="Third Person", mobile="9876512347", doctor_id=str(doc.id), preferred_date=sd.isoformat(), preferred_time="10:05", consent="1")
check(q(lambda: AppointmentRequest.query.count()) == nreq + 1, "the same slot or a made-up time cannot be booked")
login("r001", pw["r001"])
j = c.get(f"/appointments/slots?doctor_id={doc.id}&date={sd.isoformat()}&request_id={rq.id}").get_json()
check("10:15" in j["slots"], "when reception books a request, its own held slot is offered")
pid = q(lambda: Patient.query.first().id)
post("/appointments/new", patient_id=str(pid), doctor_id=str(doc.id), date=sd.isoformat(), time="10:30", reason="Follow-up", mode="In person")
check(c.get(f"/appointments/slots?doctor_id={doc.id}&date={sd.isoformat()}").get_json()["slots"] == ["10:00", "10:45"],
      "slots booked at reception or held online are not free")
r = c.get("/staff/requests/")
check(b"slot 10:15 held" in r.data and b'value="10:15"' in r.data, "the inbox shows the held slot and fills in its time")
post(f"/staff/requests/{rq.id}/book", doctor_id=str(doc.id), date=sd.isoformat(), time="10:15")
check(q(lambda: db.session.get(AppointmentRequest, rq.id).status) == "booked"
      and q(lambda: Appointment.query.filter_by(doctor_id=doc.id, date=sd, time="10:15").count()) == 1, "reception books the held slot")
login("admin", "Secure2026pass")
r = post(f"/admin/users/{doc.id}", action="leave_add", from_date=sd.isoformat(), to_date=sd.isoformat(), reason="Conference")
check(q(lambda: DoctorLeave.query.filter_by(doctor_id=doc.id).count()) == 1 and b"already booked on these days" in r.data,
      "adding leave lists the patients already booked, to call them")
post("/logout")
j = c.get(f"/book/slots?doctor={doc.id}&date={sd.isoformat()}").get_json()
check(j["leave"] and j["slots"] == [] and "Conference" not in json.dumps(j), "no slots on a leave day, and the reason stays private")
n = q(lambda: AppointmentRequest.query.count())
post("/book", name="Leave Day", mobile="9876512348", doctor_id=str(doc.id), preferred_date=sd.isoformat(), consent="1")
check(q(lambda: AppointmentRequest.query.count()) == n, "the website does not take requests for a doctor on leave that day")
login("r001", pw["r001"])
na = q(lambda: Appointment.query.count())
post("/appointments/new", patient_id=str(pid), doctor_id=str(doc.id), date=sd.isoformat(), time="10:45", reason="x", mode="In person")
check(q(lambda: Appointment.query.count()) == na, "reception cannot book a doctor on leave")
login("admin", "Secure2026pass")
lv = q(lambda: DoctorLeave.query.filter_by(doctor_id=doc.id).first())
post(f"/admin/users/{doc.id}", action="leave_del", leave_id=str(lv.id))
check(c.get(f"/appointments/slots?doctor_id={doc.id}&date={sd.isoformat()}").get_json()["slots"] == ["10:00", "10:45"], "removing the leave frees the slots again")
post(f"/admin/users/{doc.id}", action="schedule", slot_minutes="15")
check(q(lambda: DoctorSchedule.query.filter_by(doctor_id=doc.id).count()) == 0, "clearing the schedule goes back to typed times")
post("/logout")

print("44. Family tracker: attendants, status updates, no-login timeline link")
from hms import family as fam_mod  # noqa: E402
from hms.extensions import db as _db  # noqa: E402
from hms.models import AuditLog as _Audit, FamilyContact, Message, Setting, Theatre, TrackerEvent  # noqa: E402
TRACK_SETTINGS = dict(family_form="1", hospital_name="Test Hospital", hospital_phone="0300-1234567", fam_visiting="4 pm to 6 pm daily")
login("r001", pw["r001"])
post("/patients/new", name="Family Patient", phone="9822200044", gender="M", dob="1960-02-02", allergies="", consent="1")
fpid = q(lambda: Patient.query.filter_by(name="Family Patient").one().id)
def _family_beds():
    with app.app_context():
        for no in ("FW-01", "FW-02", "FW-03"):
            if not Bed.query.filter_by(bed_no=no).first():
                _db.session.add(Bed(ward="Family Ward", bed_no=no, bed_class="General", daily_rate=500, status="free", active=True))
        _db.session.commit()
_family_beds()
free = q(lambda: [b.id for b in Bed.query.filter_by(ward="Family Ward", status="free").order_by(Bed.id).all()])
post("/admit", patient_id=fpid, bed_id=free[0], doctor_id=doc_user.id, reason="Zzcondition")
fadm = q(lambda: Admission.query.filter_by(patient_id=fpid, status="admitted").one().id)
login("n001", pw["n001"])  # the inpatient chart is for doctors and nurses
check(q(lambda: TrackerEvent.query.filter_by(admission_id=fadm).count()) == 0 and b'id="family"' not in c.get(f"/ipd/{fadm}").data,
      "tracker off (the default): no events and no family panel on the chart")
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on")
check(q(lambda: Setting.get("family_tracker")) == "on", "admin switches Family updates on")
check(q(lambda: _Audit.query.filter_by(action="family update texts changed").count()) == 1,
      "changing the visiting hours or message texts is in the audit trail")
check(b'name="fam_tpl_welcome"' in c.get("/admin/settings").data and b'name="fam_tpl_ready_home_ur"' in c.get("/admin/settings").data,
      "the settings page has the Family updates texts in English and Urdu")
check(b'id="family"' in c.get(f"/ipd/{fadm}").data, "with it on, the chart shows the Family updates panel")
login("r001", pw["r001"])
r = post(f"/ipd/{fadm}/family", action="add", name="Bad Number", phone="12345", consent_by="patient", consent_name="Mr Patient", consent="1")
check(b"valid 10-digit" in r.data and q(lambda: FamilyContact.query.count()) == 0, "a mobile number shorter than 10 digits is refused")
r = post(f"/ipd/{fadm}/family", action="add", name="No Consent", phone="9812300009", consent_by="patient", consent_name="Mr Patient")
check(b"Record the consent" in r.data and q(lambda: FamilyContact.query.count()) == 0, "an attendant without recorded consent is refused")
post(f"/ipd/{fadm}/family", action="add", name="Ali Khan", phone="98123-00001", relation="son", lang="en",
     consent_by="patient", consent_name="Mr Patient", consent="1")
post(f"/ipd/{fadm}/family", action="add", name="Sara Khan", phone="9812300002", relation="daughter", lang="ur",
     consent_by="next_of_kin", consent_name="Ali Khan", consent="1")
ali_id = q(lambda: FamilyContact.query.filter_by(name="Ali Khan").one().id)
sara_id = q(lambda: FamilyContact.query.filter_by(name="Sara Khan").one().id)
wm = q(lambda: Message.query.filter_by(kind="family", to="9812300001").one())
check("4 pm to 6 pm daily" in wm.text and "about Family" in wm.text and "Family Ward, bed FW-01" in wm.text
      and "Zzcondition" not in wm.text,
      "adding an attendant queues a welcome with the ward and bed, visiting hours and the patient's first name only")
check("محترم" in q(lambda: Message.query.filter_by(kind="family", to="9812300002").one().text),
      "an attendant whose language is Urdu gets the Urdu template")
_ur = q(lambda: Message.query.filter_by(kind="family", to="9812300002").one().text)
check(_ur.startswith("‏") and "⁨4 pm to 6 pm daily⁩" in _ur and "⁨" not in wm.text,
      "an Urdu text starts right-to-left and keeps English values (visiting hours) in their own order; English texts are unchanged")
check(q(lambda: _Audit.query.filter_by(action="family attendant added").count()) == 2, "each attendant added is in the audit trail")
_r001 = q(lambda: User.query.filter_by(username="r001").one().id)
_ali_c = q(lambda: FamilyContact.query.filter_by(id=ali_id).one())
_sara_c = q(lambda: FamilyContact.query.filter_by(id=sara_id).one())
check(_ali_c.consent_by == "patient" and _ali_c.consent_name == "Mr Patient" and _ali_c.added_by == _r001
      and _sara_c.consent_by == "next_of_kin" and _sara_c.consent_name == "Ali Khan" and _sara_c.added_by == _r001,
      "consent is stored per attendant: who gave it, their name, and the staff member who recorded it")
login("d001", pw["d001"])
future = (date.today() + timedelta(days=20)).isoformat()
post("/ot/book", admission_id=fadm, procedure="Zzprocedure appendicectomy", side="Not applicable",
     theatre_id=q(lambda: Theatre.query.filter_by(code="OT1").one().id), scheduled_at=f"{future}T08:00", minutes="60",
     priority="Elective", surgeon_id=doc_user.id, anaesthesia="General", consent="1", pre_op_diagnosis="Zzdiagnosis")
sid = q(lambda: Surgery.query.filter_by(procedure="Zzprocedure appendicectomy").one().id)
post(f"/ot/{sid}/check/sign_in", consent="1", **{f"i{n}": "1" for n in range(7)})
post(f"/ot/{sid}/check/time_out", **{f"i{n}": "1" for n in range(7)})
post(f"/ot/{sid}/status", action="start")
post(f"/ot/{sid}/status", action="start")
check(q(lambda: TrackerEvent.query.filter_by(surgery_id=sid, kind="ot_start").count()) == 1, "a second 'start' does not create a second event")
ot_start_ev = q(lambda: TrackerEvent.query.filter_by(surgery_id=sid, kind="ot_start").one().id)
check(q(lambda: Message.query.filter_by(kind="family", ref_id=ot_start_ev).count()) == 2,
      "one event gives one message per attendant (two attendants, two messages)")
post(f"/ot/{sid}/check/sign_out", **{f"i{n}": "1" for n in range(5)})
post(f"/ot/{sid}/status", action="complete")
login("r001", pw["r001"])
check(post(f"/ot/{sid}/back").status_code == 403, "reception cannot press Back to ward (doctor and nurse only)")
login("l001", pw["l001"])
check(post(f"/ipd/{fadm}/family", action="add", name="Lab Person", phone="9812300031", consent_by="patient",
           consent_name="Mr Patient", consent="1").status_code == 403
      and q(lambda: FamilyContact.query.filter_by(name="Lab Person").count()) == 0, "lab staff cannot add family attendants")
login("d001", pw["d001"])
post(f"/ot/{sid}/back")
r = post(f"/ot/{sid}/back")
check(b"already recorded" in r.data and q(lambda: TrackerEvent.query.filter_by(surgery_id=sid, kind="back_ward").count()) == 1,
      "Back to ward is recorded once")
check(q(lambda: Message.query.filter_by(kind="family", to="9812300001").count()) == 5
      and q(lambda: Message.query.filter_by(kind="family", to="9812300002").count()) == 5,
      "sign in, start, complete and back to ward each queue one message per attendant")
ali_texts = q(lambda: [m.text for m in Message.query.filter_by(kind="family", to="9812300001").all()])
sara_texts = q(lambda: [m.text for m in Message.query.filter_by(kind="family", to="9812300002").all()])
check(any("Shifted to theatre" in t for t in ali_texts) and any("Surgery started" in t for t in ali_texts)
      and any("Surgery completed" in t for t in ali_texts) and any("Back to ward" in t for t in ali_texts),
      "each OT step sends its own status words in English")
check(any("آپریشن شروع ہوا" in t for t in sara_texts) and any("آپریشن مکمل ہوا" in t for t in sara_texts)
      and not any("Surgery started" in t for t in sara_texts), "the Urdu attendant gets the Urdu status words")
def _ali_text(kind):
    ev = q(lambda: TrackerEvent.query.filter_by(surgery_id=sid, kind=kind).one().id)
    return q(lambda: Message.query.filter_by(kind="family", to="9812300001", ref_id=ev).one().text)
check(all("OT 1 (Main)" in _ali_text(k) and "Zzprocedure" not in _ali_text(k) for k in ("ot_in", "ot_start", "ot_done")),
      "each theatre update (shifted, started, completed) names the theatre, not the procedure")
check("Family Ward, bed FW-01" in _ali_text("back_ward") and "OT 1" not in _ali_text("back_ward"),
      "Back to ward names the ward and bed, not the theatre")
r = c.get(f"/ot/{sid}")
check(b"Back to ward" in r.data and b"Family updates (2)" in r.data, "the OT case shows Back to ward and the number of attendants")
login("n001", pw["n001"])
r = c.get(f"/ipd/{fadm}")
check(b"Ali Khan" in r.data and b"Sara Khan" in r.data and b"/track/" in r.data and b"Consent given by patient" in r.data
      and b"Mr Patient" in r.data and b"Consent given by next of kin" in r.data,
      "the chart panel lists each attendant with consent and their timeline link")
post("/logout")  # a family member opens the link without logging in
_ur_page = c.get(f"/track/{q(lambda: FamilyContact.query.filter_by(id=sara_id).one().token)}").data.decode("utf-8")
check("آپریشن شروع ہوا" in _ur_page and "تفصیل" in _ur_page and 'dir="rtl"' in _ur_page and "Surgery started" not in _ur_page,
      "an Urdu attendant's timeline page is in Urdu, right to left, with Urdu status words")
login("r001", pw["r001"])
post(f"/ipd/{fadm}/family", action="remove", contact_id=str(sara_id))
check(q(lambda: Message.query.filter_by(ref_type=f"fam{sara_id}", status="queued").count()) == 0,
      "removing an attendant leaves no queued messages for them in the Outbox")
check(q(lambda: _Audit.query.filter_by(action="family attendant removed").count()) == 1, "removing an attendant is in the audit trail")
post(f"/ipd/{fadm}/transfer", bed_id=str(free[1]))
check(q(lambda: Message.query.filter_by(kind="family", to="9812300001").count()) == 6
      and q(lambda: Message.query.filter_by(kind="family", to="9812300002").count()) == 5,
      "a removed attendant gets nothing after removal; the others still do")
_tr = q(lambda: Message.query.filter_by(kind="family", to="9812300001").order_by(Message.id.desc()).first().text)
check("Family Ward, bed FW-02" in _tr and "FW-01" not in _tr, "the transfer update names the new bed, not the old one")
check("Moved to another bed" in _tr, "the transfer update says 'Moved to another bed'")
login("d001", pw["d001"])
post(f"/admissions/{fadm}/discharge")
post(f"/admissions/{fadm}/summary", final_diagnosis="Zzdiagnosis appendicitis", hospital_course="Zzcourse", discharge_condition="Well")
post(f"/admissions/{fadm}/summary", final_diagnosis="Zzdiagnosis again", hospital_course="Zzcourse", discharge_condition="Well")
check(q(lambda: TrackerEvent.query.filter_by(admission_id=fadm, kind="discharge_start").count()) == 1,
      "discharge started is recorded on the first summary save only")
r = post(f"/ipd/{fadm}/family", action="add", name="Late Visitor", phone="9812300032", consent_by="patient",
         consent_name="Mr Patient", consent="1")
check(b"no longer be added" in r.data and q(lambda: FamilyContact.query.filter_by(name="Late Visitor").count()) == 0
      and q(lambda: Message.query.filter_by(kind="family", to="9812300032").count()) == 0,
      "after discharge no attendant can be added and no welcome text is queued")
login("b001", pw["b001"])
bid = q(lambda: Bill.query.filter_by(admission_id=fadm).first().id)
post(f"/billing/{bid}/finalise")
check(q(lambda: TrackerEvent.query.filter_by(admission_id=fadm, kind="ready_home").count()) == 1
      and q(lambda: Message.query.filter_by(kind="family", to="9812300001").count()) == 8,
      "finalising the inpatient bill is 'ready to go home' and reaches the attendant (8 messages in all)")
check("Ready to go home" in q(lambda: Message.query.filter_by(kind="family", to="9812300001").order_by(Message.id.desc()).first().text),
      "the bill-finalised update says 'Ready to go home'")
check(q(lambda: Message.query.filter_by(kind="family", to="9812300002").count()) == 5, "the removed attendant still has 5 messages, none after removal")
def _optout():
    with app.test_request_context():
        _db.session.get(Patient, fpid).messages_ok = False
        ev = fam_mod.record(_db.session.get(Admission, fadm), "ready_home", ref="optout")
        _db.session.commit()
        return ev.id
opt_ev = _optout()
check(q(lambda: Message.query.filter_by(ref_id=opt_ev, kind="family").count()) == 0
      and q(lambda: TrackerEvent.query.filter_by(id=opt_ev).count()) == 1, "a patient who opted out gets the event stored and no messages")
def _after_discharge():
    with app.test_request_context():
        a = _db.session.get(Admission, fadm)
        return fam_mod.record(a, "transfer", ref="late"), fam_mod.record(a, "back_ward", ref="late")
check(_after_discharge() == (None, None), "after discharge no other family updates are sent (only discharge started / ready to go home)")
def _optin():
    with app.app_context():
        _db.session.get(Patient, fpid).messages_ok = True
        _db.session.commit()
_optin()
leaks = q(lambda: [m.id for m in Message.query.filter_by(kind="family").all() if "Zz" in m.text])
check(not leaks, "no family message contains the diagnosis, procedure or reason")
post("/logout")
ali_token = q(lambda: FamilyContact.query.filter_by(id=ali_id).one().token)
sara_token = q(lambda: FamilyContact.query.filter_by(id=sara_id).one().token)
r = c.get(f"/track/{ali_token}")
check(r.status_code == 200 and b"Back to ward" in r.data and b"4 pm to 6 pm daily" in r.data and b"Discharge started" in r.data,
      "the timeline link works without login and shows the events and visiting hours")
check(b"Zz" not in r.data, "the timeline page has no diagnosis, procedure or reason")
check(b"4 pm" not in c.get("/track/bad-token-for-rate-limit").data, "a wrong link shows no visiting hours")
check(c.get(f"/track/{sara_token}").status_code == 404, "a removed attendant's link stops working")
check(c.get("/track/not-a-real-token").status_code == 404, "a wrong link is not found")
check(q(lambda: _Audit.query.filter_by(action="tracker link viewed").first().user_id) is None,
      "a tracker view is audited with no user")
c.get(f"/track/{ali_token}", environ_base={"REMOTE_ADDR": "10.9.8.7"})
c.get("/track/no-such-link-ip-test", environ_base={"REMOTE_ADDR": "10.9.8.7"})
check(q(lambda: _Audit.query.filter_by(action="tracker link viewed", entity_id=ali_id).order_by(_Audit.id.desc()).first().ip) == "10.9.8.7"
      and q(lambda: _Audit.query.filter_by(action="tracker link refused").order_by(_Audit.id.desc()).first().ip) == "10.9.8.7",
      "tracker views and refused links record the visitor's address in the audit trail")
def _discharged_ago(hours):
    with app.app_context():
        a = _db.session.get(Admission, fadm)
        a.discharged_at = datetime.now() - timedelta(hours=hours)
        _db.session.commit()
_discharged_ago(23)
check(c.get(f"/track/{ali_token}").status_code == 200, "the link still works 23 hours after discharge")
_discharged_ago(25)
def _late_ready():
    with app.test_request_context():
        return fam_mod.record(_db.session.get(Admission, fadm), "ready_home", ref="late-bill")
check(_late_ready() is None, "a bill finalised after the link has closed (24 h after discharge) sends no late 'ready to go home'")
check(c.get(f"/track/{ali_token}").status_code == 404, "the link expires 24 hours after discharge")
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS)
post("/logout")
_off = c.get(f"/track/{ali_token}").data
check(b"not available" in _off, "Family updates off: the public link shows the off page")
check(re.search(rb"<title>[^<]*Test Hospital[^<]*</title>", _off) is not None, "the off page title names the hospital")
check(q(lambda: _Audit.query.filter_by(action="family update texts changed").count()) == 1,
      "switching off without changing texts adds no 'texts changed' audit entry")
login("d001", pw["d001"])
n_before = q(lambda: TrackerEvent.query.count())
post(f"/ot/{sid}/back")
check(q(lambda: TrackerEvent.query.count()) == n_before, "Family updates off: no tracker events are created")
_open_adm = q(lambda: Admission.query.filter_by(status="admitted").order_by(Admission.id).first().id)
n_msgs = q(lambda: Message.query.filter_by(kind="family").count())
with app.test_request_context():
    _off_ev = fam_mod.record(_db.session.get(Admission, _open_adm), "transfer", ref="offcheck")
    _db.session.commit()
r = post(f"/ipd/{_open_adm}/family", action="add", name="Off Visitor", phone="9812300033", consent_by="patient",
         consent_name="Mr Patient", consent="1")
check(_off_ev is None and b"switched off" in r.data and q(lambda: FamilyContact.query.filter_by(name="Off Visitor").count()) == 0
      and q(lambda: TrackerEvent.query.count()) == n_before and q(lambda: Message.query.filter_by(kind="family").count()) == n_msgs,
      "Family updates off: hooks record nothing, no attendant can be added, and no family text is queued")
login("n001", pw["n001"])
check(b'id="family"' not in c.get(f"/ipd/{fadm}").data, "Family updates off: the panel is hidden")
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on")
def _ipd_off():
    app.config["DISABLED_MODULES"] = ("ipd",)
    try:
        with app.test_request_context():
            on = fam_mod.enabled()
            ev = fam_mod.record(_db.session.get(Admission, fadm), "ready_home", ref="ipdoff")
        page = c.get(f"/track/{ali_token}")
        return on, ev, page.status_code, b"Back to ward" in page.data
    finally:
        app.config["DISABLED_MODULES"] = ()
_on, _ev, _code, _shows = _ipd_off()
check(_on is False and _ev is None and not _shows and _code in (200, 404),
      "with the Inpatient module switched off the tracker is off: no events and no timeline")
login("r001", pw["r001"])
post("/patients/new", name="Second Family", phone="9822200055", gender="F", dob="1970-03-03", allergies="", consent="1")
sfp = q(lambda: Patient.query.filter_by(name="Second Family").one().id)
post("/admit", patient_id=sfp, bed_id=free[2], doctor_id=doc_user.id, reason="Zzcondition")
sadm = q(lambda: Admission.query.filter_by(patient_id=sfp, status="admitted").one().id)
check(q(lambda: TrackerEvent.query.filter_by(admission_id=sadm, kind="admitted").count()) == 1
      and q(lambda: Message.query.filter_by(kind="family", patient_id=sfp).count()) == 0,
      "an admission with the tracker on records 'admitted' (no message: nobody registered yet)")
post(f"/ipd/{sadm}/family", action="add", name="Zero Prefix", phone="098123 00007", lang="en",
     consent_by="patient", consent_name="Second Family", consent="1")
zc = q(lambda: FamilyContact.query.filter_by(name="Zero Prefix").one())
zm = q(lambda: Message.query.filter_by(kind="family", ref_type=f"fam{zc.id}").one())
from hms.messaging import wa_link as _wa  # noqa: E402
check(zc.phone == "9812300007" and zm.to == "9812300007" and _wa(zm.to, "x").startswith("https://wa.me/919812300007"),
      "a mobile typed with a leading 0 is saved as 10 digits and its WhatsApp link works")
r = post(f"/ipd/{sadm}/family", action="add", name="Same Number", phone="+91 98123 00007", lang="en",
         consent_by="patient", consent_name="Second Family", consent="1")
check(b"already gets updates" in r.data and q(lambda: FamilyContact.query.filter_by(admission_id=sadm).count()) == 1,
      "the same mobile cannot be added twice to one admission (+91 form is the same number)")
r = post(f"/ipd/{sadm}/family", action="add", name="Too Long", phone="1234567890123", lang="en",
         consent_by="patient", consent_name="Second Family", consent="1")
check(b"valid 10-digit" in r.data, "a number that is not a 10-digit mobile after removing 0 / 91 is refused")
r = post(f"/ipd/{sadm}/family", action="add", name="Not Mobile", phone="1234567890", lang="en",
         consent_by="patient", consent_name="Second Family", consent="1")
check(b"valid 10-digit" in r.data and not q(lambda: FamilyContact.query.filter_by(name="Not Mobile").first()),
      "a 10-digit number that is not a mobile (does not start with 6-9) is refused")
post(f"/ipd/{sadm}/family", action="add", name="Intl Prefix", phone="0091 98123 00008", lang="en",
     consent_by="patient", consent_name="Second Family", consent="1")
check(q(lambda: FamilyContact.query.filter_by(name="Intl Prefix").one().phone) == "9812300008",
      "a mobile typed with the 0091 prefix is saved as 10 digits")
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on",
     fam_tpl_welcome="{hospital}: Hello {name}, CUSTOMWELCOME visiting {visiting} {link}",
     fam_tpl_welcome_ur="CUSTOMURDU {name} {visiting} {link}")
login("r001", pw["r001"])
post(f"/ipd/{sadm}/family", action="add", name="Custom En", phone="9812300012", lang="en",
     consent_by="patient", consent_name="Second Family", consent="1")
post(f"/ipd/{sadm}/family", action="add", name="Custom Ur", phone="9812300013", lang="ur",
     consent_by="patient", consent_name="Second Family", consent="1")
_ce = q(lambda: Message.query.filter_by(kind="family", to="9812300012").one().text)
_cu = q(lambda: Message.query.filter_by(kind="family", to="9812300013").one().text)
check("Hello Custom En, CUSTOMWELCOME visiting 4 pm to 6 pm daily" in _ce and "/track/" in _ce
      and "CUSTOMURDU" in _cu and "CUSTOMWELCOME" not in _cu and "Custom Ur" in _cu,
      "texts the admin edits in Settings reach families, English and Urdu separately")
login("d001", pw["d001"])
post("/ot/book", admission_id=sadm, procedure="Zzprocedure second", side="Not applicable",
     theatre_id=q(lambda: Theatre.query.filter_by(code="OT1").one().id), scheduled_at=f"{future}T11:00", minutes="30",
     priority="Elective", surgeon_id=doc_user.id, anaesthesia="General", consent="1", pre_op_diagnosis="Zzdiagnosis")
sid2 = q(lambda: Surgery.query.filter_by(procedure="Zzprocedure second").one().id)
n_msgs = q(lambda: Message.query.filter_by(kind="family").count())
r = post(f"/ot/{sid2}/back")
check(b"Only a completed surgery" in r.data and q(lambda: TrackerEvent.query.filter_by(surgery_id=sid2).count()) == 0
      and q(lambda: Message.query.filter_by(kind="family").count()) == n_msgs,
      "Back to ward before the surgery is completed is refused and sends nothing")
login("d001", pw["d001"])
r = post(f"/ot/{sid}/back")
check(b"has been discharged" in r.data, "Back to ward after discharge says the patient was discharged and sends nothing")
post("/logout")
def _clear_track_audit():
    with app.app_context():
        _Audit.query.filter(_Audit.action.in_(("tracker link viewed", "tracker link refused"))).delete(synchronize_session=False)
        _db.session.commit()
_clear_track_audit()
zt = q(lambda: FamilyContact.query.filter_by(name="Zero Prefix").one().token)
good = [c.get(f"/track/{zt}").status_code for _ in range(61)]
check(all(code == 200 for code in good[:60]) and good[60] == 429,
      "one family member's link opens 60 times an hour (more than the old 30 per address); the 61st is refused with 429")
check(c.get(f"/track/{ali_token}").status_code != 429,
      "another family's link from the same address is not blocked by that limit")
_clear_track_audit()
codes = [c.get("/track/bad-token-for-rate-limit").status_code for _ in range(31)]
check(all(code != 429 for code in codes[:30]) and codes[30] == 429,
      "30 wrong links per address per hour are allowed; the 31st is refused with 429 (stops link guessing)")
check(c.get("/track/another-wrong-link").status_code == 429, "an address blocked for guessing links gets 429 on wrong links for the hour")
check(c.get(f"/track/{zt}").status_code == 200,
      "a working family link from that same address still opens (old or wrong links do not shut families out)")

# Public web address for family links, and DLT template IDs for family texts
import hms.messaging as _msg_mod  # noqa: E402
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on", fam_public_url="https://hms.example.in/")
check(q(lambda: Setting.get("fam_public_url")) == "https://hms.example.in", "the public web address for family links is saved (no trailing /)")
r = post("/admin/settings", **TRACK_SETTINGS, family_tracker="on", fam_public_url="http://192.168.1.10:8000")
check(b"public web address for family links must" in r.data and q(lambda: Setting.get("fam_public_url")) == "https://hms.example.in",
      "a local or non-https address is refused and the old one is kept")
check(q(lambda: _Audit.query.filter(_Audit.action == "family update texts changed", _Audit.detail.contains("fam_public_url")).count()) == 1,
      "changing the family link address is in the audit trail")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on", fam_public_url="https://hms.example.in",
     sms_tpl_id_fam_welcome="1107-1611-0000-0001", sms_tpl_id_fam_welcome_ur="")
check(q(lambda: Setting.get("sms_tpl_id_fam_welcome")) == "1107161100000001", "a family text's DLT template ID is saved (digits only)")
_sent = []
_real_ready, _real_send = _msg_mod.provider_ready, _msg_mod.send_sms
_msg_mod.provider_ready = lambda: True
_msg_mod.send_sms = lambda m, template_id=None: (_sent.append((m.to, template_id)) or (True, "ok"))
try:
    login("r001", pw["r001"])
    post(f"/ipd/{sadm}/family", action="add", name="Link Check", phone="9812300041", lang="en",
         consent_by="patient", consent_name="Second Family", consent="1")
    post(f"/ipd/{sadm}/family", action="add", name="Urdu No Id", phone="9812300042", lang="ur",
         consent_by="patient", consent_name="Second Family", consent="1")
finally:
    _msg_mod.provider_ready, _msg_mod.send_sms = _real_ready, _real_send
_lc = q(lambda: Message.query.filter_by(kind="family", to="9812300041").one())
_un = q(lambda: Message.query.filter_by(kind="family", to="9812300042").one())
check("https://hms.example.in/track/" in _lc.text and "localhost" not in _lc.text,
      "family links use the public web address set in Settings, not the address staff opened the HMS with")
check(("9812300041", "1107161100000001") in _sent and _lc.status == "sent",
      "a family text with a DLT template ID is sent by SMS with that ID")
check(not any(to == "9812300042" for to, _ in _sent) and _un.status == "queued" and "DLT" in (_un.error or ""),
      "a family text without a DLT template ID is not tried by SMS; it waits in the Outbox for WhatsApp with the reason")
login("admin", "Secure2026pass")
post("/admin/settings", **TRACK_SETTINGS, family_tracker="on", fam_public_url="")
check(q(lambda: Setting.get("fam_public_url")) == "", "the public web address can be cleared (links then use the address staff typed)")

print(f"\nALL {passed} CHECKS PASSED")
shutil.rmtree(TMP, ignore_errors=True)

