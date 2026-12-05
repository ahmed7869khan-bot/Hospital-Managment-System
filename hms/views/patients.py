"""Patient registration, search and the patient record."""
from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import or_

from ..extensions import db
from ..models import Admission, Bill, LabOrder, Patient, Prescription, User, Visit
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("patients", __name__, url_prefix="/patients")
VIEW_ROLES = ("reception", "doctor", "nurse", "billing", "lab", "pharmacy")


def _parse_dob(s):
    try:
        d = date.fromisoformat(s) if s else None
    except ValueError:
        return None, "Date of birth is not a valid date."
    if d and d > date.today():
        return None, "Date of birth cannot be in the future."
    return d, None


@bp.route("/")
@roles_required(*VIEW_ROLES)
def index():
    q = request.args.get("q", "").strip()
    query = Patient.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Patient.name.ilike(like), Patient.uhid.ilike(like), Patient.phone.ilike(like), Patient.abha.ilike(like), Patient.abha_address.ilike(like)))
    return render_template("patients.html", patients=query.order_by(Patient.id.desc()).limit(100).all(), q=q)


def _save(p, f):
    dob, err = _parse_dob(f.get("dob", ""))
    if err:
        return err
    if not f.get("name", "").strip() or not f.get("phone", "").strip():
        return "Name and mobile number are required."
    if not f.get("consent"):
        return "Record the patient's consent to store their health data before saving."
    from .. import abdm
    ids = {}
    for field, clean, label in (("abha", abdm.clean_abha_number, "ABHA number"), ("abha_address", abdm.clean_abha_address, "ABHA address")):
        raw = f.get(field, "").strip()
        if raw == (getattr(p, field) or ""):  # unchanged (older entries are kept as they are; the ABDM page lists them)
            ids[field] = raw
            continue
        value, err = clean(raw)
        if err:
            return err
        other = abdm.duplicate(field, value, p.id)
        if other:
            return f"This {label} is already on patient {other.uhid}. An ABHA belongs to one person - check the card."
        ids[field] = value
    p.name, p.phone, p.dob = f["name"].strip(), f["phone"].strip(), dob
    for field in ("gender", "address", "allergies", "blood_group", "emergency_contact"):
        setattr(p, field, f.get(field, "").strip())
    p.abha, p.abha_address = ids["abha"], ids["abha_address"]
    p.consent_given = True
    p.messages_ok = f.get("no_messages") != "1"
    return None


@bp.route("/new", methods=["GET", "POST"])
@roles_required("reception")
def new():
    f = request.form
    if request.method == "POST":
        p = Patient()
        err = _save(p, f)
        dup = Patient.query.filter(Patient.phone == f.get("phone", "").strip(), Patient.name.ilike(f.get("name", "").strip())).first()
        if err:
            flash(err, "error")
        elif dup and not f.get("confirm_duplicate"):
            flash(f"A patient with this name and mobile already exists ({dup.uhid}). Tick 'register anyway' if this is a different person.", "error")
            return render_template("patient_form.html", f=f, p=None, dup=dup)
        else:
            from flask import g
            p.created_by = g.user.id
            db.session.add(p)
            db.session.flush()
            p.uhid = f"UH{p.id:07d}"
            audit("register", "patient", p.id)
            db.session.commit()
            flash(f"Patient registered. UHID {p.uhid}.", "ok")
            return redirect(url_for("patients.detail", pid=p.id))
    return render_template("patient_form.html", f=f, p=None, dup=None)


@bp.route("/<int:pid>/edit", methods=["GET", "POST"])
@roles_required("reception")
def edit(pid):
    p = get_or_404(Patient, pid)
    if request.method == "POST":
        err = _save(p, request.form)
        if err:
            flash(err, "error")
        else:
            audit("edit", "patient", p.id)
            db.session.commit()
            flash("Patient details updated.", "ok")
            return redirect(url_for("patients.detail", pid=p.id))
    f = {"name": p.name, "phone": p.phone, "gender": p.gender, "dob": p.dob.isoformat() if p.dob else "", "address": p.address,
         "allergies": p.allergies, "blood_group": p.blood_group, "abha": p.abha, "abha_address": p.abha_address or "", "emergency_contact": p.emergency_contact,
         "consent": "1" if p.consent_given else "", "no_messages": "" if p.messages_ok else "1"}
    return render_template("patient_form.html", f=f, p=p, dup=None)


@bp.route("/<int:pid>")
@roles_required(*VIEW_ROLES)
def detail(pid):
    p = get_or_404(Patient, pid)
    audit("view", "patient", p.id)  # who opened which record (data-protection audit)
    db.session.commit()
    return render_template(
        "patient_detail.html", p=p,
        visits=Visit.query.filter_by(patient_id=pid).order_by(Visit.id.desc()).all(),
        labs=LabOrder.query.filter_by(patient_id=pid).order_by(LabOrder.id.desc()).all(),
        rx=Prescription.query.filter_by(patient_id=pid).order_by(Prescription.id.desc()).all(),
        bills=Bill.query.filter_by(patient_id=pid).order_by(Bill.id.desc()).all(),
        adm=Admission.query.filter_by(patient_id=pid).order_by(Admission.id.desc()).all(),
        doctors=User.query.filter_by(role="doctor", active=True).order_by(User.name).all())
