"""Hospital Management System - version 1 (demo).

Run:  python app.py   then open http://127.0.0.1:5000
All demo logins use the password  demo123  (see README.md).
"""
import os
import secrets
from datetime import date, datetime, timedelta
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("HMS_SECRET") or secrets.token_hex(32)

ROLE_HOME = {"admin": "dashboard", "management": "dashboard", "reception": "appointments", "doctor": "queue",
             "nurse": "queue", "lab": "lab", "pharmacy": "pharmacy", "billing": "billing"}
NAV = [  # (endpoint, label, roles)
    ("dashboard", "Dashboard", {"admin", "management"}),
    ("appointments", "Appointments", {"admin", "reception", "doctor", "nurse"}),
    ("queue", "OPD queue", {"admin", "doctor", "nurse"}),
    ("patients", "Patients", {"admin", "reception", "doctor", "nurse", "billing", "lab", "pharmacy"}),
    ("beds", "Beds & wards", {"admin", "reception", "doctor", "nurse", "management"}),
    ("lab", "Lab", {"admin", "lab", "doctor"}),
    ("pharmacy", "Pharmacy", {"admin", "pharmacy"}),
    ("billing", "Billing", {"admin", "billing", "reception", "management"}),
    ("users", "Users", {"admin"}),
    ("audit", "Audit log", {"admin", "management"}),
]


# --------------------------------------------------------------------------- plumbing
def get_db():
    if "db" not in g:
        g.db = db.connect()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@app.template_filter("inr")
def inr(v):
    v = float(v or 0)
    return "₹" + f"{v:,.0f}" if v == int(v) else "₹" + f"{v:,.2f}"


@app.template_filter("age")
def age(dob):
    try:
        d = date.fromisoformat(dob)
    except (TypeError, ValueError):
        return ""
    t = date.today()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))


@app.context_processor
def inject():
    user = g.get("user")
    nav = [(e, l) for e, l, roles in NAV if user and user["role"] in roles]
    return {"me": user, "nav": nav, "csrf_token": session.get("csrf", ""), "today": date.today().isoformat()}


@app.before_request
def load_user_and_check_csrf():
    g.user = None
    if "uid" in session:
        g.user = get_db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400, "Form expired. Go back, refresh the page and try again.")


def login_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if g.user is None:
                return redirect(url_for("login", next=request.path))
            if roles and g.user["role"] not in roles and g.user["role"] != "admin":
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def audit(action, entity, entity_id=None):
    get_db().execute("INSERT INTO audit_log (user_id, action, entity, entity_id, at) VALUES (?,?,?,?,?)",
                     (g.user["id"] if g.user else None, action, entity, entity_id, db.now()))


def one(sql, *args):
    return get_db().execute(sql, args).fetchone()


def rows(sql, *args):
    return get_db().execute(sql, args).fetchall()


# --------------------------------------------------------------------------- billing helpers
def bill_for(patient_id, visit_id=None, admission_id=None):
    """Return the open bill for an admission (IPD) or a visit (OPD), creating it if needed."""
    conn = get_db()
    if admission_id:
        b = one("SELECT * FROM bills WHERE admission_id=?", admission_id)
        if b:
            return b["id"]
        return conn.execute("INSERT INTO bills (patient_id, admission_id, created_at) VALUES (?,?,?)",
                            (patient_id, admission_id, db.now())).lastrowid
    b = one("SELECT * FROM bills WHERE visit_id=?", visit_id)
    if b:
        return b["id"]
    return conn.execute("INSERT INTO bills (patient_id, visit_id, created_at) VALUES (?,?,?)",
                        (patient_id, visit_id, db.now())).lastrowid


def charge(bill_id, source, desc, qty, price):
    conn = get_db()
    conn.execute("INSERT INTO bill_items (bill_id, source, description, qty, unit_price, amount, created_at) "
                 "VALUES (?,?,?,?,?,?,?)", (bill_id, source, desc, qty, price, round(qty * price, 2), db.now()))
    conn.execute("UPDATE bills SET status='open', closed_at=NULL WHERE id=? AND status='paid'", (bill_id,))


def bill_totals(bill_id):
    total = one("SELECT COALESCE(SUM(amount),0) t FROM bill_items WHERE bill_id=?", bill_id)["t"]
    paid = one("SELECT COALESCE(SUM(amount),0) p FROM payments WHERE bill_id=?", bill_id)["p"]
    return round(total, 2), round(paid, 2), round(total - paid, 2)


def visit_bill(visit):
    return bill_for(visit["patient_id"], visit_id=visit["id"], admission_id=visit["admission_id"])


# --------------------------------------------------------------------------- auth
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = one("SELECT * FROM users WHERE username=?", request.form.get("username", "").strip().lower())
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            session.clear()
            session["uid"] = u["id"]
            session["csrf"] = secrets.token_hex(16)
            g.user = u
            audit("login", "user", u["id"]); get_db().commit()
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for(ROLE_HOME[u["role"]]))
        flash("Wrong username or password.", "error")
    return render_template("login.html", users=db.USERS, demo_pw=db.DEMO_PASSWORD)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required()
def home():
    return redirect(url_for(ROLE_HOME[g.user["role"]]))


# --------------------------------------------------------------------------- dashboard
@app.route("/dashboard")
@login_required("management")
def dashboard():
    t = date.today().isoformat()
    k = {
        "appts": one("SELECT COUNT(*) c FROM appointments WHERE date=?", t)["c"],
        "waiting": one("SELECT COUNT(*) c FROM appointments WHERE date=? AND status='checked_in'", t)["c"],
        "seen": one("SELECT COUNT(*) c FROM appointments WHERE date=? AND status='done'", t)["c"],
        "beds_total": one("SELECT COUNT(*) c FROM beds")["c"],
        "beds_occ": one("SELECT COUNT(*) c FROM beds WHERE status='occupied'")["c"],
        "billed": one("SELECT COALESCE(SUM(amount),0) s FROM bill_items WHERE substr(created_at,1,10)=?", t)["s"],
        "collected": one("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE substr(paid_at,1,10)=?", t)["s"],
        "lab_pending": one("SELECT COUNT(*) c FROM lab_orders WHERE status!='reported'")["c"],
        "rx_pending": one("SELECT COUNT(*) c FROM prescriptions WHERE status='pending'")["c"],
        "low_stock": one("SELECT COUNT(*) c FROM items WHERE stock<=reorder_level")["c"],
        "claims": one("SELECT COUNT(*) c FROM bills WHERE payer='Insurance' AND claim_status IN ('Prepared','Submitted')")["c"],
    }
    outstanding = 0.0
    for b in rows("SELECT id FROM bills WHERE status='open'"):
        outstanding += bill_totals(b["id"])[2]
    k["outstanding"] = outstanding
    k["occ_pct"] = round(100 * k["beds_occ"] / k["beds_total"]) if k["beds_total"] else 0
    days = []
    for i in range(13, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        billed = one("SELECT COALESCE(SUM(amount),0) s FROM bill_items WHERE substr(created_at,1,10)=?", d)["s"]
        visits = one("SELECT COUNT(*) c FROM appointments WHERE date=? AND status IN ('done','in_consult','checked_in')", d)["c"]
        days.append({"d": d, "label": date.fromisoformat(d).strftime("%d %b"), "billed": billed, "visits": visits})
    maxb = max([x["billed"] for x in days] + [1]); maxv = max([x["visits"] for x in days] + [1])
    depts = rows("SELECT dp.name, COUNT(v.id) n FROM visits v JOIN users u ON u.id=v.doctor_id "
                 "JOIN departments dp ON dp.id=u.department_id WHERE substr(v.date,1,10)>=? GROUP BY dp.name ORDER BY n DESC",
                 (date.today() - timedelta(days=13)).isoformat())
    sources = rows("SELECT source, SUM(amount) s FROM bill_items WHERE substr(created_at,1,10)>=? GROUP BY source ORDER BY s DESC",
                   (date.today() - timedelta(days=13)).isoformat())
    return render_template("dashboard.html", k=k, days=days, maxb=maxb, maxv=maxv, depts=depts, sources=sources)


# --------------------------------------------------------------------------- patients
@app.route("/patients")
@login_required("reception", "doctor", "nurse", "billing", "lab", "pharmacy")
def patients():
    q = request.args.get("q", "").strip()
    if q:
        like = f"%{q}%"
        ps = rows("SELECT * FROM patients WHERE name LIKE ? OR uhid LIKE ? OR phone LIKE ? ORDER BY id DESC LIMIT 100", like, like, like)
    else:
        ps = rows("SELECT * FROM patients ORDER BY id DESC LIMIT 100")
    return render_template("patients.html", patients=ps, q=q)


@app.route("/patients/new", methods=["GET", "POST"])
@login_required("reception")
def patient_new():
    if request.method == "POST":
        f = request.form
        if not f.get("name", "").strip() or not f.get("phone", "").strip():
            flash("Name and mobile number are required.", "error")
            return render_template("patient_form.html", f=f)
        conn = get_db()
        last = one("SELECT MAX(id) m FROM patients")["m"] or 0
        pid = conn.execute("INSERT INTO patients (uhid, name, gender, dob, phone, address, allergies, abha, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?)",
                           (f"UH{100001 + last}", f["name"].strip(), f.get("gender", ""), f.get("dob", ""), f["phone"].strip(),
                            f.get("address", ""), f.get("allergies", ""), f.get("abha", ""), db.now())).lastrowid
        audit("register", "patient", pid); conn.commit()
        flash("Patient registered.", "ok")
        return redirect(url_for("patient_detail", pid=pid))
    return render_template("patient_form.html", f={})


@app.route("/patients/<int:pid>")
@login_required("reception", "doctor", "nurse", "billing", "lab", "pharmacy")
def patient_detail(pid):
    p = one("SELECT * FROM patients WHERE id=?", pid) or abort(404)
    visits = rows("SELECT v.*, u.name doctor FROM visits v JOIN users u ON u.id=v.doctor_id WHERE v.patient_id=? ORDER BY v.id DESC", pid)
    labs = rows("SELECT o.*, t.name test, t.unit, t.normal_range FROM lab_orders o JOIN lab_tests t ON t.id=o.test_id "
                "WHERE o.patient_id=? ORDER BY o.id DESC", pid)
    rx = rows("SELECT r.*, i.generic, i.strength, i.form FROM prescriptions r JOIN items i ON i.id=r.item_id "
              "WHERE r.patient_id=? ORDER BY r.id DESC", pid)
    bills = []
    for b in rows("SELECT * FROM bills WHERE patient_id=? ORDER BY id DESC", pid):
        bills.append((b, *bill_totals(b["id"])))
    adm = rows("SELECT a.*, b.bed_no, b.ward FROM admissions a JOIN beds b ON b.id=a.bed_id WHERE a.patient_id=? ORDER BY a.id DESC", pid)
    doctors = rows("SELECT u.*, d.name dept FROM users u LEFT JOIN departments d ON d.id=u.department_id WHERE role='doctor'")
    return render_template("patient_detail.html", p=p, visits=visits, labs=labs, rx=rx, bills=bills, adm=adm, doctors=doctors)


# --------------------------------------------------------------------------- appointments
@app.route("/appointments")
@login_required("reception", "doctor", "nurse")
def appointments():
    d = request.args.get("date") or date.today().isoformat()
    aps = rows("SELECT a.*, p.name, p.uhid, p.phone, u.name doctor, dp.name dept FROM appointments a "
               "JOIN patients p ON p.id=a.patient_id JOIN users u ON u.id=a.doctor_id "
               "LEFT JOIN departments dp ON dp.id=u.department_id WHERE a.date=? ORDER BY a.time", d)
    doctors = rows("SELECT u.*, dp.name dept FROM users u LEFT JOIN departments dp ON dp.id=u.department_id WHERE role='doctor'")
    pats = rows("SELECT id, uhid, name, phone FROM patients ORDER BY name")
    return render_template("appointments.html", aps=aps, d=d, doctors=doctors, pats=pats)


@app.route("/appointments/new", methods=["POST"])
@login_required("reception")
def appointment_new():
    f = request.form
    pid, doc = f.get("patient_id", type=int), f.get("doctor_id", type=int)
    if not one("SELECT id FROM patients WHERE id=?", pid) or not one("SELECT id FROM users WHERE id=? AND role='doctor'", doc):
        flash("Choose a patient and a doctor.", "error")
        return redirect(url_for("appointments", date=f.get("date")))
    clash = one("SELECT id FROM appointments WHERE doctor_id=? AND date=? AND time=? AND status!='cancelled'", doc, f.get("date"), f.get("time"))
    if clash:
        flash("That doctor already has an appointment at this time.", "error")
        return redirect(url_for("appointments", date=f.get("date")))
    aid = get_db().execute("INSERT INTO appointments (patient_id, doctor_id, date, time, reason, created_at) VALUES (?,?,?,?,?,?)",
                           (pid, doc, f.get("date"), f.get("time"), f.get("reason", ""), db.now())).lastrowid
    audit("book", "appointment", aid); get_db().commit()
    flash("Appointment booked. The patient gets an SMS reminder (simulated).", "ok")
    return redirect(url_for("appointments", date=f.get("date")))


@app.route("/appointments/<int:aid>/checkin", methods=["POST"])
@login_required("reception")
def checkin(aid):
    a = one("SELECT * FROM appointments WHERE id=?", aid) or abort(404)
    if a["status"] != "booked":
        flash("This appointment is already checked in or closed.", "error")
        return redirect(url_for("appointments", date=a["date"]))
    conn = get_db()
    token = (one("SELECT MAX(token) m FROM appointments WHERE date=? AND doctor_id=?", a["date"], a["doctor_id"])["m"] or 0) + 1
    conn.execute("UPDATE appointments SET status='checked_in', token=? WHERE id=?", (token, aid))
    vid = conn.execute("INSERT INTO visits (patient_id, doctor_id, appointment_id, date) VALUES (?,?,?,?)",
                       (a["patient_id"], a["doctor_id"], aid, db.now())).lastrowid
    doc = one("SELECT * FROM users WHERE id=?", a["doctor_id"])
    charge(bill_for(a["patient_id"], visit_id=vid), "Consultation", f"Consultation - {doc['name']}", 1, doc["consult_fee"])
    audit("check-in", "appointment", aid); conn.commit()
    flash(f"Checked in. Token {token}. Consultation fee added to the bill.", "ok")
    return redirect(url_for("appointments", date=a["date"]))


@app.route("/appointments/<int:aid>/cancel", methods=["POST"])
@login_required("reception")
def cancel_appt(aid):
    a = one("SELECT * FROM appointments WHERE id=?", aid) or abort(404)
    if a["status"] == "booked":
        get_db().execute("UPDATE appointments SET status='cancelled' WHERE id=?", (aid,))
        audit("cancel", "appointment", aid); get_db().commit()
    return redirect(url_for("appointments", date=a["date"]))


# --------------------------------------------------------------------------- OPD queue + visit
@app.route("/queue")
@login_required("doctor", "nurse")
def queue():
    t = date.today().isoformat()
    sql = ("SELECT a.*, v.id visit_id, v.temp, v.bp, p.name, p.uhid, p.gender, p.dob, p.allergies, u.name doctor "
           "FROM appointments a JOIN visits v ON v.appointment_id=a.id JOIN patients p ON p.id=a.patient_id "
           "JOIN users u ON u.id=a.doctor_id WHERE a.date=? AND a.status IN ('checked_in','in_consult')")
    if g.user["role"] == "doctor":
        q = rows(sql + " AND a.doctor_id=? ORDER BY a.token", t, g.user["id"])
    else:
        q = rows(sql + " ORDER BY a.token", t)
    rounds = []
    if g.user["role"] == "doctor":
        rounds = rows("SELECT a.*, p.name, p.uhid, b.bed_no, b.ward FROM admissions a JOIN patients p ON p.id=a.patient_id "
                      "JOIN beds b ON b.id=a.bed_id WHERE a.status='admitted' AND a.doctor_id=?", g.user["id"])
    return render_template("queue.html", q=q, rounds=rounds)


@app.route("/visits/<int:vid>")
@login_required("doctor", "nurse")
def visit(vid):
    v = one("SELECT v.*, u.name doctor FROM visits v JOIN users u ON u.id=v.doctor_id WHERE v.id=?", vid) or abort(404)
    if g.user["role"] == "doctor" and v["appointment_id"] and v["status"] == "open":
        get_db().execute("UPDATE appointments SET status='in_consult' WHERE id=? AND status='checked_in'", (v["appointment_id"],))
        get_db().commit()
    p = one("SELECT * FROM patients WHERE id=?", v["patient_id"])
    history = rows("SELECT v.*, u.name doctor FROM visits v JOIN users u ON u.id=v.doctor_id WHERE v.patient_id=? AND v.id!=? "
                   "ORDER BY v.id DESC LIMIT 5", p["id"], vid)
    labs = rows("SELECT o.*, t.name test, t.unit, t.normal_range FROM lab_orders o JOIN lab_tests t ON t.id=o.test_id "
                "WHERE o.visit_id=? ORDER BY o.id", vid)
    past_labs = rows("SELECT o.*, t.name test, t.unit FROM lab_orders o JOIN lab_tests t ON t.id=o.test_id "
                     "WHERE o.patient_id=? AND o.visit_id!=? AND o.status='reported' ORDER BY o.id DESC LIMIT 5", p["id"], vid)
    rx = rows("SELECT r.*, i.generic, i.strength, i.form FROM prescriptions r JOIN items i ON i.id=r.item_id WHERE r.visit_id=?", vid)
    return render_template("visit.html", v=v, p=p, history=history, labs=labs, past_labs=past_labs, rx=rx,
                           tests=rows("SELECT * FROM lab_tests ORDER BY name"), items=rows("SELECT * FROM items ORDER BY generic"))


def _open_visit(vid):
    v = one("SELECT * FROM visits WHERE id=?", vid) or abort(404)
    if v["status"] != "open":
        flash("This visit is closed.", "error")
        return None
    return v


@app.route("/visits/<int:vid>/vitals", methods=["POST"])
@login_required("doctor", "nurse")
def visit_vitals(vid):
    v = _open_visit(vid)
    if v:
        f = request.form
        get_db().execute("UPDATE visits SET temp=?, bp=?, pulse=?, spo2=?, weight=? WHERE id=?",
                         (f.get("temp", ""), f.get("bp", ""), f.get("pulse", ""), f.get("spo2", ""), f.get("weight", ""), vid))
        audit("vitals", "visit", vid); get_db().commit(); flash("Vitals saved.", "ok")
    return redirect(url_for("visit", vid=vid))


@app.route("/visits/<int:vid>/notes", methods=["POST"])
@login_required("doctor")
def visit_notes(vid):
    v = _open_visit(vid)
    if v:
        f = request.form
        get_db().execute("UPDATE visits SET complaints=?, diagnosis=?, notes=? WHERE id=?",
                         (f.get("complaints", ""), f.get("diagnosis", ""), f.get("notes", ""), vid))
        audit("notes", "visit", vid); get_db().commit(); flash("Notes saved.", "ok")
    return redirect(url_for("visit", vid=vid))


@app.route("/visits/<int:vid>/lab", methods=["POST"])
@login_required("doctor")
def visit_lab(vid):
    v = _open_visit(vid)
    if v:
        conn = get_db()
        ids = request.form.getlist("test_id", type=int)
        for tid in ids:
            t = one("SELECT * FROM lab_tests WHERE id=?", tid)
            if not t:
                continue
            conn.execute("INSERT INTO lab_orders (visit_id, patient_id, test_id, ordered_at) VALUES (?,?,?,?)",
                         (vid, v["patient_id"], tid, db.now()))
            charge(visit_bill(v), "Lab", t["name"], 1, t["price"])
        audit("order lab", "visit", vid); conn.commit()
        flash(f"{len(ids)} test(s) sent to the lab and added to the bill." if ids else "Pick at least one test.", "ok" if ids else "error")
    return redirect(url_for("visit", vid=vid))


@app.route("/visits/<int:vid>/rx", methods=["POST"])
@login_required("doctor")
def visit_rx(vid):
    v = _open_visit(vid)
    if v:
        f = request.form
        item = one("SELECT * FROM items WHERE id=?", f.get("item_id", type=int))
        days, qty = f.get("days", type=int) or 0, f.get("qty", type=int) or 0
        if not item or qty <= 0:
            flash("Choose a medicine and a quantity.", "error")
        else:
            p = one("SELECT allergies FROM patients WHERE id=?", v["patient_id"])
            get_db().execute("INSERT INTO prescriptions (visit_id, patient_id, item_id, dose, frequency, days, qty, created_at) "
                             "VALUES (?,?,?,?,?,?,?,?)", (vid, v["patient_id"], item["id"], f.get("dose", ""), f.get("frequency", ""), days, qty, db.now()))
            audit("prescribe", "visit", vid); get_db().commit()
            msg = "Prescription sent to the pharmacy."
            allergy = (p["allergies"] or "").lower()
            if allergy and (item["generic"].lower() in allergy or ("penicillin" in allergy and item["generic"].lower() in ("amoxicillin",))):
                msg += f" WARNING: patient allergy recorded: {p['allergies']}."
                flash(msg, "error")
            else:
                flash(msg, "ok")
    return redirect(url_for("visit", vid=vid))


@app.route("/visits/<int:vid>/close", methods=["POST"])
@login_required("doctor")
def visit_close(vid):
    v = _open_visit(vid)
    if v:
        get_db().execute("UPDATE visits SET status='closed' WHERE id=?", (vid,))
        if v["appointment_id"]:
            get_db().execute("UPDATE appointments SET status='done' WHERE id=?", (v["appointment_id"],))
        audit("close", "visit", vid); get_db().commit(); flash("Visit closed.", "ok")
        return redirect(url_for("queue"))
    return redirect(url_for("visit", vid=vid))


@app.route("/admissions/<int:adm_id>/round", methods=["POST"])
@login_required("doctor")
def ward_round(adm_id):
    a = one("SELECT * FROM admissions WHERE id=? AND status='admitted'", adm_id) or abort(404)
    vid = get_db().execute("INSERT INTO visits (patient_id, doctor_id, admission_id, date, complaints) VALUES (?,?,?,?,?)",
                           (a["patient_id"], g.user["id"], adm_id, db.now(), "Ward round")).lastrowid
    audit("ward round", "admission", adm_id); get_db().commit()
    return redirect(url_for("visit", vid=vid))


# --------------------------------------------------------------------------- lab
@app.route("/lab")
@login_required("lab", "doctor")
def lab():
    pending = rows("SELECT o.*, t.name test, t.unit, t.normal_range, t.sample, p.name, p.uhid, u.name doctor "
                   "FROM lab_orders o JOIN lab_tests t ON t.id=o.test_id JOIN patients p ON p.id=o.patient_id "
                   "JOIN visits v ON v.id=o.visit_id JOIN users u ON u.id=v.doctor_id "
                   "WHERE o.status!='reported' ORDER BY o.id")
    done = rows("SELECT o.*, t.name test, t.unit, p.name, p.uhid FROM lab_orders o JOIN lab_tests t ON t.id=o.test_id "
                "JOIN patients p ON p.id=o.patient_id WHERE o.status='reported' ORDER BY o.reported_at DESC LIMIT 15")
    return render_template("lab.html", pending=pending, done=done)


@app.route("/lab/<int:oid>/collect", methods=["POST"])
@login_required("lab")
def lab_collect(oid):
    get_db().execute("UPDATE lab_orders SET status='collected' WHERE id=? AND status='ordered'", (oid,))
    audit("collect sample", "lab_order", oid); get_db().commit()
    return redirect(url_for("lab"))


@app.route("/lab/<int:oid>/report", methods=["POST"])
@login_required("lab")
def lab_report(oid):
    result = request.form.get("result", "").strip()
    if not result:
        flash("Enter a result first.", "error")
        return redirect(url_for("lab"))
    get_db().execute("UPDATE lab_orders SET status='reported', result=?, flag=?, reported_at=?, reported_by=? WHERE id=?",
                     (result, request.form.get("flag", ""), db.now(), g.user["id"], oid))
    audit("report", "lab_order", oid); get_db().commit()
    flash("Report saved. It is now on the doctor's screen and the patient record.", "ok")
    return redirect(url_for("lab"))


# --------------------------------------------------------------------------- pharmacy
@app.route("/pharmacy")
@login_required("pharmacy")
def pharmacy():
    pending = rows("SELECT r.*, i.generic, i.brand, i.strength, i.form, i.stock, i.price, p.name, p.uhid, p.allergies, u.name doctor "
                   "FROM prescriptions r JOIN items i ON i.id=r.item_id JOIN patients p ON p.id=r.patient_id "
                   "JOIN visits v ON v.id=r.visit_id JOIN users u ON u.id=v.doctor_id WHERE r.status='pending' ORDER BY r.id")
    items = rows("SELECT * FROM items ORDER BY (stock<=reorder_level) DESC, generic")
    return render_template("pharmacy.html", pending=pending, items=items)


@app.route("/pharmacy/<int:rid>/dispense", methods=["POST"])
@login_required("pharmacy")
def dispense(rid):
    r = one("SELECT * FROM prescriptions WHERE id=? AND status='pending'", rid) or abort(404)
    item = one("SELECT * FROM items WHERE id=?", r["item_id"])
    if item["stock"] < r["qty"]:
        flash(f"Not enough stock of {item['generic']} ({item['stock']} left).", "error")
        return redirect(url_for("pharmacy"))
    conn = get_db()
    conn.execute("UPDATE items SET stock=stock-? WHERE id=?", (r["qty"], item["id"]))
    conn.execute("UPDATE prescriptions SET status='dispensed', dispensed_at=? WHERE id=?", (db.now(), rid))
    v = one("SELECT * FROM visits WHERE id=?", r["visit_id"])
    charge(visit_bill(v), "Pharmacy", f"{item['generic']} {item['strength']} {item['form']}", r["qty"], item["price"])
    audit("dispense", "prescription", rid); conn.commit()
    flash("Dispensed. Stock updated and medicines added to the bill.", "ok")
    return redirect(url_for("pharmacy"))


@app.route("/pharmacy/items/<int:iid>/restock", methods=["POST"])
@login_required("pharmacy")
def restock(iid):
    qty = request.form.get("qty", type=int) or 0
    if qty > 0:
        get_db().execute("UPDATE items SET stock=stock+? WHERE id=?", (qty, iid))
        audit("restock", "item", iid); get_db().commit()
        flash(f"Added {qty} to stock.", "ok")
    return redirect(url_for("pharmacy"))


# --------------------------------------------------------------------------- beds / IPD
@app.route("/beds")
@login_required("reception", "doctor", "nurse", "management")
def beds():
    bs = rows("SELECT b.*, p.name, p.uhid, a.id adm_id, a.admitted_at, u.name doctor FROM beds b "
              "LEFT JOIN admissions a ON a.bed_id=b.id AND a.status='admitted' "
              "LEFT JOIN patients p ON p.id=a.patient_id LEFT JOIN users u ON u.id=a.doctor_id ORDER BY b.id")
    wards = {}
    for b in bs:
        wards.setdefault(b["ward"], []).append(b)
    pats = rows("SELECT id, uhid, name FROM patients WHERE id NOT IN (SELECT patient_id FROM admissions WHERE status='admitted') ORDER BY name")
    doctors = rows("SELECT * FROM users WHERE role='doctor'")
    return render_template("beds.html", wards=wards, pats=pats, doctors=doctors,
                           free=[b for b in bs if b["status"] == "free"])


@app.route("/admit", methods=["POST"])
@login_required("reception", "doctor")
def admit():
    f = request.form
    pid, bid, doc = f.get("patient_id", type=int), f.get("bed_id", type=int), f.get("doctor_id", type=int)
    bed = one("SELECT * FROM beds WHERE id=? AND status='free'", bid)
    if not bed or not one("SELECT id FROM patients WHERE id=?", pid) or not one("SELECT id FROM users WHERE id=? AND role='doctor'", doc):
        flash("Choose a patient, a free bed and a doctor.", "error")
        return redirect(url_for("beds"))
    if one("SELECT id FROM admissions WHERE patient_id=? AND status='admitted'", pid):
        flash("This patient is already admitted.", "error")
        return redirect(url_for("beds"))
    conn = get_db()
    aid = conn.execute("INSERT INTO admissions (patient_id, bed_id, doctor_id, reason, admitted_at) VALUES (?,?,?,?,?)",
                       (pid, bid, doc, f.get("reason", ""), db.now())).lastrowid
    conn.execute("UPDATE beds SET status='occupied', patient_id=? WHERE id=?", (pid, bid))
    bill_for(pid, admission_id=aid)
    audit("admit", "admission", aid); conn.commit()
    flash(f"Admitted to bed {bed['bed_no']}.", "ok")
    return redirect(url_for("beds"))


@app.route("/admissions/<int:aid>/discharge", methods=["POST"])
@login_required("doctor", "reception")
def discharge(aid):
    a = one("SELECT * FROM admissions WHERE id=? AND status='admitted'", aid) or abort(404)
    bed = one("SELECT * FROM beds WHERE id=?", a["bed_id"])
    start = datetime.strptime(a["admitted_at"], "%Y-%m-%d %H:%M")
    days = max(1, (datetime.now().date() - start.date()).days)
    conn = get_db()
    charge(bill_for(a["patient_id"], admission_id=aid), "Bed", f"Bed {bed['bed_no']} ({bed['bed_class']}) x {days} day(s)", days, bed["daily_rate"])
    conn.execute("UPDATE admissions SET status='discharged', discharged_at=? WHERE id=?", (db.now(), aid))
    conn.execute("UPDATE beds SET status='cleaning', patient_id=NULL WHERE id=?", (bed["id"],))
    audit("discharge", "admission", aid); conn.commit()
    flash(f"Discharged. {days} bed day(s) added to the final bill. Bed {bed['bed_no']} marked for cleaning.", "ok")
    b = one("SELECT id FROM bills WHERE admission_id=?", aid)
    return redirect(url_for("bill", bid=b["id"]))


@app.route("/beds/<int:bid>/ready", methods=["POST"])
@login_required("nurse", "reception")
def bed_ready(bid):
    get_db().execute("UPDATE beds SET status='free' WHERE id=? AND status='cleaning'", (bid,))
    audit("bed ready", "bed", bid); get_db().commit()
    return redirect(url_for("beds"))


# --------------------------------------------------------------------------- billing
@app.route("/billing")
@login_required("billing", "reception", "management")
def billing():
    open_bills = []
    for b in rows("SELECT b.*, p.name, p.uhid FROM bills b JOIN patients p ON p.id=b.patient_id WHERE b.status='open' ORDER BY b.id DESC"):
        open_bills.append((b, *bill_totals(b["id"])))
    t = date.today().isoformat()
    paid_today = rows("SELECT pm.*, p.name, p.uhid, b.id bill_id FROM payments pm JOIN bills b ON b.id=pm.bill_id "
                      "JOIN patients p ON p.id=b.patient_id WHERE substr(pm.paid_at,1,10)=? ORDER BY pm.id DESC", t)
    claims = rows("SELECT b.*, p.name, p.uhid FROM bills b JOIN patients p ON p.id=b.patient_id WHERE b.payer='Insurance' ORDER BY b.id DESC")
    return render_template("billing.html", open_bills=open_bills, paid_today=paid_today, claims=claims)


@app.route("/bills/<int:bid>")
@login_required("billing", "reception", "management")
def bill(bid):
    b = one("SELECT b.*, p.name, p.uhid, p.phone FROM bills b JOIN patients p ON p.id=b.patient_id WHERE b.id=?", bid) or abort(404)
    items = rows("SELECT * FROM bill_items WHERE bill_id=? ORDER BY id", bid)
    pays = rows("SELECT * FROM payments WHERE bill_id=? ORDER BY id", bid)
    total, paid, bal = bill_totals(bid)
    adm = one("SELECT * FROM admissions WHERE id=?", b["admission_id"]) if b["admission_id"] else None
    return render_template("bill.html", b=b, items=items, pays=pays, total=total, paid=paid, bal=bal, adm=adm)


@app.route("/bills/<int:bid>/pay", methods=["POST"])
@login_required("billing", "reception")
def pay(bid):
    one("SELECT id FROM bills WHERE id=?", bid) or abort(404)
    amt = request.form.get("amount", type=float) or 0
    total, paid, bal = bill_totals(bid)
    if amt <= 0 or amt > bal + 0.001:
        flash(f"Enter an amount between 1 and {bal:,.2f}.", "error")
        return redirect(url_for("bill", bid=bid))
    conn = get_db()
    conn.execute("INSERT INTO payments (bill_id, amount, mode, paid_at, received_by) VALUES (?,?,?,?,?)",
                 (bid, amt, request.form.get("mode", "Cash"), db.now(), g.user["id"]))
    adm = one("SELECT a.status FROM bills b LEFT JOIN admissions a ON a.id=b.admission_id WHERE b.id=?", bid)
    if bal - amt <= 0.001 and (adm["status"] in (None, "discharged")):
        conn.execute("UPDATE bills SET status='paid', closed_at=? WHERE id=?", (db.now(), bid))
    audit("payment", "bill", bid); conn.commit()
    flash("Payment recorded. Receipt sent to the patient's phone (simulated).", "ok")
    return redirect(url_for("bill", bid=bid))


@app.route("/bills/<int:bid>/insurance", methods=["POST"])
@login_required("billing")
def insurance(bid):
    f = request.form
    status = f.get("claim_status", "Prepared")
    if status not in ("Prepared", "Submitted", "Approved", "Rejected"):
        abort(400)
    get_db().execute("UPDATE bills SET payer='Insurance', insurer=?, claim_status=? WHERE id=?", (f.get("insurer", ""), status, bid))
    audit(f"claim {status.lower()}", "bill", bid); get_db().commit()
    flash(f"Insurance claim marked {status}.", "ok")
    return redirect(url_for("bill", bid=bid))


# --------------------------------------------------------------------------- admin
@app.route("/users", methods=["GET", "POST"])
@login_required("admin")
def users():
    if request.method == "POST":
        f = request.form
        role = f.get("role")
        if role not in ROLE_HOME or not f.get("username") or not f.get("password"):
            flash("Username, password and a valid role are required.", "error")
        elif one("SELECT id FROM users WHERE username=?", f["username"].strip().lower()):
            flash("That username is taken.", "error")
        else:
            uid = get_db().execute("INSERT INTO users (username, name, role, password_hash, department_id, consult_fee) VALUES (?,?,?,?,?,?)",
                                   (f["username"].strip().lower(), f.get("name", ""), role, generate_password_hash(f["password"]),
                                    f.get("department_id", type=int), f.get("consult_fee", type=float) or 0)).lastrowid
            audit("create", "user", uid); get_db().commit(); flash("User created.", "ok")
    us = rows("SELECT u.*, d.name dept FROM users u LEFT JOIN departments d ON d.id=u.department_id ORDER BY role, name")
    return render_template("users.html", us=us, roles=sorted(ROLE_HOME), depts=rows("SELECT * FROM departments"))


@app.route("/audit", endpoint="audit")
@login_required("management")
def audit_view():
    log = rows("SELECT l.*, u.name, u.role FROM audit_log l LEFT JOIN users u ON u.id=l.user_id ORDER BY l.id DESC LIMIT 200")
    return render_template("audit.html", log=log)


@app.errorhandler(403)
def forbidden(_e):
    return render_template("message.html", title="Not allowed", text="Your role cannot open this page."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("message.html", title="Not found", text="That record does not exist."), 404


if __name__ == "__main__":
    db.init_db().close()
    print("Hospital app running at http://127.0.0.1:5000  (demo password: demo123)")
    app.run(debug=False, port=5000)
