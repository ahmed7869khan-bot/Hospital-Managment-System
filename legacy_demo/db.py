"""Database schema, connection helpers and demo seed data (all people and numbers are fictional)."""
import os
import random
import sqlite3
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

DB_PATH = os.environ.get("HMS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "hospital.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS departments (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, username TEXT UNIQUE, name TEXT, role TEXT,
    password_hash TEXT, department_id INTEGER REFERENCES departments(id), consult_fee REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY, uhid TEXT UNIQUE, name TEXT, gender TEXT, dob TEXT, phone TEXT,
    address TEXT, allergies TEXT DEFAULT '', abha TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY, patient_id INTEGER REFERENCES patients(id), doctor_id INTEGER REFERENCES users(id),
    date TEXT, time TEXT, reason TEXT, status TEXT DEFAULT 'booked', token INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY, patient_id INTEGER REFERENCES patients(id), doctor_id INTEGER REFERENCES users(id),
    appointment_id INTEGER, admission_id INTEGER, date TEXT,
    complaints TEXT DEFAULT '', temp TEXT DEFAULT '', bp TEXT DEFAULT '', pulse TEXT DEFAULT '', spo2 TEXT DEFAULT '',
    weight TEXT DEFAULT '', diagnosis TEXT DEFAULT '', notes TEXT DEFAULT '', status TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS lab_tests (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, sample TEXT, unit TEXT, normal_range TEXT, price REAL);
CREATE TABLE IF NOT EXISTS lab_orders (
    id INTEGER PRIMARY KEY, visit_id INTEGER REFERENCES visits(id), patient_id INTEGER REFERENCES patients(id),
    test_id INTEGER REFERENCES lab_tests(id), status TEXT DEFAULT 'ordered', result TEXT DEFAULT '',
    flag TEXT DEFAULT '', ordered_at TEXT, reported_at TEXT, reported_by INTEGER);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, generic TEXT, brand TEXT, strength TEXT, form TEXT,
    price REAL, stock INTEGER, reorder_level INTEGER);
CREATE TABLE IF NOT EXISTS prescriptions (
    id INTEGER PRIMARY KEY, visit_id INTEGER REFERENCES visits(id), patient_id INTEGER REFERENCES patients(id),
    item_id INTEGER REFERENCES items(id), dose TEXT, frequency TEXT, days INTEGER, qty INTEGER,
    status TEXT DEFAULT 'pending', created_at TEXT, dispensed_at TEXT);
CREATE TABLE IF NOT EXISTS beds (
    id INTEGER PRIMARY KEY, ward TEXT, bed_no TEXT UNIQUE, bed_class TEXT, daily_rate REAL,
    status TEXT DEFAULT 'free', patient_id INTEGER);
CREATE TABLE IF NOT EXISTS admissions (
    id INTEGER PRIMARY KEY, patient_id INTEGER REFERENCES patients(id), bed_id INTEGER REFERENCES beds(id),
    doctor_id INTEGER REFERENCES users(id), reason TEXT, admitted_at TEXT, discharged_at TEXT,
    status TEXT DEFAULT 'admitted');
CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY, patient_id INTEGER REFERENCES patients(id), visit_id INTEGER, admission_id INTEGER,
    status TEXT DEFAULT 'open', payer TEXT DEFAULT 'Self', insurer TEXT DEFAULT '', claim_status TEXT DEFAULT '',
    created_at TEXT, closed_at TEXT);
CREATE TABLE IF NOT EXISTS bill_items (
    id INTEGER PRIMARY KEY, bill_id INTEGER REFERENCES bills(id), source TEXT, description TEXT,
    qty REAL, unit_price REAL, amount REAL, created_at TEXT);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY, bill_id INTEGER REFERENCES bills(id), amount REAL, mode TEXT, paid_at TEXT,
    received_by INTEGER);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT, entity TEXT, entity_id INTEGER, at TEXT);
"""


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_db(path=None, seed=True):
    conn = connect(path)
    conn.executescript(SCHEMA)
    if seed and conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed_demo(conn)
    conn.commit()
    return conn


# --------------------------------------------------------------------------- demo data
DEPARTMENTS = [("GM", "General Medicine"), ("PED", "Paediatrics"), ("ORTH", "Orthopaedics"),
               ("ENT", "ENT"), ("GYN", "Obstetrics & Gynaecology"), ("SURG", "General Surgery")]

# username, name, role, department code, consultation fee
USERS = [
    ("admin", "Admin User", "admin", None, 0),
    ("reception", "Meena (Reception)", "reception", None, 0),
    ("drrao", "Dr. A. Rao", "doctor", "GM", 500),
    ("drsharma", "Dr. P. Sharma", "doctor", "PED", 600),
    ("drkhan", "Dr. S. Khan", "doctor", "ORTH", 700),
    ("drnair", "Dr. L. Nair", "doctor", "GYN", 700),
    ("nurse", "Sister Anita", "nurse", None, 0),
    ("lab", "Ravi (Lab)", "lab", None, 0),
    ("pharmacy", "Kiran (Pharmacy)", "pharmacy", None, 0),
    ("billing", "Farah (Billing)", "billing", None, 0),
    ("manager", "Mr. D. Mehta (Management)", "management", None, 0),
]
DEMO_PASSWORD = "demo123"

LAB_TESTS = [
    ("CBC", "Complete blood count", "EDTA blood", "-", "see report", 350),
    ("HB", "Haemoglobin", "EDTA blood", "g/dL", "12.0-17.0", 150),
    ("FBS", "Fasting blood sugar", "Fluoride plasma", "mg/dL", "70-100", 120),
    ("CRP", "C-reactive protein", "Serum", "mg/L", "0-6", 450),
    ("LFT", "Liver function test", "Serum", "-", "see report", 650),
    ("RFT", "Kidney function test", "Serum", "-", "see report", 600),
    ("DENG", "Dengue NS1 antigen", "Serum", "-", "Negative", 800),
    ("CXR", "Chest X-ray PA view", "Radiology", "-", "Normal study", 600),
    ("USG", "Ultrasound abdomen", "Radiology", "-", "Normal study", 1200),
]

ITEMS = [
    ("PH001", "Paracetamol", "Demo-Para", "500 mg", "Tablet", 2.0, 800, 200),
    ("PH002", "Amoxicillin", "Demo-Amox", "500 mg", "Capsule", 6.5, 300, 100),
    ("PH003", "Cetirizine", "Demo-Cet", "10 mg", "Tablet", 1.5, 500, 100),
    ("PH004", "Cough syrup (dextromethorphan)", "Demo-Cof", "100 ml", "Syrup", 95.0, 60, 30),
    ("PH005", "ORS sachet", "Demo-ORS", "21 g", "Sachet", 20.0, 40, 50),
    ("PH006", "Pantoprazole", "Demo-Pan", "40 mg", "Tablet", 5.0, 400, 100),
    ("PH007", "Ibuprofen", "Demo-Ibu", "400 mg", "Tablet", 3.0, 25, 100),
    ("PH008", "Metformin", "Demo-Met", "500 mg", "Tablet", 2.5, 600, 150),
    ("PH009", "Normal saline", "Demo-NS", "500 ml", "IV fluid", 45.0, 120, 50),
    ("PH010", "Azithromycin", "Demo-Azi", "500 mg", "Tablet", 22.0, 90, 50),
]

FIRST = ["Priya", "Rahul", "Anjali", "Vikram", "Sneha", "Arjun", "Kavya", "Rohan", "Isha", "Aditya",
         "Neha", "Karan", "Pooja", "Sanjay", "Divya", "Manoj", "Lakshmi", "Imran", "Fatima", "George"]
LAST = ["S.", "K.", "M.", "R.", "P.", "D.", "N.", "T."]
REASONS = ["Fever and cough", "Headache", "Stomach pain", "Back pain", "Follow-up", "Skin rash",
           "Knee pain", "Routine check-up", "Ear pain", "Breathing difficulty"]


def _add_bill_item(conn, bill_id, source, desc, qty, price, at):
    conn.execute("INSERT INTO bill_items (bill_id, source, description, qty, unit_price, amount, created_at) "
                 "VALUES (?,?,?,?,?,?,?)", (bill_id, source, desc, qty, price, round(qty * price, 2), at))


def seed_demo(conn):
    rnd = random.Random(42)
    for code, name in DEPARTMENTS:
        conn.execute("INSERT INTO departments (code, name) VALUES (?,?)", (code, name))
    dept_id = {r["code"]: r["id"] for r in conn.execute("SELECT * FROM departments")}
    pw = generate_password_hash(DEMO_PASSWORD)
    for u, n, role, dept, fee in USERS:
        conn.execute("INSERT INTO users (username, name, role, password_hash, department_id, consult_fee) "
                     "VALUES (?,?,?,?,?,?)", (u, n, role, pw, dept_id.get(dept), fee))
    for t in LAB_TESTS:
        conn.execute("INSERT INTO lab_tests (code, name, sample, unit, normal_range, price) VALUES (?,?,?,?,?,?)", t)
    for it in ITEMS:
        conn.execute("INSERT INTO items (code, generic, brand, strength, form, price, stock, reorder_level) "
                     "VALUES (?,?,?,?,?,?,?,?)", it)
    wards = [("General Ward A", "GA", "General", 1500, 10), ("Semi-private B", "SB", "Semi-private", 3000, 6),
             ("Private C", "PC", "Private", 5000, 4), ("ICU", "ICU", "ICU", 12000, 4)]
    for ward, prefix, cls, rate, n in wards:
        for i in range(1, n + 1):
            conn.execute("INSERT INTO beds (ward, bed_no, bed_class, daily_rate) VALUES (?,?,?,?)",
                         (ward, f"{prefix}-{i:02d}", cls, rate))

    doctors = [r["id"] for r in conn.execute("SELECT id FROM users WHERE role='doctor'")]
    fee = {r["id"]: r["consult_fee"] for r in conn.execute("SELECT id, consult_fee FROM users WHERE role='doctor'")}
    today = date.today()
    # 40 demo patients
    pids = []
    for i in range(40):
        name = f"{rnd.choice(FIRST)} {rnd.choice(LAST)}"
        dob = (today - timedelta(days=rnd.randint(2, 75) * 365 + rnd.randint(0, 364))).isoformat()
        allergies = rnd.choice(["", "", "", "Penicillin", "Sulfa drugs", "Peanuts"])
        cur = conn.execute("INSERT INTO patients (uhid, name, gender, dob, phone, address, allergies, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           (f"UH{100001 + i}", name, rnd.choice(["F", "M"]), dob, f"98{rnd.randint(10000000, 99999999)}",
                            "Demo address", allergies, (today - timedelta(days=rnd.randint(0, 60))).isoformat() + " 10:00"))
        pids.append(cur.lastrowid)

    tests = list(conn.execute("SELECT * FROM lab_tests"))
    items = list(conn.execute("SELECT * FROM items"))
    # past 13 days of completed, paid OPD visits so the dashboard has history
    for d in range(13, 0, -1):
        day = today - timedelta(days=d)
        for k in range(rnd.randint(6, 14)):
            pid, doc = rnd.choice(pids), rnd.choice(doctors)
            at = f"{day.isoformat()} {9 + k % 8:02d}:{rnd.choice(['00', '15', '30', '45'])}"
            ap = conn.execute("INSERT INTO appointments (patient_id, doctor_id, date, time, reason, status, token, created_at) "
                              "VALUES (?,?,?,?,?,?,?,?)", (pid, doc, day.isoformat(), at[-5:], rnd.choice(REASONS), "done", k + 1, at)).lastrowid
            v = conn.execute("INSERT INTO visits (patient_id, doctor_id, appointment_id, date, complaints, diagnosis, status) "
                             "VALUES (?,?,?,?,?,?,?)", (pid, doc, ap, at, rnd.choice(REASONS), "Treated", "closed")).lastrowid
            b = conn.execute("INSERT INTO bills (patient_id, visit_id, status, created_at, closed_at) VALUES (?,?,?,?,?)",
                             (pid, v, "paid", at, at)).lastrowid
            _add_bill_item(conn, b, "Consultation", "Consultation", 1, fee[doc], at)
            if rnd.random() < 0.5:
                t = rnd.choice(tests)
                conn.execute("INSERT INTO lab_orders (visit_id, patient_id, test_id, status, result, ordered_at, reported_at) "
                             "VALUES (?,?,?,?,?,?,?)", (v, pid, t["id"], "reported", "Within normal limits", at, at))
                _add_bill_item(conn, b, "Lab", t["name"], 1, t["price"], at)
            if rnd.random() < 0.6:
                it = rnd.choice(items); q = rnd.choice([6, 10, 15])
                conn.execute("INSERT INTO prescriptions (visit_id, patient_id, item_id, dose, frequency, days, qty, status, created_at, dispensed_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?)", (v, pid, it["id"], "1", "Twice a day", 5, q, "dispensed", at, at))
                _add_bill_item(conn, b, "Pharmacy", f"{it['generic']} {it['strength']}", q, it["price"], at)
            total = conn.execute("SELECT SUM(amount) FROM bill_items WHERE bill_id=?", (b,)).fetchone()[0]
            conn.execute("INSERT INTO payments (bill_id, amount, mode, paid_at) VALUES (?,?,?,?)",
                         (b, total, rnd.choice(["UPI", "Cash", "Card"]), at))

    # today: a few booked appointments waiting for check-in
    for k, pid in enumerate(rnd.sample(pids, 6)):
        conn.execute("INSERT INTO appointments (patient_id, doctor_id, date, time, reason, status, token, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (pid, doctors[k % len(doctors)], today.isoformat(),
                                                  f"{10 + k // 2:02d}:{'00' if k % 2 == 0 else '30'}", rnd.choice(REASONS), "booked", None, now()))
    # current inpatients
    free = list(conn.execute("SELECT id, daily_rate FROM beds ORDER BY id"))
    for j, pid in enumerate(rnd.sample(pids, 9)):
        bed = free[j * 2]
        adm_at = (today - timedelta(days=rnd.randint(1, 4))).isoformat() + " 11:00"
        a = conn.execute("INSERT INTO admissions (patient_id, bed_id, doctor_id, reason, admitted_at, status) "
                         "VALUES (?,?,?,?,?,?)", (pid, bed["id"], rnd.choice(doctors), rnd.choice(REASONS), adm_at, "admitted")).lastrowid
        conn.execute("UPDATE beds SET status='occupied', patient_id=? WHERE id=?", (pid, bed["id"]))
        conn.execute("INSERT INTO bills (patient_id, admission_id, status, created_at) VALUES (?,?,?,?)", (pid, a, "open", adm_at))
    conn.commit()
