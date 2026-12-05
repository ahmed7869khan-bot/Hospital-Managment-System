"""Import master data from Hospital_300Bed_Master_Data_Templates.xlsx.

Each sheet: row 1 title, row 2 headers, row 3 grey example (skipped), data from row 4.
Rows are matched by code, so importing the same file twice updates instead of duplicating.
"""
import secrets
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

from .extensions import db
from .models import ROLES, Bed, Department, Item, LabTest, Payer, Service, Supplier, User

ROLE_WORDS = {"doctor": "doctor", "consultant": "doctor", "nurse": "nurse", "sister": "nurse", "reception": "reception",
              "front desk": "reception", "lab": "lab", "laboratory": "lab", "radiology": "lab", "pharmacy": "pharmacy",
              "pharmacist": "pharmacy", "billing": "billing", "accounts": "billing", "insurance": "billing",
              "management": "management", "manager": "management", "admin": "admin"}


def _s(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    return str(v).strip()


def _num(v, default="0"):
    try:
        return Decimal(_s(v) or default)
    except InvalidOperation:
        raise ValueError(f"'{v}' is not a number")


def _int(v):
    return int(_num(v))


def _gst(v):
    g = _num(v)
    return g * 100 if 0 < g <= 1 else g  # 12% may arrive as 0.12


def _yes(v):
    return _s(v).lower() in ("y", "yes", "true", "1")


def _rows(ws):
    headers = [_s(c.value).lower() for c in ws[2]]
    for r in ws.iter_rows(min_row=4, values_only=True):
        if not any(_s(x) for x in r):
            continue
        yield {h: r[i] if i < len(r) else None for i, h in enumerate(headers) if h}


def _col(row, *starts):
    for k, v in row.items():
        if any(k.startswith(s) for s in starts):
            return v
    return None


def _upsert(model, key_field, key_value, stats):
    obj = model.query.filter(getattr(model, key_field) == key_value).first()
    if obj is None:
        obj = model(**{key_field: key_value})
        db.session.add(obj)
        stats["added"] += 1
    else:
        stats["updated"] += 1
    return obj


def import_workbook(stream, dry_run=False):
    wb = load_workbook(stream, data_only=True, read_only=False)
    report = {"dry_run": dry_run, "sheets": {}, "errors": [], "new_users": []}

    def sheet(prefix):
        for name in wb.sheetnames:
            if name.startswith(prefix):
                return wb[name]
        return None

    def run(prefix, label, fn):
        ws = sheet(prefix)
        stats = {"added": 0, "updated": 0, "skipped": 0}
        report["sheets"][label] = stats
        if ws is None:
            return
        for i, row in enumerate(_rows(ws), start=4):
            before_new, before_stats, before_users = set(db.session.new), dict(stats), len(report["new_users"])
            try:
                with db.session.no_autoflush:
                    if fn(row, stats) is False:
                        stats["skipped"] += 1
                db.session.flush()
            except (ValueError, InvalidOperation) as exc:
                # undo just this row: drop objects it created, reload ones it changed
                for obj in set(db.session.new) - before_new:
                    db.session.expunge(obj)
                for obj in list(db.session.dirty):
                    db.session.expire(obj)
                stats.update(before_stats)
                del report["new_users"][before_users:]
                stats["skipped"] += 1
                report["errors"].append(f"{ws.title} row {i}: {exc}")

    def dept(row, st):
        code = _s(_col(row, "dept code")).upper()
        if not code:
            return False
        d = _upsert(Department, "code", code, st)
        d.name = _s(_col(row, "department name")) or code
        d.active = True

    def bed(row, st):
        no = _s(_col(row, "bed no"))
        if not no:
            return False
        b = _upsert(Bed, "bed_no", no, st)
        b.ward = _s(_col(row, "ward name")) or _s(_col(row, "ward code")) or "Ward"
        b.bed_class = _s(_col(row, "bed class")) or "General"
        if b.status is None:
            b.status = "free"
        b.active = True

    dept_ids = lambda: {d.code: d.id for d in Department.query.all()}  # noqa: E731

    def user(row, st):
        emp = _s(_col(row, "employee id"))
        role_text = _s(_col(row, "role")).lower()
        role = ROLE_WORDS.get(role_text) or next((r for w, r in ROLE_WORDS.items() if w in role_text), None)
        if not emp:
            return False
        if role not in ROLES:
            raise ValueError(f"role '{_s(_col(row, 'role'))}' is not one of {', '.join(ROLES)}")
        username = emp.lower().replace(" ", "")
        u = User.query.filter_by(username=username).first()
        if u is None:
            temp = "Temp" + secrets.token_hex(4) + "7"
            u = User(username=username, role=role, must_change_password=True)
            u.set_password(temp)
            db.session.add(u)
            st["added"] += 1
            report["new_users"].append((username, _s(_col(row, "full name")), role, temp))
        else:
            st["updated"] += 1
            u.role = role
        u.name = _s(_col(row, "full name")) or username
        u.employee_id, u.mobile = emp, _s(_col(row, "mobile"))
        u.registration_no = _s(_col(row, "medical/nursing reg", "reg"))
        u.department_id = dept_ids().get(_s(_col(row, "department code")).upper())
        u.active = _s(_col(row, "active")).lower() not in ("n", "no")

    def fee(row, st):
        username = _s(_col(row, "employee id")).lower().replace(" ", "")
        u = User.query.filter_by(username=username).first()
        if not u:
            return False
        u.consult_fee = _num(_col(row, "consultation fee"))
        st["updated"] += 1

    def service(row, st):
        code = _s(_col(row, "service code"))
        if not code:
            return False
        s = _upsert(Service, "code", code, st)
        s.name = _s(_col(row, "service name")) or code
        s.department_id = dept_ids().get(_s(_col(row, "department code")).upper())
        s.price, s.gst_rate, s.active = _num(_col(row, "general ward price", "price")), _gst(_col(row, "gst")), True

    def lab(row, st):
        code = _s(_col(row, "test code"))
        if not code:
            return False
        t = _upsert(LabTest, "code", code, st)
        m, f, c = (_s(_col(row, "normal range - " + x)) for x in ("male", "female", "child"))
        t.name, t.category, t.sample, t.unit = _s(_col(row, "test name")) or code, "Lab", _s(_col(row, "sample")), _s(_col(row, "unit"))
        t.normal_range = m if m == f == c or not (f or c) else "; ".join(x for x in (m and f"M {m}", f and f"F {f}", c and f"Child {c}") if x)
        t.tat_hours, t.price, t.active = _int(_col(row, "turnaround") or 24), _num(_col(row, "price")), True

    def radiology(row, st):
        code = _s(_col(row, "procedure code"))
        if not code:
            return False
        t = _upsert(LabTest, "code", code, st)
        t.name, t.category = _s(_col(row, "procedure name")) or code, "Radiology"
        t.sample = _s(_col(row, "modality"))
        t.normal_range = _s(_col(row, "preparation"))
        t.tat_hours, t.price, t.active = _int(_col(row, "turnaround") or 24), _num(_col(row, "price")), True

    def item(row, st):
        code = _s(_col(row, "item code"))
        if not code:
            return False
        it = _upsert(Item, "code", code, st)
        it.generic = _s(_col(row, "generic")) or code
        it.brand, it.strength, it.form = _s(_col(row, "brand")), _s(_col(row, "strength")), _s(_col(row, "form"))
        it.hsn, it.gst_rate, it.unit = _s(_col(row, "hsn")), _gst(_col(row, "gst")), _s(_col(row, "unit"))
        sched = _s(_col(row, "schedule")).upper()
        it.schedule = sched if sched in ("H", "H1", "X") else ""
        it.reorder_level, it.active = _int(_col(row, "reorder")), True
        if it.stock is None:
            it.stock = 0
        if it.price is None:
            it.price = 0

    touched_items = set()

    def stock(row, st):
        """Opening stock, one batch per row. Re-importing sets each batch to the sheet's quantity (it does not add)."""
        from .models import ItemBatch, StockMove
        code = _s(_col(row, "item code"))
        it = Item.query.filter_by(code=code).first() if code else None
        if not it:
            raise ValueError(f"item code '{code}' is not in the pharmacy item list")
        batch_no = _s(_col(row, "batch")) or "OPENING"
        exp_text = _s(_col(row, "expiry"))
        try:
            expiry = date.fromisoformat(exp_text[:10]) if exp_text else None
        except ValueError:
            raise ValueError(f"expiry '{exp_text}' is not a date (use YYYY-MM-DD)")
        qty = _int(_col(row, "quantity"))
        if qty < 0:
            raise ValueError("quantity cannot be negative")
        mrp, cost = _num(_col(row, "mrp")), _num(_col(row, "unit cost"))
        b = ItemBatch.query.filter_by(item_id=it.id, batch_no=batch_no, expiry=expiry).first()
        if b is None:
            b = ItemBatch(item_id=it.id, batch_no=batch_no, expiry=expiry, qty=0)
            db.session.add(b)
            db.session.flush()
            st["added"] += 1
        else:
            st["updated"] += 1
        delta = qty - (b.qty or 0)
        b.qty, b.cost, b.mrp = qty, cost, mrp if mrp > 0 else (it.price or 0)
        if delta:
            db.session.add(StockMove(item_id=it.id, batch_id=b.id, qty=delta, kind="opening", reason="Opening stock (Excel import)"))
        if mrp > 0:
            it.price = mrp
        touched_items.add(it.id)

    def supplier(row, st):
        code = _s(_col(row, "supplier code"))
        if not code:
            return False
        s = _upsert(Supplier, "code", code, st)
        s.name, s.gstin, s.contact = _s(_col(row, "supplier name")) or code, _s(_col(row, "gstin")), _s(_col(row, "contact"))
        s.mobile, s.payment_terms_days, s.active = _s(_col(row, "mobile")), _int(_col(row, "payment terms") or 30), True

    def payer(row, st):
        code = _s(_col(row, "payer code"))
        if not code:
            return False
        p = _upsert(Payer, "code", code, st)
        p.name = _s(_col(row, "payer name")) or code
        t = _s(_col(row, "type"))
        p.type = t if t in ("Insurer", "TPA", "Corporate", "Govt scheme") else "Insurer"
        p.preauth_required, p.documents, p.active = _yes(_col(row, "pre-authorisation")), _s(_col(row, "documents"))[:255], True

    def doctor(row, st):
        """One row = one doctor: login account, department, fee and the public website profile."""
        name = _s(_col(row, "full name"))
        if not name:
            return False
        username = (_s(_col(row, "username", "employee id")) or "").lower().replace(" ", "")
        if not username:
            raise ValueError("username / employee ID is required")
        dept_text = _s(_col(row, "department", "specialty")).strip().lower()
        d = next((x for x in Department.query.all() if dept_text in (x.code.lower(), x.name.lower())), None) if dept_text else None
        if dept_text and d is None:
            raise ValueError(f"department '{_s(_col(row, 'department', 'specialty'))}' is not in Master data > Departments")
        u = User.query.filter_by(username=username).first()
        if u is None:
            temp = "Temp" + secrets.token_hex(4) + "7"
            u = User(username=username, role="doctor", must_change_password=True)
            u.set_password(temp)
            db.session.add(u)
            st["added"] += 1
            report["new_users"].append((username, name, "doctor", temp))
        else:
            if u.role != "doctor":
                raise ValueError(f"username '{username}' already belongs to a {u.role}, not a doctor")
            st["updated"] += 1
        u.name = name[:120]
        u.employee_id = _s(_col(row, "employee id")) or u.employee_id or username
        u.department_id = d.id if d else u.department_id
        u.consult_fee = _num(_col(row, "consultation fee"))
        u.registration_no = _s(_col(row, "registration", "reg"))[:60]
        u.mobile = _s(_col(row, "mobile"))[:20]
        u.qualifications = _s(_col(row, "qualification"))[:200]
        if _s(_col(row, "designation")):
            u.designation = _s(_col(row, "designation"))[:80]
        u.experience_years = _int(_col(row, "experience")) if _s(_col(row, "experience")) else 0
        u.languages = _s(_col(row, "languages"))[:200]
        u.opd_timings = "\n".join(x.strip() for x in _s(_col(row, "opd timing")).replace(";", "\n").splitlines() if x.strip())[:200]
        u.bio = _s(_col(row, "about"))
        u.is_head = _yes(_col(row, "head of"))
        u.show_on_website = _s(_col(row, "show on website")).lower() not in ("n", "no")
        u.lab_signatory = _yes(_col(row, "can sign lab"))
        u.active = True

    run("01", "Departments", dept)
    run("02", "Beds", bed)
    run("03", "Staff and users", user)
    run("05", "Doctor fees", fee)
    run("06", "Services", service)
    run("08", "Lab tests", lab)
    run("09", "Radiology", radiology)
    run("10", "Pharmacy items", item)
    run("11", "Opening stock", stock)
    run("12", "Suppliers", supplier)
    run("13", "Payers", payer)
    run("14", "Doctors", doctor)

    from .inventory import batch_total
    db.session.flush()
    for item_id in touched_items:  # an item's stock is always the total of its batches
        db.session.get(Item, item_id).stock = batch_total(item_id)
    no_rate = Bed.query.filter((Bed.daily_rate.is_(None)) | (Bed.daily_rate == 0)).count()
    if no_rate:
        report["errors"].append(f"{no_rate} bed(s) have no daily rate, so bed days would bill Rs 0. "
                                "Set each bed's daily rate under Master data > Beds before admitting patients.")
    if dry_run:
        db.session.rollback()
        report["new_users"] = [(u, n, r, "(created on real import)") for u, n, r, _ in report["new_users"]]
    else:
        db.session.commit()
    return report
