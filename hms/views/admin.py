"""Admin: users, master data, Excel import, hospital settings, audit log, backup."""
import re
import os
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from ..extensions import db
from ..models import ROLES, Vaccine, IcdCode, PayerPackage, PayerRate, Theatre, Article, AuditLog, Bed, Centre, Department, Promotion, DrugInteraction, HealthPackage, Item, JobOpening, Testimonial, LabTest, Payer, Service, Setting, Supplier, User
from ..security import audit, password_problem, roles_required
from . import get_or_404

bp = Blueprint("admin", __name__, url_prefix="/admin")

PHOTOS = ("", "CARDIO", "NEURO", "EYE", "NEPHRO", "URO", "ORTHO", "OBGYN", "PAED", "GASTRO", "PULMO", "ENT", "DERMA", "PSYCH",
          "ENDO", "DENTAL", "PHYSIO", "EMERG", "ICU", "RADIO", "LAB", "GENMED", "GENSURG", "checkup", "corridor")
PACKAGE_CATEGORIES = ("General", "Heart", "Diabetes", "Women", "Men", "Senior citizens", "Children", "Pre-employment", "Lifestyle")
# master key -> (model, title, [(field, label, kind, options)])  kinds: text, money, num, int, bool, select, dept, long
MASTERS = {
    "departments": (Department, "Departments / specialties", [("code", "Code", "text"), ("name", "Name", "text"), ("active", "Active", "bool"),
                                                             ("show_on_website", "Show on website", "bool"), ("name_ur", "Name in Urdu", "text"),
                                                             ("description", "Website description", "long"),
                                                             ("description_ur", "Website description in Urdu", "long"),
                                                             ("centre_id", "Website: centre of excellence", "centre"),
                                                             ("opd_hours", "Website: OPD timings - one per line as  Mon - Fri | 9am - 5pm", "long"),
                                                             ("services", "Website: treatments and services (one per line)", "long"),
                                                             ("services_ur", "Website: treatments in Urdu (one per line)", "long"),
                                                             ("faq", "Website: FAQ - one per line as  Question? | Answer", "long"),
                                                             ("faq_ur", "Website: FAQ in Urdu (Question | Answer)", "long")]),
    "services": (Service, "Services and tariff", [("code", "Code", "text"), ("name", "Name", "text"), ("department_id", "Department", "dept"),
                                                   ("price", "Price (INR)", "money"), ("gst_rate", "GST %", "num"), ("active", "Active", "bool")]),
    "lab_tests": (LabTest, "Lab tests and radiology", [("code", "Code", "text"), ("name", "Name", "text"),
                                                        ("category", "Category", "select", ("Lab", "Radiology")), ("sample", "Sample", "text"),
                                                        ("unit", "Unit", "text"), ("normal_range", "Normal range", "text"),
                                                        ("tat_hours", "Turnaround (hours)", "int"), ("price", "Price (INR)", "money"), ("active", "Active", "bool")]),
    "items": (Item, "Pharmacy items", [("code", "Code", "text"), ("generic", "Generic name", "text"), ("brand", "Brand", "text"),
                                       ("strength", "Strength", "text"), ("form", "Form", "text"), ("hsn", "HSN", "text"),
                                       ("gst_rate", "GST %", "num"), ("schedule", "Schedule", "select", ("", "H", "H1", "X")),
                                       ("unit", "Unit", "text"), ("price", "Selling price (INR)", "money"),
                                       ("reorder_level", "Reorder level", "int"), ("active", "Active", "bool")]),
    "beds": (Bed, "Beds", [("ward", "Ward", "text"), ("bed_no", "Bed no.", "text"), ("bed_class", "Bed class", "select",
                                                                                     ("General", "Semi-private", "Private", "ICU", "HDU", "NICU")),
                           ("daily_rate", "Daily rate (INR)", "money"), ("active", "Active", "bool")]),
    "payers": (Payer, "Insurers, TPAs, corporates", [("code", "Code", "text"), ("name", "Name", "text"),
                                                      ("type", "Type", "select", ("Insurer", "TPA", "Corporate", "Govt scheme")),
                                                      ("preauth_required", "Pre-authorisation needed", "bool"), ("documents", "Documents needed", "text"),
                                                      ("active", "Active", "bool"), ("show_on_website", "Show on website", "bool")]),
    "packages": (HealthPackage, "Health packages (website)", [("code", "Code", "text"), ("name", "Name", "text"), ("price", "Price (INR)", "money"),
                                                              ("category", "Category", "select", PACKAGE_CATEGORIES),
                                                              ("for_whom", "Suitable for", "text"), ("active", "Active", "bool"),
                                                              ("name_ur", "Name in Urdu", "text"), ("includes", "Includes (one per line)", "long"),
                                                              ("includes_ur", "Includes in Urdu (one per line)", "long"),
                                                              ("description", "Description", "long"), ("description_ur", "Description in Urdu", "long")]),
    "testimonials": (Testimonial, "Patient testimonials (website - only with written permission)", [
        ("name", "Name as the patient agreed (e.g. R. Sharma)", "text"), ("rating", "Stars (1-5)", "int"),
        ("consent", "Patient gave written permission", "bool"), ("active", "Show", "bool"),
        ("text", "What they said", "long"), ("text_ur", "In Urdu", "long")]),
    "articles": (Article, "Health tips / news (website)", [
        ("title", "Title", "text"), ("category", "Category", "select", ("Health tips", "News", "Events", "Camps")),
        ("published", "Published", "bool"), ("title_ur", "Title in Urdu", "text"), ("summary", "Short summary", "text"),
        ("body", "Article (blank line between paragraphs)", "long"), ("body_ur", "Article in Urdu", "long")]),
    "payer_rates": (PayerRate, "Insurer rate cards (price per service / test for one insurer)", [
        ("payer_id", "Insurer / TPA", "payer"), ("service_id", "Service", "service"), ("lab_test_id", "or Lab test", "labtest"),
        ("rate", "Agreed rate (INR)", "money"), ("active", "Active", "bool")]),
    "payer_packages": (PayerPackage, "Insurer packages (fixed price, e.g. PM-JAY)", [
        ("payer_id", "Insurer / scheme", "payer"), ("code", "Package code", "text"), ("name", "Name", "text"),
        ("rate", "Package rate (INR)", "money"), ("los_days", "Expected stay (days)", "int"), ("active", "Active", "bool"),
        ("includes", "What it includes", "long")]),
    "vaccines": (Vaccine, "Vaccination schedule (due age in days from birth)", [
        ("code", "Code", "text"), ("name", "Name", "text"), ("stage", "Age label", "text"), ("due_days", "Due at age (days)", "int"),
        ("window_days", "Overdue after (days late)", "int"), ("active", "Active", "bool")]),
    "theatres": (Theatre, "Operation theatres", [("code", "Code", "text"), ("name", "Name", "text"), ("active", "Active", "bool")]),
    "icd": (IcdCode, "ICD-10 diagnosis codes (import the full list: Master data > ICD-10 > Import)", [
        ("code", "Code", "text"), ("title", "Title", "text"), ("chapter", "Chapter", "text"), ("active", "Active", "bool")]),
    "centres": (Centre, "Centres of excellence (website)", [
        ("code", "Code", "text"), ("name", "Name", "text"), ("photo", "Photo", "select", PHOTOS), ("active", "Active", "bool"),
        ("name_ur", "Name in Urdu", "text"), ("description", "Description", "long"), ("description_ur", "Description in Urdu", "long")]),
    "promotions": (Promotion, "Banner slides and offers (website)", [
        ("title", "Title", "text"), ("placement", "Show as", "select", ("Both", "Slider", "Offer")), ("photo", "Photo", "select", PHOTOS),
        ("starts_on", "From (blank = now)", "date"), ("ends_on", "Until (blank = no end)", "date"), ("sort", "Order", "int"),
        ("active", "Active", "bool"), ("button", "Button text", "text"), ("link", "Button link (/packages, /book or https://...)", "text"),
        ("title_ur", "Title in Urdu", "text"), ("text", "Short text", "text"), ("text_ur", "Short text in Urdu", "text")]),
    "jobs": (JobOpening, "Job openings (website careers page)", [
        ("title", "Job title", "text"), ("department_id", "Department", "dept"), ("location", "Location / shift", "text"),
        ("active", "Open", "bool"), ("description", "Description and requirements", "long")]),
    "interactions": (DrugInteraction, "Drug interactions (checked at every prescription)", [
        ("generic_a", "Generic name A", "text"), ("generic_b", "Generic name B", "text"),
        ("severity", "Severity", "select", ("Moderate", "Major", "Contraindicated")), ("note", "What to do", "text"), ("active", "Active", "bool")]),
    "suppliers": (Supplier, "Suppliers", [("code", "Code", "text"), ("name", "Name", "text"), ("gstin", "GSTIN", "text"),
                                          ("contact", "Contact person", "text"), ("mobile", "Mobile", "text"),
                                          ("payment_terms_days", "Payment terms (days)", "int"), ("active", "Active", "bool")]),
}
UNIQUE = {"vaccines": "code", "payer_rates": None, "payer_packages": None, "theatres": "code", "icd": "code", "centres": "code", "promotions": None, "testimonials": None, "articles": None, "jobs": None, "packages": "code", "departments": "code", "services": "code", "lab_tests": "code", "items": "code", "beds": "bed_no", "payers": "code", "suppliers": "code",
          "interactions": None}


def fk_options():
    from ..models import LabTest, Payer, Service
    return {"payer": [(p.id, p.name) for p in Payer.query.order_by(Payer.name)],
            "service": [(x.id, x.name) for x in Service.query.filter_by(active=True).order_by(Service.name)],
            "labtest": [(x.id, x.name) for x in LabTest.query.filter_by(active=True).order_by(LabTest.name)]}


def _fields(key):
    return [(f + (None,))[:4] if len(f) == 3 else f for f in MASTERS[key][2]]


def _apply(obj, key, form):
    """Copy form values onto obj; return an error message or None."""
    for field, label, kind, *_ in _fields(key):
        raw = form.get(field, "").strip()
        if kind == "bool":
            setattr(obj, field, form.get(field) == "1")
            continue
        if kind in ("text", "select") and field in ("code", "name", "generic", "bed_no", "ward", "generic_a", "generic_b", "title") and not raw:
            return f"{label} is required."
        try:
            if kind == "money" or kind == "num":
                val = Decimal(raw or "0")
                if val < 0:
                    return f"{label} cannot be negative."
            elif kind == "int":
                val = int(raw or 0)
                if val < 0:
                    return f"{label} cannot be negative."
            elif kind in ("dept", "centre", "payer", "service", "labtest"):
                val = int(raw) if raw else None
            elif kind == "date":
                from datetime import date as _date
                val = _date.fromisoformat(raw) if raw else None
            else:
                val = raw
        except (InvalidOperation, ValueError):
            return f"{label} must be a number."
        setattr(obj, field, val)
    if key == "payer_rates":
        if not obj.payer_id or bool(obj.service_id) == bool(obj.lab_test_id):
            return "Choose the insurer and either one service or one lab test."
        clash = PayerRate.query.filter_by(payer_id=obj.payer_id, service_id=obj.service_id, lab_test_id=obj.lab_test_id).first()
        if clash and clash.id != obj.id:
            return "This insurer already has a rate for that item. Edit it instead."
    if key == "payer_packages":
        if not obj.payer_id:
            return "Choose the insurer / scheme."
        clash = PayerPackage.query.filter_by(payer_id=obj.payer_id, code=obj.code).first()
        if clash and clash.id != obj.id:
            return "This package code already exists for that insurer."
    if key == "promotions":
        link = (obj.link or "").strip()
        if link and not ((link.startswith("/") and not link.startswith("//")) or link.startswith("https://") or link.startswith("tel:")):
            return "The button link must be a page on this site (starting with /), an https:// address or tel:"
        if obj.starts_on and obj.ends_on and obj.ends_on < obj.starts_on:
            return "'Until' must be after 'From'."
    if key == "testimonials":
        if not (obj.text or "").strip():
            return "Write what the patient said."
        obj.rating = min(5, max(1, obj.rating or 5))
    ufield = UNIQUE[key]
    model = MASTERS[key][0]
    if ufield is None:
        return None
    clash = model.query.filter(getattr(model, ufield) == getattr(obj, ufield)).first()
    if clash and clash.id != obj.id:
        return f"{ufield.replace('_', ' ').capitalize()} '{getattr(obj, ufield)}' already exists."
    return None


@bp.route("/masters")
@roles_required("admin")
def masters():
    counts = {k: m[0].query.count() for k, m in MASTERS.items()}
    return render_template("masters_index.html", masters=MASTERS, counts=counts)


@bp.route("/masters/<key>", methods=["GET", "POST"])
@roles_required("admin")
def master_list(key):
    if key not in MASTERS:
        abort(404)
    model, title, _ = MASTERS[key]
    if request.method == "POST":
        obj = model()
        err = _apply(obj, key, request.form)
        if err:
            flash(err, "error")
        else:
            db.session.add(obj)
            db.session.flush()
            audit("create", key, obj.id)
            db.session.commit()
            flash(f"Added to {title}.", "ok")
            return redirect(url_for("admin.master_list", key=key))
    q = request.args.get("q", "").strip()
    query = model.query
    if q:
        name_col = (getattr(model, "name", None) or getattr(model, "generic", None) or getattr(model, "generic_a", None)
                    or getattr(model, "title", None) or getattr(model, "bed_no"))
        if key == "icd":
            name_col = IcdCode.title
        other = getattr(model, UNIQUE[key]) if UNIQUE[key] else getattr(model, "generic_b", name_col)
        query = query.filter(name_col.ilike(f"%{q}%") | other.ilike(f"%{q}%"))
    return render_template("master_list.html", key=key, title=title, fields=_fields(key), rows=query.order_by(model.id).limit(500).all(),
                           depts={d.id: d.name for d in Department.query.all()}, q=q, total=model.query.count(),
                           depts_obj=Department.query.filter_by(active=True).order_by(Department.name).all(),
                           centres={c.id: c.name for c in Centre.query.all()}, centres_obj=Centre.query.order_by(Centre.name).all(),
                           fk=fk_options())


@bp.route("/masters/<key>/<int:oid>", methods=["GET", "POST"])
@roles_required("admin")
def master_edit(key, oid):
    if key not in MASTERS:
        abort(404)
    model, title, _ = MASTERS[key]
    obj = get_or_404(model, oid)
    if request.method == "POST":
        err = _apply(obj, key, request.form)
        if err:
            db.session.rollback()
            flash(err, "error")
        else:
            stem = os.path.join("departments", str(obj.id))
            photo = request.files.get("photo") if key == "departments" else None
            if photo and photo.filename:
                perr = _save_image(photo, "dept", stem=stem)
                if perr:
                    flash(perr, "error")
            if key == "departments" and request.form.get("remove_photo") == "1":
                _remove_image(stem)
            audit("edit", key, obj.id)
            db.session.commit()
            flash("Saved.", "ok")
            return redirect(url_for("admin.master_list", key=key))
    photo_url = None
    if key == "departments":
        from .site import dept_photo
        photo_url = dept_photo(obj)
    return render_template("master_edit.html", key=key, title=title, fields=_fields(key), obj=obj, photo_url=photo_url,
                           depts=Department.query.order_by(Department.name).all(), centres_obj=Centre.query.order_by(Centre.name).all(),
                           fk=fk_options())


# --------------------------------------------------------------------------- users
@bp.route("/users", methods=["GET", "POST"])
@roles_required("admin")
def users():
    if request.method == "POST":
        f = request.form
        username = f.get("username", "").strip().lower()
        problem = password_problem(f.get("password", ""), username)
        if f.get("role") not in ROLES or not username or not f.get("name", "").strip():
            flash("Username, name and a valid role are required.", "error")
        elif User.query.filter_by(username=username).first():
            flash("That username is taken.", "error")
        elif problem:
            flash(problem, "error")
        else:
            u = User(username=username, name=f["name"].strip(), role=f["role"], employee_id=f.get("employee_id", "").strip(),
                     mobile=f.get("mobile", "").strip(), registration_no=f.get("registration_no", "").strip(),
                     department_id=f.get("department_id", type=int), consult_fee=Decimal(f.get("consult_fee") or "0"),
                     must_change_password=True)
            u.set_password(f["password"])
            db.session.add(u)
            db.session.flush()
            audit("create", "user", u.id, u.role)
            db.session.commit()
            flash(f"User {username} created. They must change the password at first login.", "ok")
            return redirect(url_for("admin.users"))
    return render_template("users.html", us=User.query.order_by(User.role, User.name).all(), roles=ROLES, role_labels=ROLE_LABELS,
                           depts=Department.query.filter_by(active=True).order_by(Department.name).all(),
                           min_len=current_app.config["MIN_PASSWORD_LENGTH"], f=request.form if request.method == "POST" else {})


ROLE_LABELS = {"doctor": "Doctor", "nurse": "Nurse", "reception": "Reception / front desk", "lab": "Lab / radiology",
               "pharmacy": "Pharmacy", "billing": "Billing / cashier", "management": "Management", "admin": "Admin (full access)"}


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
@roles_required("admin")
def user_edit(uid):
    u = get_or_404(User, uid)
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        if action == "save":
            if f.get("role") not in ROLES:
                abort(400)
            if u.id == g.user.id and f.get("role") != "admin":
                flash("You cannot remove your own admin role.", "error")
                return redirect(url_for("admin.user_edit", uid=uid))
            u.name, u.role = f.get("name", u.name).strip(), f["role"]
            u.employee_id, u.mobile, u.registration_no = f.get("employee_id", ""), f.get("mobile", ""), f.get("registration_no", "")
            u.hpr_id = re.sub(r"\s", "", f.get("hpr_id", ""))[:30]
            u.department_id = f.get("department_id", type=int)
            u.consult_fee = Decimal(f.get("consult_fee") or "0")
            u.qualifications, u.opd_timings = f.get("qualifications", "").strip()[:200], f.get("opd_timings", "").strip()[:200]
            u.experience_years = max(0, f.get("experience_years", type=int) or 0)
            u.designation = f.get("designation", "").strip()[:80]
            u.bio, u.bio_ur = f.get("bio", "").strip(), f.get("bio_ur", "").strip()
            u.show_on_website = f.get("show_on_website") == "1"
            u.languages = f.get("languages", "").strip()[:200]
            u.opd_room = f.get("opd_room", u.opd_room or "").strip()[:20]
            u.expertise, u.education = f.get("expertise", "").strip(), f.get("education", "").strip()
            u.is_head = f.get("is_head") == "1"
            from ..models import CustomRole
            cr = db.session.get(CustomRole, f.get("custom_role_id", type=int) or 0)
            u.custom_role_id = cr.id if cr and cr.base_role == u.role else None
            if f.get("custom_role_id") and not u.custom_role_id:
                flash("That custom role is based on a different standard role.", "error")
            if u.role in ("lab", "doctor", "admin"):
                u.lab_signatory = f.get("lab_signatory") == "1"
            u.photo_consent = f.get("photo_consent") == "1"
            photo = request.files.get("photo")
            if photo and photo.filename:
                if not u.photo_consent:
                    flash("Tick 'the doctor gave written permission' before uploading a photo.", "error")
                else:
                    err = _save_image(photo, "doctor", stem=os.path.join("doctors", str(u.id)))
                    if err:
                        flash(err, "error")
            if f.get("remove_photo") == "1" or not u.photo_consent:
                _remove_image(os.path.join("doctors", str(u.id)))
            audit("edit", "user", u.id)
            flash("Saved.", "ok")
        elif action == "toggle":
            if u.id == g.user.id:
                flash("You cannot deactivate yourself.", "error")
                return redirect(url_for("admin.user_edit", uid=uid))
            u.active = not u.active
            audit("activate" if u.active else "deactivate", "user", u.id)
            flash("User " + ("activated." if u.active else "deactivated. They can no longer log in."), "ok")
        elif action == "reset":
            temp = "Temp" + secrets.token_hex(4) + "9"
            u.set_password(temp)
            u.must_change_password, u.failed_logins, u.locked_until = True, 0, None
            audit("reset password", "user", u.id)
            flash(f"Temporary password for {u.username}: {temp}  (give it to them privately; they must change it at login).", "ok")
        elif action == "unlock":
            u.failed_logins, u.locked_until = 0, None
            audit("unlock", "user", u.id)
            flash("Account unlocked.", "ok")
        elif action in ("schedule", "leave_add", "leave_del") and u.role == "doctor":
            err = _doctor_schedule_action(u, action, f)
            if err:
                flash(err, "error")
                return redirect(url_for("admin.user_edit", uid=uid) + ("#schedule" if action == "schedule" else "#leave"))
        db.session.commit()
        return redirect(url_for("admin.user_edit", uid=uid) + ("#schedule" if action == "schedule" else "#leave" if (action or "").startswith("leave") else ""))
    from .site import doctor_has_photo
    from ..models import CustomRole, DoctorLeave
    from ..slots import DAYS, SLOT_CHOICES, schedule
    sched = {}
    for s in schedule(u.id):
        sched.setdefault(s.weekday, []).append(s)
    return render_template("user_edit.html", u=u, roles=ROLES, depts=Department.query.order_by(Department.name).all(),
                           custom_roles=CustomRole.query.filter_by(active=True).order_by(CustomRole.name).all(),
                           has_photo=doctor_has_photo(u) and u.show_on_website and u.active,
                           days=DAYS, sched=sched, slot_choices=SLOT_CHOICES, today=date.today(),
                           slot_minutes=next((s.slot_minutes for v in sched.values() for s in v), 15),
                           leaves=DoctorLeave.query.filter(DoctorLeave.doctor_id == u.id, DoctorLeave.to_date >= date.today())
                           .order_by(DoctorLeave.from_date).all())


def _doctor_schedule_action(u, action, f):
    """Save a doctor's weekly OPD schedule, or add / remove leave days. Returns an error message or None."""
    from ..models import Appointment, DoctorLeave, DoctorSchedule
    from ..slots import DAYS, SLOT_CHOICES, mins, timings_text
    if action == "schedule":
        step = f.get("slot_minutes", type=int)
        if step not in SLOT_CHOICES:
            return "Choose the minutes per patient."
        rows = []
        for wd in range(7):
            day = []
            for k in (1, 2):
                a, b = f.get(f"s{wd}_{k}", "").strip(), f.get(f"e{wd}_{k}", "").strip()
                if not a and not b:
                    continue
                if mins(a) is None or mins(b) is None:
                    return f"{DAYS[wd]}: fill in both the start and the end time."
                if mins(b) - mins(a) < step:
                    return f"{DAYS[wd]}: the end time must be at least {step} minutes after the start."
                day.append((mins(a), mins(b), a, b))
            day.sort()
            if len(day) == 2 and day[1][0] < day[0][1]:
                return f"{DAYS[wd]}: the two sessions overlap."
            rows += [DoctorSchedule(doctor_id=u.id, weekday=wd, start=a, end=b, slot_minutes=step) for _x, _y, a, b in day]
        DoctorSchedule.query.filter_by(doctor_id=u.id).delete()
        db.session.add_all(rows)
        db.session.flush()
        if f.get("update_timings") == "1":
            u.opd_timings = timings_text(u.id)[:200]
        audit("opd schedule", "user", u.id, f"{len(rows)} sessions, {step} min")
        flash(f"Schedule saved: {len(rows)} session(s) a week, {step} minutes per patient." if rows
              else "Schedule cleared. Reception types the time again, and website patients get a call back.", "ok")
    elif action == "leave_add":
        try:
            a, b = date.fromisoformat(f.get("from_date", "")), date.fromisoformat(f.get("to_date", ""))
        except ValueError:
            return "Choose the from and to dates."
        if b < a:
            return "The 'to' date is before the 'from' date."
        if b < date.today():
            return "That leave is already over."
        db.session.add(DoctorLeave(doctor_id=u.id, from_date=a, to_date=b, reason=f.get("reason", "").strip()[:120], created_by=g.user.id))
        audit("doctor leave", "user", u.id, f"{a} to {b}")
        booked = Appointment.query.filter(Appointment.doctor_id == u.id, Appointment.date >= a, Appointment.date <= b,
                                          Appointment.status == "booked").order_by(Appointment.date, Appointment.time).all()
        flash(f"Leave added: {a:%d %b} to {b:%d %b}.", "ok")
        if booked:
            flash(f"{len(booked)} patient(s) are already booked on these days - call them to rebook: "
                  + "; ".join(f"{x.patient.name} {x.patient.phone} ({x.date:%d %b} {x.time})" for x in booked[:15])
                  + (" ..." if len(booked) > 15 else ""), "error")
    elif action == "leave_del":
        lv = DoctorLeave.query.filter_by(id=f.get("leave_id", type=int), doctor_id=u.id).first()
        if lv:
            audit("remove doctor leave", "user", u.id, f"{lv.from_date} to {lv.to_date}")
            db.session.delete(lv)
            flash("Leave removed.", "ok")
    return None


# --------------------------------------------------------------------------- settings, audit, import, backup
SETTING_KEYS = [("hospital_name", "Hospital name"), ("hospital_address", "Address"), ("hospital_phone", "Phone"),
                ("hospital_email", "Email"), ("hospital_gstin", "GSTIN"), ("hospital_reg_no", "Registration / licence no."),
                ("print_footer", "Footer line on printed documents")]
# Login page text (multi-line ones are shown as text boxes)
SITE_KEYS = [("login_eyebrow", "Small heading above the title", False, "Hospital Center"),
             ("login_title", "Big title", False, "Healthcare for Family’s Health"),
             ("login_lead", "Short text under the title", True, ""),
             ("hospital_open_hours", "Open hours (one line each)", True, "Mon - Sat: 8:00am to 8:00pm\nEmergency: 24 x 7"),
             ("hospital_services", "Services (one line each)", True, "OPD and inpatient care\nLab, pharmacy and emergency"),
             # public website (home page banner, WhatsApp and call buttons, map)
             ("whatsapp_number", "Website: WhatsApp number with country code (e.g. 919876543210)", False, ""),
             ("emergency_number", "Website: emergency phone number", False, ""),
             ("map_link", "Website: Google Maps link (starts with https://)", False, "https://maps.google.com/..."),
             ("site_hero_title", "Website: home page title", False, "Caring for every family, every day."),
             ("site_hero_title_ur", "Website: home page title in Urdu", False, ""),
             ("site_hero_text", "Website: home page text", True, ""),
             ("site_hero_text_ur", "Website: home page text in Urdu", True, ""),
             ("site_about", "Website: About us text", True, ""),
             ("site_about_ur", "Website: About us text in Urdu", True, ""),
             ("accreditations", "Website: accreditations you really hold, one per line (e.g. NABH)", True, ""),
             ("social_facebook", "Website: Facebook page link (https://...)", False, ""),
             ("social_instagram", "Website: Instagram link (https://...)", False, ""),
             ("social_youtube", "Website: YouTube link (https://...)", False, ""),
             ("social_linkedin", "Website: LinkedIn link (https://...)", False, ""),
             ("guide_visiting", "Patient guide: visiting hours (one line each; blank = standard text)", True, ""),
             ("guide_bring", "Patient guide: what to bring", True, ""),
             ("guide_admission", "Patient guide: admission and discharge", True, ""),
             ("guide_payment", "Patient guide: payment and insurance", True, ""),
             ("privacy_text", "Website: privacy policy (blank = standard text; have it checked by your lawyer)", True, ""),
             ("terms_text", "Website: terms of use (blank = standard text)", True, "")]
IMAGE_LIMITS = {"logo": 1, "hero": 3, "doctor": 2, "dept": 2}  # MB


def _remove_image(stem):
    from .printing import branding_dir
    for old in ("png", "jpg", "webp"):
        p = os.path.join(branding_dir(), f"{stem}.{old}")
        if os.path.exists(p):
            os.remove(p)


def _save_image(file, kind, stem=None):
    """Accept a PNG, JPEG or WebP, checked by its content (not its name), within the size limit."""
    from .printing import branding_dir
    stem = stem or kind
    limit = IMAGE_LIMITS[kind] * 1024 * 1024
    label = {"logo": "logo", "hero": "login page photo", "doctor": "doctor photo", "dept": "specialty photo"}[kind]
    data = file.read(limit + 1)
    if len(data) > limit:
        return f"The {label} must be smaller than {IMAGE_LIMITS[kind]} MB."
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = "webp"
    else:
        return f"The {label} must be a PNG, JPEG or WebP image."
    _remove_image(stem)
    os.makedirs(os.path.dirname(os.path.join(branding_dir(), stem)) or branding_dir(), exist_ok=True)
    with open(os.path.join(branding_dir(), f"{stem}.{ext}"), "wb") as fh:
        fh.write(data)
    return None


@bp.route("/settings", methods=["GET", "POST"])
@roles_required("admin")
def settings():
    import os
    from .printing import image_path
    if request.method == "POST":
        for key, _label in SETTING_KEYS:
            Setting.put(key, request.form.get(key, "").strip())
        for key, *_ in SITE_KEYS:
            Setting.put(key, request.form.get(key, "").strip().replace("\r\n", "\n"))
        from .. import THEMES
        if request.form.get("theme") in THEMES:
            Setting.put("theme", request.form["theme"])
        if request.form.get("login_picture") in ("photo_checkup", "photo_talk", "photo_corridor", "doctors", "consultation", "cross"):
            Setting.put("login_picture", request.form["login_picture"])
        if request.form.get("site_picture") in ("photos", "specialties", "doctors", "consultation", "photo"):
            Setting.put("site_picture", request.form["site_picture"])
        approved_by = request.form.get("ai_approved_by", "").strip()[:120]
        want_ai = request.form.get("ai_enabled") == "1"
        if want_ai and not approved_by:
            flash("Enter who approved sending de-identified patient data to the AI provider before switching the AI on.", "error")
            db.session.rollback()
            return redirect(url_for("admin.settings"))
        if want_ai != (Setting.get("ai_enabled") == "1"):
            audit("ai " + ("enabled" if want_ai else "disabled"), "settings", detail=approved_by)
        Setting.put("ai_enabled", "1" if want_ai else "0")
        Setting.put("ai_approved_by", approved_by)
        f = request.form
        if "sms_provider" in f:
            if f.get("sms_provider") not in ("", "http"):
                abort(400)
            url = f.get("sms_url", "").strip()
            if url and not url.startswith("https://"):
                flash("The SMS gateway address must start with https://", "error")
                db.session.rollback()
                return redirect(url_for("admin.settings") + "#messages")
            for k in ("sms_provider", "sms_url", "sms_sender", "sms_tpl_id_confirm", "sms_tpl_id_reminder", "sms_tpl_id_report",
                      "msg_tpl_confirm", "msg_tpl_reminder", "msg_tpl_report"):
                Setting.put(k, f.get(k, "").strip()[:640])
        if "online_pay_enabled" in f:
            Setting.put("online_pay_enabled", "1" if f.get("online_pay_enabled") == "1" else "0")
        if "home_form" in f:
            from .site import HOME_KINDS
            on = [k for k, _ in HOME_KINDS if k in f.getlist("home_services")]
            if ",".join(on) != (Setting.get("home_services") or ""):
                audit("website home services", "settings", detail=",".join(on) or "none")
            Setting.put("home_services", ",".join(on))
            Setting.put("home_area", f.get("home_area", "").strip()[:200])
            Setting.put("ambulance_number", re.sub(r"[^\d+ -]", "", f.get("ambulance_number", ""))[:20].strip())
        if "portal_enabled" in f:
            Setting.put("portal_enabled", "1" if f.get("portal_enabled") == "1" else "0")
        if "family_form" in f:
            from .. import family
            on = "on" if f.get("family_tracker") == "on" else "off"
            if on != (Setting.get("family_tracker") or "off"):
                audit("family updates " + on, "settings")
            Setting.put("family_tracker", on)
            texts = {"fam_visiting": f.get("fam_visiting", "").strip()[:255]}
            for key in family.DEFAULTS:
                texts[f"fam_tpl_{key}"] = f.get(f"fam_tpl_{key}", "").strip()[:640]
                texts[f"fam_tpl_{key}_ur"] = f.get(f"fam_tpl_{key}_ur", "").strip()[:640]
                for suffix in ("", "_ur"):  # DLT template IDs are digits only
                    texts[f"sms_tpl_id_fam_{key}{suffix}"] = re.sub(r"\D", "", f.get(f"sms_tpl_id_fam_{key}{suffix}", ""))[:30]
            public = f.get("fam_public_url", "").strip().rstrip("/")[:200]
            if public and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?", public):
                flash("The public web address for family links must look like https://hms.yourhospital.in (kept the old one).", "error")
            else:
                texts["fam_public_url"] = public
            changed = [k for k, v in texts.items() if v != (Setting.get(k) or "")]
            if changed:  # what every family receives: keep a trace of who changed it
                audit("family update texts changed", "settings", None, ", ".join(changed))
            for k, v in texts.items():
                Setting.put(k, v)
        vs = request.form.get("video_server", "").strip().rstrip("/")
        if vs and not vs.startswith("https://"):
            flash("The video server address must start with https://", "error")
            db.session.rollback()
            return redirect(url_for("admin.settings"))
        Setting.put("video_server", vs)
        if "abdm_hfr_id" in request.form:
            pub = request.form.get("abdm_public_url", "").strip().rstrip("/")
            if pub and not pub.startswith("https://"):
                flash("The ABDM public address must start with https://", "error")
                db.session.rollback()
                return redirect(url_for("admin.settings") + "#abdm")
            Setting.put("abdm_hfr_id", re.sub(r"\s", "", request.form.get("abdm_hfr_id", ""))[:30])
            Setting.put("abdm_public_url", pub[:200])
            privacy_by = request.form.get("abdm_privacy_by", "").strip()[:120]
            privacy_ok = request.form.get("abdm_privacy_ok") == "1" and bool(privacy_by)
            if request.form.get("abdm_privacy_ok") == "1" and not privacy_by:
                flash("Enter who confirmed the ABDM privacy notice.", "error")
            Setting.put("abdm_privacy_ok", "1" if privacy_ok else "0")
            Setting.put("abdm_privacy_by", privacy_by)
        voice_by = request.form.get("voice_approved_by", "").strip()[:120]
        want_voice = request.form.get("voice_enabled") == "1"
        if want_voice and not voice_by:
            flash("Enter who approved using the browser's online speech service before switching voice dictation on.", "error")
            db.session.rollback()
            return redirect(url_for("admin.settings"))
        if want_voice != (Setting.get("voice_enabled") == "1"):
            audit("voice dictation " + ("enabled" if want_voice else "disabled"), "settings", detail=voice_by)
        Setting.put("voice_enabled", "1" if want_voice else "0")
        Setting.put("voice_approved_by", voice_by)
        if request.form.get("voice_lang") in ("en-IN", "hi-IN", "ur-IN"):
            Setting.put("voice_lang", request.form["voice_lang"])
        from .. import ai as ai_mod
        model = request.form.get("ai_model", ai_mod.MODEL)
        if model in ai_mod.MODELS and model != ai_mod.current_model():
            audit("ai model", "settings", detail=model)
            Setting.put("ai_model", model)
        for kind in IMAGE_LIMITS:
            f = request.files.get(kind)
            if f and f.filename:
                err = _save_image(f, kind)
                if err:
                    flash(err, "error")
                    db.session.rollback()
                    return redirect(url_for("admin.settings"))
            if request.form.get(f"remove_{kind}") and image_path(kind):
                os.remove(image_path(kind))
        audit("edit", "settings")
        db.session.commit()
        flash("Settings saved.", "ok")
        return redirect(url_for("admin.settings"))
    from .opd import display_key
    return render_template("settings.html", keys=SETTING_KEYS, values={k: Setting.get(k) for k, _ in SETTING_KEYS}, display_key=display_key(),
                           site_keys=SITE_KEYS, site_values={k: Setting.get(k) for k, *_ in SITE_KEYS},
                           has_logo=image_path("logo") is not None, has_hero=image_path("hero") is not None,
                           themes=__import__("hms", fromlist=["THEMES"]).THEMES, login_picture=Setting.get("login_picture") or "photo_checkup", site_picture=Setting.get("site_picture") or "photos",
                           ai_enabled=Setting.get("ai_enabled") == "1", ai_approved_by=Setting.get("ai_approved_by"),
                           voice_enabled=Setting.get("voice_enabled") == "1", voice_approved_by=Setting.get("voice_approved_by"),
                           voice_lang=Setting.get("voice_lang") or "en-IN", video_server=Setting.get("video_server"),
                           msg=__import__("hms.messaging", fromlist=["x"]), sms_key=bool(os.environ.get("SMS_API_KEY")),
                           ai_models=__import__("hms.ai", fromlist=["MODELS"]).MODELS,
                           home_kinds=__import__("hms.views.site", fromlist=["HOME_KINDS"]).HOME_KINDS,
                           home_on=(Setting.get("home_services") or "").split(","), home_area=Setting.get("home_area"),
                           ambulance_number=Setting.get("ambulance_number"),
                           ai_model=__import__("hms.ai", fromlist=["current_model"]).current_model(),
                           ai_key=bool(os.environ.get("ANTHROPIC_API_KEY") or current_app.config.get("AI_CLIENT_FACTORY")),
                           fam_on=Setting.get("family_tracker") == "on", fam_visiting=Setting.get("fam_visiting"),
                           fam_events=__import__("hms.family", fromlist=["EVENTS"]).EVENTS,
                           fam_defaults=__import__("hms.family", fromlist=["DEFAULTS"]).DEFAULTS,
                           fam_values={k: Setting.get(f"fam_tpl_{k}") for k in __import__("hms.family", fromlist=["DEFAULTS"]).DEFAULTS},
                           fam_values_ur={k: Setting.get(f"fam_tpl_{k}_ur") for k in __import__("hms.family", fromlist=["DEFAULTS"]).DEFAULTS})


@bp.route("/audit")
@roles_required("management")
def audit_log():
    q = AuditLog.query
    if request.args.get("user"):
        q = q.join(User, User.id == AuditLog.user_id).filter(User.username == request.args["user"].strip().lower())
    if request.args.get("action"):
        q = q.filter(AuditLog.action.ilike(f"%{request.args['action'].strip()}%"))
    return render_template("audit.html", log=q.order_by(AuditLog.id.desc()).limit(300).all(), args=request.args)


@bp.route("/import", methods=["GET", "POST"])
@roles_required("admin")
def import_data():
    report = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename.lower().endswith(".xlsx"):
            flash("Choose the filled-in .xlsx template.", "error")
        else:
            from ..importer import import_workbook
            try:
                report = import_workbook(f.stream, dry_run=request.form.get("dry_run") == "1")
            except Exception as exc:  # a broken or wrong file must not crash the page
                db.session.rollback()
                flash(f"Could not read that file: {exc}", "error")
            else:
                if not report["dry_run"]:
                    audit("import", "masters", detail=", ".join(f"{k}:{v['added']}+{v['updated']}" for k, v in report["sheets"].items()))
                    db.session.commit()
    return render_template("import.html", report=report)


@bp.route("/backup", methods=["POST"])
@roles_required("admin")
def backup_now():
    from ..backup import run_backup
    try:
        path = run_backup(current_app)
    except Exception as exc:
        flash(f"Backup failed: {exc}", "error")
    else:
        audit("backup", detail=path[-120:])
        db.session.commit()
        flash(f"Backup saved: {path}", "ok")
    return redirect(url_for("admin.settings"))


# --------------------------------------------------------------------------- permission matrix and custom roles
@bp.route("/permissions", methods=["GET", "POST"])
@roles_required("admin")
def permissions():
    import re
    from ..models import CustomRole, Permission, PermissionLog
    from ..permissions import LEVELS, LOCKED, MODULES
    standard = [r for r in ROLES if r != "admin"]
    customs = CustomRole.query.order_by(CustomRole.name).all()
    if request.method == "POST":
        f = request.form
        if f.get("action") == "new_role":
            code = re.sub(r"[^a-z0-9_]", "", f.get("code", "").strip().lower())[:30]
            name, base = f.get("name", "").strip()[:80], f.get("base_role", "")
            if len(code) < 3 or not name or base not in standard:
                flash("Give the role a short code (letters, numbers, _), a name and the standard role it is based on.", "error")
            elif code in ROLES or CustomRole.query.filter_by(code=code).first():
                flash("That code is already used.", "error")
            else:
                db.session.add(CustomRole(code=code, name=name, base_role=base))
                audit("create role", "role", detail=f"{code} based on {base}")
                db.session.commit()
                flash(f"Role {name} created. Set its permissions below, then assign it to users (Users > edit).", "ok")
            return redirect(url_for("admin.permissions"))
        if f.get("action") == "toggle_role":
            r = db.session.get(CustomRole, f.get("role_id", type=int) or 0)
            if r:
                r.active = not r.active
                audit("activate role" if r.active else "deactivate role", "role", r.id, r.code)
                db.session.commit()
            return redirect(url_for("admin.permissions"))
        changed = 0
        for rk in standard + [c.code for c in customs]:
            for m in MODULES:
                if f"p:{rk}:{m}" not in f:
                    continue
                raw = f.get(f"p:{rk}:{m}", "")
                new = int(raw) if raw in ("0", "1", "2", "3") else None
                row = Permission.query.filter_by(role=rk, module=m).first()
                old = row.level if row else None
                if new == old:
                    continue
                if new is None:
                    db.session.delete(row)
                elif row:
                    row.level = new
                else:
                    db.session.add(Permission(role=rk, module=m, level=new))
                db.session.add(PermissionLog(role=rk, module=m, old_level=old, new_level=new, changed_by=g.user.id))
                changed += 1
        if changed:
            audit("change permissions", "permissions", detail=f"{changed} cells")
            db.session.commit()
        flash(f"{changed} permission(s) changed." if changed else "Nothing changed.", "ok")
        return redirect(url_for("admin.permissions"))
    cells = {(p.role, p.module): p.level for p in Permission.query.all()}
    return render_template("permissions.html", standard=standard, customs=customs, modules=MODULES, locked=LOCKED, levels=LEVELS,
                           cells=cells, role_labels=ROLE_LABELS,
                           log=PermissionLog.query.order_by(PermissionLog.id.desc()).limit(50).all())


# --------------------------------------------------------------------------- go-live readiness
@bp.route("/abdm")
@roles_required("admin")
def abdm_page():
    from .. import abdm
    rows = abdm.readiness()
    from ..models import Patient
    bad = [p for p in Patient.query.filter(Patient.abha != "").order_by(Patient.id).all() if abdm.clean_abha_number(p.abha)[1]]
    return render_template("abdm.html", rows=rows, done=sum(1 for r in rows if r[1]), bad=bad[:50])


MANUAL_GOLIVE = ("golive_training", "golive_urdu", "golive_prices", "golive_dpdp", "golive_dr")


@bp.route("/go-live", methods=["GET", "POST"])
@roles_required("admin")
def go_live():
    from .. import golive
    if request.method == "POST":
        action = request.form.get("action")
        if action == "drill":
            result = golive.restore_drill(current_app)
            golive.save_drill(result)
            audit("restore drill", detail="ok" if result["ok"] else "FAILED")
            db.session.commit()
            flash("Restore drill passed: the newest backup can be restored." if result["ok"]
                  else "Restore drill FAILED - see the steps below and fix it before go-live.", "ok" if result["ok"] else "error")
        elif action == "manual":
            for key in MANUAL_GOLIVE:
                Setting.put(key, "1" if request.form.get(key) == "1" else "")
            if request.form.get("ai_off") == "1":
                Setting.put("ai_decision", "off")
            audit("go-live checklist")
            db.session.commit()
            flash("Saved.", "ok")
        return redirect(url_for("admin.go_live"))
    items = golive.checks(current_app)
    groups = {}
    for x in items:
        groups.setdefault(x["group"], []).append(x)
    done = sum(1 for x in items if x["ok"])
    return render_template("go_live.html", groups=groups, done=done, total=len(items), drill=golive.last_drill(),
                           manual={k: Setting.get(k) == "1" for k in MANUAL_GOLIVE}, ai_off=Setting.get("ai_decision") == "off")


@bp.route("/display-link", methods=["POST"])
@roles_required("admin")
def display_link():
    """Make a new waiting-room TV link (the old one stops working)."""
    import secrets
    Setting.put("display_key", secrets.token_urlsafe(16))
    audit("new display link", "settings")
    db.session.commit()
    flash("New TV link made. Open it on the waiting-room TV; the old link no longer works.", "ok")
    return redirect(url_for("admin.settings") + "#display")
