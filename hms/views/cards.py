"""Child vaccination card (India UIP starter schedule) and antenatal (ANC) card."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..extensions import db
from ..models import AncVisit, Patient, Pregnancy, Vaccination, Vaccine
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("cards", __name__)
CLINICAL = ("doctor", "nurse")
VIEW = ("doctor", "nurse", "reception")

# India Universal Immunisation Programme - STARTER list, to be checked by the paediatrician (Master data > Vaccines).
UIP = [  # code, name, due age in days, overdue window (days), stage
    ("BCG", "BCG", 0, 365, "Birth"), ("OPV0", "OPV-0 (oral polio, zero dose)", 0, 15, "Birth"),
    ("HEPB0", "Hepatitis B birth dose", 0, 1, "Birth"),
    ("OPV1", "OPV-1", 42, 28, "6 weeks"), ("PENTA1", "Pentavalent-1", 42, 28, "6 weeks"), ("RVV1", "Rotavirus-1", 42, 28, "6 weeks"),
    ("FIPV1", "fIPV-1", 42, 28, "6 weeks"), ("PCV1", "PCV-1", 42, 28, "6 weeks"),
    ("OPV2", "OPV-2", 70, 28, "10 weeks"), ("PENTA2", "Pentavalent-2", 70, 28, "10 weeks"), ("RVV2", "Rotavirus-2", 70, 28, "10 weeks"),
    ("OPV3", "OPV-3", 98, 28, "14 weeks"), ("PENTA3", "Pentavalent-3", 98, 28, "14 weeks"), ("RVV3", "Rotavirus-3", 98, 28, "14 weeks"),
    ("FIPV2", "fIPV-2", 98, 28, "14 weeks"), ("PCV2", "PCV-2", 98, 28, "14 weeks"),
    ("MR1", "Measles-Rubella-1", 270, 90, "9 months"), ("PCVB", "PCV booster", 270, 90, "9 months"),
    ("JE1", "JE-1 (endemic districts)", 270, 90, "9 months"), ("VITA1", "Vitamin A (1st dose)", 270, 90, "9 months"),
    ("MR2", "Measles-Rubella-2", 480, 240, "16-24 months"), ("DPTB1", "DPT booster-1", 480, 240, "16-24 months"),
    ("OPVB", "OPV booster", 480, 240, "16-24 months"), ("JE2", "JE-2 (endemic districts)", 480, 240, "16-24 months"),
    ("DPTB2", "DPT booster-2", 1825, 365, "5-6 years"), ("TD10", "Td (10 years)", 3650, 365, "10 years"),
    ("TD16", "Td (16 years)", 5840, 365, "16 years"),
]


def ensure_schedule():
    if Vaccine.query.count() == 0:
        for code, name, due, window, stage in UIP:
            db.session.add(Vaccine(code=code, name=name, due_days=due, window_days=window, stage=stage, active=True))
        db.session.commit()


def schedule(p):
    """[(vaccine, given_record_or_None, due_date, state)] state: given, overdue, due, upcoming, no-dob."""
    ensure_schedule()
    given = {v.vaccine_id: v for v in Vaccination.query.filter_by(patient_id=p.id)}
    today, out = date.today(), []
    for vac in Vaccine.query.filter_by(active=True).order_by(Vaccine.due_days, Vaccine.id):
        rec = given.get(vac.id)
        due = p.dob + timedelta(days=vac.due_days) if p.dob else None
        if rec:
            state = "given"
        elif not due:
            state = "no-dob"
        elif today > due + timedelta(days=vac.window_days or 28):
            state = "overdue"
        elif today >= due:
            state = "due"
        else:
            state = "upcoming"
        out.append((vac, rec, due, state))
    return out


@bp.route("/patients/<int:pid>/vaccines", methods=["GET", "POST"])
@roles_required(*VIEW)
def vaccines(pid):
    p = get_or_404(Patient, pid)
    if request.method == "POST":
        if g.user.role not in CLINICAL and g.user.role != "admin":
            abort(403)
        f = request.form
        vac = db.session.get(Vaccine, f.get("vaccine_id", type=int) or 0)
        try:
            when = date.fromisoformat(f.get("given_on", ""))
        except ValueError:
            when = None
        if f.get("action") == "remove":
            rec = Vaccination.query.filter_by(patient_id=p.id, vaccine_id=f.get("vaccine_id", type=int)).first()
            if rec:
                audit("remove vaccination", "patient", p.id, rec.vaccine.code)
                db.session.delete(rec)
                db.session.commit()
                flash("Entry removed.", "ok")
        elif not vac or not when or when > date.today() or (p.dob and when < p.dob):
            flash("Choose the vaccine and a valid date (not in the future, not before birth).", "error")
        elif Vaccination.query.filter_by(patient_id=p.id, vaccine_id=vac.id).first():
            flash(f"{vac.name} is already recorded.", "error")
        else:
            db.session.add(Vaccination(patient_id=p.id, vaccine_id=vac.id, given_on=when, batch_no=f.get("batch_no", "")[:40],
                                       site=f.get("site", "")[:40], note=f.get("note", "")[:255], given_by=g.user.id))
            audit("vaccination", "patient", p.id, vac.code)
            db.session.commit()
            flash(f"{vac.name} recorded.", "ok")
        return redirect(url_for("cards.vaccines", pid=pid))
    return render_template("vaccines.html", p=p, rows=schedule(p), today=date.today())


@bp.route("/patients/<int:pid>/vaccines/print")
@roles_required(*VIEW)
def vaccines_print(pid):
    from .printing import render_doc
    p = get_or_404(Patient, pid)
    audit("print", "vaccination card", p.id)
    return render_doc("print/vaccine_card.html", f"Vaccination card · {p.name}", p=p, rows=schedule(p))


# --------------------------------------------------------------------------- ANC
def ga(lmp, on):
    days = (on - lmp).days
    return f"{days // 7}w {days % 7}d" if days >= 0 else "-"


def anc_flags(v):
    flags = []
    if v.bp_sys and v.bp_dia:
        if v.bp_sys >= 160 or v.bp_dia >= 110:
            flags.append("SEVERE high BP - refer / treat now")
        elif v.bp_sys >= 140 or v.bp_dia >= 90:
            flags.append("High BP")
            if (v.urine_albumin or "").strip() not in ("", "nil", "-", "neg", "negative"):
                flags.append("Pre-eclampsia risk (BP + urine albumin)")
    if v.hb is not None:
        if v.hb < 7:
            flags.append("SEVERE anaemia")
        elif v.hb < 11:
            flags.append("Anaemia")
    if (v.urine_sugar or "").strip() not in ("", "nil", "-", "neg", "negative"):
        flags.append("Urine sugar - check for gestational diabetes")
    if v.fhr and (v.fhr < 110 or v.fhr > 160):
        flags.append("Abnormal fetal heart rate")
    return flags


@bp.route("/patients/<int:pid>/anc", methods=["GET", "POST"])
@roles_required(*VIEW)
def anc(pid):
    p = get_or_404(Patient, pid)
    if request.method == "POST":
        if g.user.role not in CLINICAL and g.user.role != "admin":
            abort(403)
        f = request.form
        try:
            lmp = date.fromisoformat(f.get("lmp", ""))
        except ValueError:
            lmp = None
        if Pregnancy.query.filter_by(patient_id=p.id, status="active").first():
            flash("There is already an active pregnancy record.", "error")
        elif not lmp or lmp > date.today() or lmp < date.today() - timedelta(days=300):
            flash("Enter the first day of the last menstrual period (LMP), within the last 300 days.", "error")
        else:
            edd = lmp + timedelta(days=280)
            if f.get("edd"):
                try:
                    edd = date.fromisoformat(f["edd"])  # corrected by early ultrasound
                except ValueError:
                    pass
            pr = Pregnancy(patient_id=p.id, lmp=lmp, edd=edd, gravida=f.get("gravida", type=int) or 1, para=f.get("para", type=int) or 0,
                           living=f.get("living", type=int) or 0, abortions=f.get("abortions", type=int) or 0,
                           blood_group=f.get("blood_group", "")[:5], risk_factors=f.get("risk_factors", "")[:255], created_by=g.user.id)
            db.session.add(pr)
            audit("anc register", "patient", p.id, f"EDD {edd}")
            db.session.commit()
            flash(f"Pregnancy registered. EDD {edd:%d %b %Y}.", "ok")
        return redirect(url_for("cards.anc", pid=pid))
    preg = Pregnancy.query.filter_by(patient_id=p.id).order_by(Pregnancy.id.desc()).all()
    return render_template("anc.html", p=p, pregs=preg, ga=ga, today=date.today())


@bp.route("/anc/<int:prid>/visit", methods=["POST"])
@roles_required(*CLINICAL)
def anc_visit(prid):
    pr = get_or_404(Pregnancy, prid)
    f = request.form
    try:
        on = date.fromisoformat(f.get("visit_date", "")) if f.get("visit_date") else date.today()
        nxt = date.fromisoformat(f["next_visit"]) if f.get("next_visit") else None
    except ValueError:
        flash("Check the dates.", "error")
        return redirect(url_for("cards.anc", pid=pr.patient_id))
    if pr.status != "active":
        flash("This pregnancy is closed.", "error")
        return redirect(url_for("cards.anc", pid=pr.patient_id))

    def num(k, kind=int):
        v = (f.get(k) or "").strip()
        try:
            return kind(v) if v else None
        except ValueError:
            return None
    from decimal import Decimal
    v = AncVisit(pregnancy_id=pr.id, visit_date=on, weight=num("weight", Decimal), bp_sys=num("bp_sys"), bp_dia=num("bp_dia"),
                 hb=num("hb", Decimal), urine_albumin=f.get("urine_albumin", "")[:10], urine_sugar=f.get("urine_sugar", "")[:10],
                 fundal_height=num("fundal_height"), fhr=num("fhr"), presentation=f.get("presentation", "")[:20],
                 td_dose=f.get("td_dose", "")[:20], ifa_tablets=num("ifa_tablets"), calcium_tablets=num("calcium_tablets"),
                 notes=f.get("notes", "")[:500], next_visit=nxt, recorded_by=g.user.id)
    v.flags = "; ".join(anc_flags(v))[:255]
    db.session.add(v)
    audit("anc visit", "patient", pr.patient_id, v.flags[:100])
    db.session.commit()
    flash("ANC visit saved." + (" ALERT: " + v.flags if v.flags else ""), "error" if v.flags else "ok")
    return redirect(url_for("cards.anc", pid=pr.patient_id))


@bp.route("/anc/<int:prid>/close", methods=["POST"])
@roles_required(*CLINICAL)
def anc_close(prid):
    pr = get_or_404(Pregnancy, prid)
    status = request.form.get("status")
    if status not in ("delivered", "ended") or len(request.form.get("outcome", "").strip()) < 3:
        flash("Choose delivered / ended and write the outcome (e.g. Normal delivery, live male baby 3.1 kg).", "error")
    else:
        pr.status, pr.outcome = status, request.form["outcome"].strip()[:255]
        audit("anc close", "patient", pr.patient_id, status)
        db.session.commit()
    return redirect(url_for("cards.anc", pid=pr.patient_id))


@bp.route("/anc/<int:prid>/print")
@roles_required(*VIEW)
def anc_print(prid):
    from .printing import render_doc
    pr = get_or_404(Pregnancy, prid)
    p = db.session.get(Patient, pr.patient_id)
    audit("print", "anc card", p.id)
    return render_doc("print/anc_card.html", f"ANC card · {p.name}", p=p, pr=pr, ga=ga)
