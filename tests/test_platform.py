"""Multi-hospital platform test: two hospitals with separate databases behind one server, plus the console.

Run from the hospital_app folder:   python tests/test_platform.py      (uses a temporary folder only)
"""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp()

from werkzeug.test import Client  # noqa: E402

from hms.multi import Dispatcher, provision  # noqa: E402
from hms.multi.registry import Registry  # noqa: E402

passed = 0


def check(cond, msg):
    global passed
    if not cond:
        print("  FAILED -", msg)
        raise SystemExit(1)
    passed += 1
    print("  ok -", msg)


def token(html):
    m = re.search(rb'name="csrf" value="([^"]+)"', html)
    return m.group(1).decode() if m else ""


def text(r):
    return r.get_data()


print("1. Two hospitals, separate databases")
reg = Registry(TMP)
ha, pw_a = provision(reg, "alpha", "Alpha Hospital", hosts=["hms.alpha.local"], admin_name="Alpha Admin")
reg.update("alpha", is_default=True)
hb, pw_b = provision(reg, "beta", "Beta Hospital", hosts=["hms.beta.local"], admin_name="Beta Admin", theme="teal")
check(os.path.exists(os.path.join(TMP, "hospitals", "alpha", "hospital.db")) and os.path.exists(os.path.join(TMP, "hospitals", "beta", "hospital.db")),
      "each hospital gets its own database file")
try:
    provision(reg, "alpha", "Again")
    check(False, "duplicate code refused")
except ValueError:
    check(True, "a hospital code can be used only once")
try:
    reg.add("Bad Code!", "x")
    check(False, "bad code refused")
except ValueError:
    check(True, "hospital codes are checked")
d = Dispatcher(TMP)
web = Client(d)
r = web.get("/h/alpha/login")
check(r.status_code == 200 and b"Alpha Hospital" in text(r), "Alpha opens at /h/alpha/")
r = web.get("/h/beta/login")
check(r.status_code == 200 and b"Beta Hospital" in text(r) and b"theme-teal" in text(r), "Beta opens at /h/beta/ with its own name and theme")
r = web.get("/login", headers={"Host": "hms.beta.local"})
check(b"Beta Hospital" in text(r), "a hospital's own web address goes to that hospital")
r = web.get("/login")
check(b"Alpha Hospital" in text(r), "the default hospital is served at /")
check(b'action="/h/alpha' in text(web.get("/h/alpha/login")) or b"/h/alpha/" in text(web.get("/h/alpha/login")),
      "links inside a hospital keep its /h/<code>/ address")

print("2. Logging in and keeping data apart")
a = Client(d)
r = a.get("/h/alpha/login")
r = a.post("/h/alpha/login", data={"csrf": token(text(r)), "username": "admin", "password": pw_a})
check(r.status_code == 302 and "change-password" in r.headers["Location"], "Alpha's admin logs in with the temporary password")
r = a.get("/h/alpha/change-password")
new_a = "AlphaSecure2026x"
r = a.post("/h/alpha/change-password", data={"csrf": token(text(r)), "current": pw_a, "new": new_a, "new2": new_a}, follow_redirects=True)
check(b"Password changed" in text(r), "Alpha's admin sets a new password")
r = a.get("/h/alpha/patients/new")
r = a.post("/h/alpha/patients/new", data={"csrf": token(text(r)), "name": "Alpha Patient", "phone": "9800000001", "gender": "F",
                                           "dob": "1990-01-01", "consent": "1"}, follow_redirects=True)
check(b"Alpha Patient" in text(r), "Alpha registers a patient")
r = a.get("/h/beta/patients/")
check(r.status_code == 302 and "/h/beta/login" in r.headers["Location"], "being logged in to Alpha does not log you in to Beta")
with d.app_for("beta").app_context():
    from hms.models import Patient
    check(Patient.query.count() == 0, "Beta's database has none of Alpha's patients")
with d.app_for("alpha").app_context():
    check(Patient.query.filter_by(name="Alpha Patient").count() == 1, "Alpha's patient is in Alpha's database")
r = a.get("/h/beta/login")
r = a.post("/h/beta/login", data={"csrf": token(text(r)), "username": "admin", "password": new_a})
check(b"Wrong username or password" in text(r), "Alpha's password does not work at Beta (separate staff accounts)")

print("3. Modules per hospital, inactive hospital")
r = a.get("/h/alpha/ot/")
check(r.status_code == 200, "Alpha has the operation theatre")
reg.update("alpha", disabled_modules=["ot", "website"])
d.reload("alpha")
r = a.get("/h/alpha/ot/")
check(r.status_code == 404, "a module switched off for a hospital cannot be opened")
r = a.get("/h/alpha/dashboard")
check(b"/h/alpha/ot/" not in text(r) and r.status_code == 200, "and it disappears from that hospital's menu")
r = a.get("/h/alpha/")
check(r.status_code == 302 and "/login" in r.headers["Location"], "with the website switched off, the address goes to staff login")
check(Client(d).get("/h/beta/ot/").status_code in (302, 200), "the other hospital keeps its modules")
reg.update("beta", active=False)
check(Client(d).get("/h/beta/login").status_code == 503, "an inactive hospital is closed")
reg.update("beta", active=True)
check(Client(d).get("/h/nosuch/login").status_code == 404, "an unknown hospital code gives 404")

print("4. Platform console")
con = Client(d)
r = con.get("/platform/")
check(r.status_code == 302 and "/platform/login" in r.headers["Location"], "the console needs its own login")
check(b"platform-admin" in text(con.get("/platform/login")), "without a platform admin the console says how to create one")
reg.add_admin("owner", "OwnerPass2026x")
r = con.get("/platform/login")
check(con.post("/platform/login", data={"username": "owner", "password": "x"}).status_code == 400, "console forms need the CSRF token")
t = token(text(r))
for _ in range(5):
    r = con.post("/platform/login", data={"csrf": t, "username": "owner", "password": "wrong"})
r = con.post("/platform/login", data={"csrf": t, "username": "owner", "password": "OwnerPass2026x"}, follow_redirects=True)
check(b"Too many wrong passwords" in text(r), "the console locks after 5 wrong passwords")
con2 = Client(d)
t = token(text(con2.get("/platform/login")))
r = con2.post("/platform/login", data={"csrf": t, "username": "owner", "password": "OwnerPass2026x"}, follow_redirects=True)
check(b"Alpha Hospital" in text(r) and b"Beta Hospital" in text(r), "the platform admin sees all hospitals")
check(Client(d).get("/h/alpha/admin/settings").status_code == 302, "the console login does not open a hospital")
t = token(text(r))
r = con2.post("/platform/new", data={"csrf": t, "code": "gamma", "name": "Gamma Clinic", "hosts": "hms.beta.local", "admin_username": "admin"},
              follow_redirects=True)
check(b"already used" in text(r), "a web address cannot belong to two hospitals")
r = con2.post("/platform/new", data={"csrf": t, "code": "gamma", "name": "Gamma Clinic", "hosts": "", "admin_username": "gadmin",
                                     "admin_name": "G Admin", "theme": "green"})
check(b"Gamma Clinic created" in text(r) and b"temporary password" in text(r), "console creates a hospital and shows its first password once")
check(b"Gamma Clinic" in text(Client(d).get("/h/gamma/login")), "the new hospital is live at once")
r = con2.get("/platform/h/beta")
r = con2.post("/platform/h/beta", data={"csrf": token(text(r)), "action": "save", "name": "Beta Hospital", "hosts": "hms.beta.local",
                                         "active": "1", "m_lab": "1", "m_pharmacy": "1", "m_ipd": "1", "m_website": "1"}, follow_redirects=True)
check(b"Saved" in text(r) and set(reg.get("beta")["disabled_modules"]) == {"ot", "insurance", "ai", "protocols"},
      "console switches modules off for one hospital")
r = con2.post("/platform/h/alpha", data={"csrf": token(text(r)), "action": "save", "name": "Alpha Hospital", "active": ""}, follow_redirects=True)
check(b"default hospital cannot be deactivated" in text(r), "the default hospital cannot be switched off by mistake")
r = con2.post("/platform/h/beta", data={"csrf": token(text(r)), "action": "backup"}, follow_redirects=True)
check(b"Backup saved" in text(r) and os.listdir(os.path.join(TMP, "hospitals", "beta", "backups")), "console backs up a hospital into its own folder")
check(not os.listdir(os.path.join(TMP, "hospitals", "gamma", "backups")), "other hospitals' backup folders are untouched")
r = con2.post("/platform/h/beta", data={"csrf": token(text(r)), "action": "drill"}, follow_redirects=True)
check(b"Restore drill passed" in text(r), "console runs a hospital's restore drill")

print(f"\nALL {passed} PLATFORM CHECKS PASSED")
for code in ("alpha", "beta", "gamma"):
    try:
        from hms.extensions import db
        with d.app_for(code).app_context():
            db.engine.dispose()
    except Exception:
        pass
shutil.rmtree(TMP, ignore_errors=True)
