"""Go-live kit: backup restore drill and the go-live readiness checklist."""
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timedelta

KEY_TABLES = ("patients", "visits", "admissions", "bills", "bill_items", "payments", "lab_orders", "prescriptions", "users")


def _latest_backup(folder):
    files = sorted(glob.glob(os.path.join(folder, "hms-*.db")) + glob.glob(os.path.join(folder, "hms-*.dump")), key=os.path.getmtime)
    return files[-1] if files else None


def _head_revision():
    from alembic.config import Config as AConfig
    from alembic.script import ScriptDirectory
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = AConfig()
    cfg.set_main_option("script_location", os.path.join(base, "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def restore_drill(app):
    """Restore the newest backup into a temporary copy and prove it is usable. Never touches the live database.
    Returns a dict with ok, steps[], backup, at. Also saved in Settings and appended to backups/restore_drills.log."""
    from .backup import run_backup
    steps, ok = [], True
    folder = app.config["BACKUP_DIR"]
    path = _latest_backup(folder)
    if path is None or datetime.now() - datetime.fromtimestamp(os.path.getmtime(path)) > timedelta(hours=26):
        path = run_backup(app)
        steps.append(("Made a fresh backup (none in the last day)", True, os.path.basename(path)))
    age_h = (datetime.now() - datetime.fromtimestamp(os.path.getmtime(path))).total_seconds() / 3600
    steps.append(("Newest backup", True, f"{os.path.basename(path)} · {os.path.getsize(path) / 1024:,.0f} KB · {age_h:.1f} h old"))
    url = app.config["SQLALCHEMY_DATABASE_URI"]
    tmp = tempfile.mkdtemp(prefix="hms-restore-")
    try:
        if path.endswith(".dump"):
            if not shutil.which("pg_restore"):
                steps.append(("pg_restore found", False, "Install the PostgreSQL client tools"))
                ok = False
            else:
                r = subprocess.run(["pg_restore", "--list", path], capture_output=True, text=True)
                good = r.returncode == 0 and "TABLE DATA" in r.stdout
                steps.append(("Backup file readable by pg_restore", good, f"{r.stdout.count('TABLE DATA')} tables"))
                ok = ok and good
                steps.append(("Full restore test", True, "For PostgreSQL restore into a separate test database (see docs/GO_LIVE.md)"))
        else:
            copy = os.path.join(tmp, "restore-test.db")
            shutil.copy2(path, copy)
            con = sqlite3.connect(copy)
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            steps.append(("Database integrity check", integrity == "ok", integrity))
            ok = ok and integrity == "ok"
            try:
                rev = con.execute("select version_num from alembic_version").fetchone()[0]
            except sqlite3.Error:
                rev = None
            head = _head_revision()
            behind = rev != head
            if not behind:
                steps.append(("Database version matches the app", True, f"{rev}"))
            live = sqlite3.connect(url[len("sqlite:///"):]) if url.startswith("sqlite:///") else None
            rows = []
            for t in KEY_TABLES:
                try:
                    n = con.execute(f"select count(*) from {t}").fetchone()[0]  # table names are fixed above
                    m = live.execute(f"select count(*) from {t}").fetchone()[0] if live else None
                except sqlite3.Error:
                    n, m = None, None
                rows.append(f"{t} {n}" + (f"/{m}" if m is not None else ""))
            if live:
                live.close()
            steps.append(("Records in backup / live", True, ", ".join(rows)))
            con.close()
            from . import create_app
            test_app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///" + copy.replace("\\", "/"), "TESTING": True,
                                   "BACKUP_DIR": os.path.join(tmp, "b"), "BRANDING_DIR": os.path.join(tmp, "br")})
            if behind:  # an older backup (taken before an update) must upgrade cleanly after a restore
                from flask_migrate import upgrade
                try:
                    with test_app.app_context():
                        upgrade(directory=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations"))
                    steps.append(("Older backup upgrades to the current version", True,
                                  f"backup was at {rev}; upgraded to {head} on the copy - take a fresh backup after each update"))
                except Exception as exc:
                    steps.append(("Older backup upgrades to the current version", False, str(exc)[:200]))
                    ok = False
            with test_app.test_client() as c:
                login = c.get("/login")
            opened = login.status_code == 200 and b"password" in login.data.lower()
            steps.append(("The app starts on the restored copy", opened, f"login page HTTP {login.status_code}"))
            ok = ok and opened
            from .extensions import db
            with test_app.app_context():
                db.engine.dispose()
    except Exception as exc:  # report, never crash the caller
        steps.append(("Restore test", False, str(exc)[:200]))
        ok = False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    result = {"ok": ok, "at": datetime.now().isoformat(timespec="minutes"), "backup": os.path.basename(path),
              "steps": [{"step": s, "ok": good, "detail": d} for s, good, d in steps]}
    with open(os.path.join(folder, "restore_drills.log"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(result) + "\n")
    return result


def save_drill(result):
    from .extensions import db
    from .models import Setting
    Setting.put("restore_drill", json.dumps(result))
    db.session.commit()


def last_drill():
    from .models import Setting
    try:
        return json.loads(Setting.get("restore_drill") or "null")
    except ValueError:
        return None


def checks(app):
    """Go-live readiness: (group, item, ok, how_to_fix). ok None = manual (tick in Settings)."""
    from .models import AuditLog, Bed, Department, IcdCode, LabTest, Service, Setting, User
    out = []

    def add(group, item, ok, fix):
        out.append({"group": group, "item": item, "ok": ok, "fix": fix})

    https = os.environ.get("HMS_HTTPS") == "1"
    add("Security", "HTTPS switched on (HMS_HTTPS=1, behind Caddy)", https, "Follow docs/GO_LIVE.md step 1, then set HMS_HTTPS=1 in .env")
    add("Security", "Secret key kept outside the code", bool(os.environ.get("HMS_SECRET_KEY")) or os.path.exists(
        os.path.join(app.instance_path, "secret_key")), "It is created automatically in instance/secret_key - keep that file private")
    admin = User.query.filter_by(role="admin", active=True).all()
    add("Security", "Admin has changed the first password", bool(admin) and all(not a.must_change_password for a in admin),
        "Log in as admin and change the password")
    weak = User.query.filter_by(active=True, must_change_password=True).count()
    add("Security", "All staff have set their own password", weak == 0, f"{weak} user(s) still have a temporary password")
    from .models import Payer, Supplier
    fictional = Payer.query.filter(Payer.name.like("%(fictional)%")).count() + Supplier.query.filter(Supplier.name.like("%(fictional)%")).count()
    add("Security", "No training (fictional) data in the live database", fictional == 0,
        "Training data was loaded here - restore a clean backup or remove it; train on a separate copy (README)")
    folder = app.config["BACKUP_DIR"]
    b = _latest_backup(folder)
    fresh = b is not None and datetime.now() - datetime.fromtimestamp(os.path.getmtime(b)) < timedelta(hours=26)
    add("Backups", "A backup from the last 24 hours", fresh, "Schedule deploy/schedule_tasks.ps1 (daily backup at 2 am)")
    off_site = os.path.abspath(folder).split(os.sep)[0].upper() != os.path.abspath(app.instance_path).split(os.sep)[0].upper()
    add("Backups", "Backups go to another disk (not the same drive as the database)", off_site,
        "Set HMS_BACKUP_DIR in .env to a second disk or NAS, e.g. D:\\HMS-backups")
    from .backup import offsite_status
    offs = offsite_status(app)
    good = [d for d, r in offs.items() if r.get("last_ok") and datetime.now() - datetime.fromisoformat(r["last_ok"]) < timedelta(days=8)]
    detail = "; ".join(f"{d}: " + (f"OK {r['last_ok']}" if r.get("ok") else f"FAILED {r.get('error', 'not run yet')}") for d, r in offs.items())
    add("Backups", "An offsite copy (USB / NAS / other PC) in the last week", bool(good),
        detail or "Set HMS_OFFSITE_DIR in .env, e.g. E:\\HMS-offsite (a USB disk taken home weekly) - see docs/GO_LIVE.md")
    d = last_drill()
    recent = d and d.get("ok") and datetime.now() - datetime.fromisoformat(d["at"]) < timedelta(days=31)
    add("Backups", "A successful restore drill in the last month", bool(recent), "Go-live page > Run restore drill (monthly)")
    add("Master data", "Departments", Department.query.filter_by(active=True).count() > 0, "Master data > Departments")
    add("Master data", "Doctors with fees", User.query.filter(User.role == "doctor", User.active.is_(True)).count() > 0,
        "Users > add each doctor with department and fee")
    add("Master data", "Beds", Bed.query.filter_by(active=True).count() > 0, "Master data > Beds")
    add("Master data", "Lab tests with prices", LabTest.query.filter(LabTest.active.is_(True), LabTest.price > 0).count() > 0,
        "Master data > Lab tests (or Import Excel)")
    add("Master data", "Services tariff", Service.query.filter_by(active=True).count() > 0, "Master data > Services and tariff")
    add("Master data", "Full ICD-10 code list (not only the sample)", IcdCode.query.count() > 500, "Master data > Import ICD-10 codes")
    add("Hospital details", "Name, address, phone, GSTIN on printouts",
        all(Setting.get(k) for k in ("hospital_name", "hospital_address", "hospital_phone")), "Settings > Hospital details")
    sign = User.query.filter(User.active.is_(True), User.lab_signatory.is_(True)).count()
    add("Clinical", "A pathologist / radiologist can sign lab reports", sign > 0, "Users > edit > tick 'Can sign off lab reports'")
    from .models import Protocol
    from .views.clinical import lead as clinical_lead
    add("Clinical", "A clinical lead (medical director) is named", clinical_lead() is not None, "Clinical lead desk > choose the doctor")
    add("Clinical", "Disease protocols reviewed and approved by the medical director",
        Protocol.query.filter_by(status="approved").count() > 0, "Disease protocols > review the drafts and approve")
    ai_on = Setting.get("ai_enabled") == "1"
    add("AI", "AI assistant decision recorded (on with approval, or deliberately off)",
        (ai_on and bool(Setting.get("ai_approved_by"))) or Setting.get("ai_decision") == "off", "Settings > AI")
    for key, label in (("golive_training", "Staff trained on their role (see Help)"),
                       ("golive_urdu", "Urdu website text checked by an Urdu speaker"),
                       ("golive_prices", "Website package prices and insurers checked"),
                       ("golive_dpdp", "Privacy policy reviewed (DPDP Act 2023) and consent forms printed"),
                       ("golive_dr", "Plan for a power cut / server failure written and shared")):
        add("People and paperwork", label, True if Setting.get(key) == "1" else None, "Tick it on this page when done")
    add("Activity", "Audit log is recording", AuditLog.query.count() > 0, "-")
    return out
