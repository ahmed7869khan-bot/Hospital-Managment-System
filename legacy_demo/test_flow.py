"""End-to-end check of one patient's journey through every department.

Run:  python test_flow.py      (uses a temporary database; your hospital.db is untouched)
"""
import os
import re
import tempfile

TMP = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["HMS_DB"] = TMP

import db  # noqa: E402
import app as hms  # noqa: E402

db.init_db().close()
c = hms.app.test_client()
q = lambda sql, *a: db.connect().execute(sql, a).fetchone()  # noqa: E731
ok_count = 0


def check(cond, msg):
    global ok_count
    assert cond, "FAILED: " + msg
    ok_count += 1
    print("  ok -", msg)


def csrf():
    with c.session_transaction() as s:
        return s.get("csrf")


def login(user):
    c.post("/logout", data={"csrf": csrf()})
    c.get("/login")
    r = c.post("/login", data={"username": user, "password": "demo123", "csrf": csrf()})
    check(r.status_code == 302, f"{user} can log in")


def post(url, **data):
    data["csrf"] = csrf()
    return c.post(url, data=data, follow_redirects=True)


print("Pages per role")
pages = {"reception": ["/appointments", "/patients", "/beds", "/billing"], "drrao": ["/queue", "/appointments", "/patients", "/lab", "/beds"],
         "nurse": ["/queue", "/beds"], "lab": ["/lab"], "pharmacy": ["/pharmacy"], "billing": ["/billing", "/patients"],
         "manager": ["/dashboard", "/beds", "/billing", "/audit"], "admin": ["/dashboard", "/users", "/pharmacy", "/lab", "/audit"]}
for user, urls in pages.items():
    login(user)
    for u in urls:
        r = c.get(u)
        check(r.status_code == 200, f"{user} opens {u}")
login("lab")
check(c.get("/billing").status_code == 403, "lab user is blocked from billing")
check(c.post("/lab/1/collect", data={}).status_code == 400, "a form without its security token is refused")

print("Registration and appointment")
login("reception")
r = post("/patients/new", name="Test Patient", phone="9800000000", gender="F", dob="1990-05-01", allergies="Penicillin")
pid = q("SELECT id FROM patients WHERE name='Test Patient'")["id"]
check(b"Patient registered" in r.data, "reception registers a patient")
doc = q("SELECT id, consult_fee FROM users WHERE username='drrao'")
today = hms.date.today().isoformat()
r = post("/appointments/new", patient_id=pid, doctor_id=doc["id"], date=today, time="12:15", reason="Fever")
check(b"Appointment booked" in r.data, "reception books an appointment")
r = post("/appointments/new", patient_id=pid, doctor_id=doc["id"], date=today, time="12:15", reason="Again")
check(b"already has an appointment" in r.data, "double booking the same doctor slot is blocked")
aid = q("SELECT id FROM appointments WHERE patient_id=? AND status='booked'", pid)["id"]
r = post(f"/appointments/{aid}/checkin")
check(b"Checked in" in r.data, "reception checks the patient in")
vid = q("SELECT id FROM visits WHERE appointment_id=?", aid)["id"]
bid = q("SELECT id FROM bills WHERE visit_id=?", vid)["id"]
check(q("SELECT SUM(amount) s FROM bill_items WHERE bill_id=?", bid)["s"] == doc["consult_fee"], "consultation fee is billed at check-in")

print("Nurse and doctor")
login("nurse")
post(f"/visits/{vid}/vitals", temp="101", bp="120/80", pulse="88", spo2="98", weight="60")
check(q("SELECT temp FROM visits WHERE id=?", vid)["temp"] == "101", "nurse records vitals")
login("drrao")
check(b"Test Patient" in c.get("/queue").data, "patient appears in the doctor's queue")
check(b"Allergy: Penicillin" in c.get(f"/visits/{vid}").data, "doctor sees the allergy warning")
check(q("SELECT status FROM appointments WHERE id=?", aid)["status"] == "in_consult", "opening the visit marks it in consultation")
post(f"/visits/{vid}/notes", complaints="Fever 2 days", diagnosis="Viral fever", notes="Fluids")
cbc, cxr = q("SELECT id FROM lab_tests WHERE code='CBC'")["id"], q("SELECT id FROM lab_tests WHERE code='CXR'")["id"]
c.post(f"/visits/{vid}/lab", data={"csrf": csrf(), "test_id": [cbc, cxr]})
check(q("SELECT COUNT(*) n FROM lab_orders WHERE visit_id=?", vid)["n"] == 2, "doctor orders two tests")
amox = q("SELECT id FROM items WHERE code='PH002'")["id"]
r = post(f"/visits/{vid}/rx", item_id=amox, dose="1", frequency="Twice a day", days="5", qty="10")
check(b"WARNING" in r.data, "prescribing amoxicillin to a penicillin-allergic patient shows a warning")
para = q("SELECT id, stock, price FROM items WHERE code='PH001'")
post(f"/visits/{vid}/rx", item_id=para["id"], dose="1", frequency="Three times a day", days="5", qty="15")
check(q("SELECT COUNT(*) n FROM prescriptions WHERE visit_id=?", vid)["n"] == 2, "prescriptions reach the pharmacy queue")

print("Lab and pharmacy")
login("lab")
for o in db.connect().execute("SELECT id FROM lab_orders WHERE visit_id=?", (vid,)).fetchall():
    post(f"/lab/{o['id']}/collect")
    post(f"/lab/{o['id']}/report", result="Within normal limits", flag="")
check(q("SELECT COUNT(*) n FROM lab_orders WHERE visit_id=? AND status='reported'", vid)["n"] == 2, "lab collects samples and reports both tests")
login("pharmacy")
rid = q("SELECT id FROM prescriptions WHERE visit_id=? AND item_id=?", vid, para["id"])["id"]
post(f"/pharmacy/{rid}/dispense")
check(q("SELECT stock FROM items WHERE id=?", para["id"])["stock"] == para["stock"] - 15, "dispensing reduces stock by 15")
low = q("SELECT id, stock FROM items WHERE code='PH007'")
conn = db.connect()
conn.execute("INSERT INTO prescriptions (visit_id, patient_id, item_id, qty, created_at) VALUES (?,?,?,?,?)", (vid, pid, low["id"], low["stock"] + 5, "x"))
conn.commit(); conn.close()
rid_low = q("SELECT id FROM prescriptions WHERE item_id=? AND visit_id=?", low["id"], vid)["id"]
r = post(f"/pharmacy/{rid_low}/dispense")
check(b"Not enough stock" in r.data, "dispensing more than the stock is refused")

print("Billing")
login("drrao")
post(f"/visits/{vid}/close")
check(q("SELECT status FROM appointments WHERE id=?", aid)["status"] == "done", "doctor finishes the visit")
expected = doc["consult_fee"] + 350 + 600 + 15 * para["price"]
total = q("SELECT SUM(amount) s FROM bill_items WHERE bill_id=?", bid)["s"]
check(abs(total - expected) < 0.01, f"bill has consultation + 2 tests + medicines = {expected}")
login("billing")
r = post(f"/bills/{bid}/pay", amount=str(total + 100), mode="UPI")
check(b"Enter an amount" in r.data, "over-payment is refused")
post(f"/bills/{bid}/pay", amount=str(total), mode="UPI")
check(q("SELECT status FROM bills WHERE id=?", bid)["status"] == "paid", "full payment closes the bill")
post(f"/bills/{bid}/insurance", insurer="Demo Insurance", claim_status="Submitted")
check(q("SELECT claim_status FROM bills WHERE id=?", bid)["claim_status"] == "Submitted", "billing records an insurance claim")

print("Admission and discharge")
login("reception")
bed = q("SELECT id, daily_rate, bed_no FROM beds WHERE status='free' ORDER BY id")
post("/admit", patient_id=pid, bed_id=bed["id"], doctor_id=doc["id"], reason="Observation")
adm = q("SELECT * FROM admissions WHERE patient_id=? AND status='admitted'", pid)
check(adm is not None and q("SELECT status FROM beds WHERE id=?", bed["id"])["status"] == "occupied", "patient admitted, bed occupied")
r = post("/admit", patient_id=pid, bed_id=q("SELECT id FROM beds WHERE status='free'")["id"], doctor_id=doc["id"])
check(b"already admitted" in r.data, "the same patient cannot be admitted twice")
login("drrao")
r = post(f"/admissions/{adm['id']}/discharge")
ab = q("SELECT id FROM bills WHERE admission_id=?", adm["id"])["id"]
check(q("SELECT SUM(amount) s FROM bill_items WHERE bill_id=?", ab)["s"] == bed["daily_rate"], "discharge adds 1 bed day to the final bill")
check(q("SELECT status FROM beds WHERE id=?", bed["id"])["status"] == "cleaning", "bed goes to cleaning after discharge")
login("nurse")
post(f"/beds/{bed['id']}/ready")
check(q("SELECT status FROM beds WHERE id=?", bed["id"])["status"] == "free", "nurse marks the bed ready")

print("Management")
login("manager")
r = c.get("/dashboard")
check(r.status_code == 200 and b"Billed today" in r.data, "dashboard loads")
check(re.search(rb"Appointments today</div><div class=\"v\">(\d+)", r.data) is not None, "dashboard shows today's appointment count")
check(q("SELECT COUNT(*) n FROM audit_log")["n"] > 20, "every action is in the audit log")
print(f"\nALL {ok_count} CHECKS PASSED")
