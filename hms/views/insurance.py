"""Insurance / TPA desk: payer and policy on a bill, rate cards, packages, pre-authorisation, claim documents,
claim submission and settlement, and pre-checks (rules + AI) before a claim goes out."""
import json
import os
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file, url_for

from .. import ai, icd
from ..billing import charge, maybe_close, money, payer_rate
from ..extensions import db
from ..models import AIConsult, Bill, BillItem, ClaimDocument, Payer, PayerPackage, Payment, PreAuth, now
from ..numbering import next_number
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("insurance", __name__, url_prefix="/claims")
CLAIM_STATES = ("Prepared", "Submitted", "Query raised", "Approved", "Partially approved", "Rejected", "Settled")
PREAUTH_STATES = ("Draft", "Submitted", "Query raised", "Approved", "Partially approved", "Rejected")
DOC_TYPES = ("Policy / e-card", "Photo ID (Aadhaar / PAN)", "Pre-authorisation approval letter", "Doctor's admission note",
             "Discharge summary", "Final bill (itemised)", "Lab and imaging reports", "Pharmacy bills", "Operation note",
             "Claim form (signed)", "Cancelled cheque / bank details", "FIR / MLC copy (accident)", "Other")
MAX_DOC = 10 * 1024 * 1024
MAGIC = {b"%PDF": "pdf", b"\x89PNG": "png", b"\xff\xd8\xff": "jpg"}


def docs_dir(bill_id):
    path = os.path.join(current_app.config.get("CLAIM_DOCS_DIR") or os.path.join(current_app.instance_path, "claim_docs"), str(bill_id))
    os.makedirs(path, exist_ok=True)
    return path


def required_docs(payer):
    return [x.strip() for x in (payer.documents or "").replace(";", ",").split(",") if x.strip()] if payer else []


def _has_doc(docs, wanted):
    w = wanted.lower()
    keys = [k for k in ("policy", "card", "id", "pre-auth", "preauth", "admission", "discharge", "bill", "report", "pharmacy",
                        "operation", "claim form", "cheque", "fir", "mlc") if k in w]
    for d in docs:
        t = d.doc_type.lower()
        if t == w or any(k in t for k in keys):
            return True
    return False


def rule_checks(b):
    """Problems that commonly get claims queried or rejected. level: block (fix before submitting) or warn."""
    out = []
    if not b.payer:
        return [{"level": "block", "text": "No insurer / TPA set on this bill."}]
    if not b.policy_no and not b.member_id:
        out.append({"level": "block", "text": "Policy number / member ID is missing."})
    if not b.finalised_at:
        out.append({"level": "block", "text": "The bill is not finalised."})
    pas = PreAuth.query.filter_by(bill_id=b.id).all()
    approved = [p for p in pas if p.status in ("Approved", "Partially approved")]
    if b.payer.preauth_required and not approved:
        out.append({"level": "block", "text": f"{b.payer.name} needs pre-authorisation and none is approved."})
    if approved:
        limit = sum((p.approved_amount or 0 for p in approved), Decimal("0"))
        if b.total > limit:
            out.append({"level": "warn", "text": f"Bill total {b.total:,.2f} is more than the approved amount {limit:,.2f} - "
                                                 "ask for an enhancement or collect the difference from the patient."})
    docs = ClaimDocument.query.filter_by(bill_id=b.id).all()
    for want in required_docs(b.payer):
        if not _has_doc(docs, want):
            out.append({"level": "block", "text": f"Document missing: {want}"})
    coded = icd.for_admission(b.admission) if b.admission else icd.for_visit(b.visit) if b.visit else []
    if not coded:
        out.append({"level": "warn", "text": "No ICD-10 diagnosis code on the visit / discharge summary."})
    if b.admission and not (b.admission.final_diagnosis or "").strip():
        out.append({"level": "warn", "text": "The discharge summary has no final diagnosis."})
    if b.package and b.admission and b.package.los_days and b.admission.discharged_at:
        los = (b.admission.discharged_at.date() - b.admission.admitted_at.date()).days + 1
        if los > b.package.los_days:
            out.append({"level": "warn", "text": f"Stay of {los} days is longer than the package's {b.package.los_days} days - explain why."})
    return out


@bp.route("/")
@roles_required("billing", "management")
def index():
    status = request.args.get("status", "")
    q = Bill.query.filter(Bill.payer_id.isnot(None))
    if status in CLAIM_STATES:
        q = q.filter(Bill.claim_status == status)
    bills = q.order_by(Bill.id.desc()).limit(200).all()
    pending_pa = PreAuth.query.filter(PreAuth.status.in_(("Submitted", "Query raised"))).order_by(PreAuth.submitted_at).all()
    return render_template("claims.html", bills=bills, states=CLAIM_STATES, status=status, pending_pa=pending_pa, today=now())


@bp.route("/bill/<int:bid>")
@roles_required("billing", "management")
def case(bid):
    b = get_or_404(Bill, bid)
    last = AIConsult.query.filter_by(bill_id=b.id, purpose="claimcheck").order_by(AIConsult.id.desc()).first()
    ai_check = json.loads(last.output_json) if last and last.status == "ok" and last.output_json else None
    in_pkg = {i.ref_id for i in b.items if i.ref_type == "in_package"}
    adjusted = {i.ref_id for i in b.items if i.ref_type == "rate_adj"}
    rate_diffs = []
    for i in b.items:
        if i.amount > 0 and i.ref_type in ("service", "lab_order") and i.id not in adjusted and not i.reversed and b.payer_id:
            r = payer_rate(b.payer_id, i.ref_type, i.ref_id)
            if r is not None and money(r) != i.unit_price:
                rate_diffs.append((i, r))
    return render_template("claim_case.html", b=b, payers=Payer.query.filter_by(active=True).order_by(Payer.name).all(),
                           preauths=PreAuth.query.filter_by(bill_id=b.id).order_by(PreAuth.id).all(),
                           packages=PayerPackage.query.filter_by(payer_id=b.payer_id, active=True).order_by(PayerPackage.name).all() if b.payer_id else [],
                           docs=ClaimDocument.query.filter_by(bill_id=b.id).order_by(ClaimDocument.id).all(), doc_types=DOC_TYPES,
                           required=required_docs(b.payer), checks=rule_checks(b), states=CLAIM_STATES, pa_states=PREAUTH_STATES,
                           ai_check=ai_check, ai_last=last, ai_ready=ai.ready(), in_pkg=in_pkg, rate_diffs=rate_diffs,
                           coded=icd.for_admission(b.admission) if b.admission else icd.for_visit(b.visit) if b.visit else [])


def _back(b, anchor=""):
    return redirect(url_for("insurance.case", bid=b.id) + anchor)


def _amount(name):
    try:
        v = money(request.form.get(name) or "0")
    except InvalidOperation:
        v = Decimal("0")
    return v


@bp.route("/bill/<int:bid>/payer", methods=["POST"])
@roles_required("billing")
def set_payer(bid):
    b = get_or_404(Bill, bid)
    p = db.session.get(Payer, request.form.get("payer_id", type=int) or 0)
    if b.claim_status in ("Submitted", "Approved", "Partially approved", "Settled"):
        flash("The claim is already submitted; the insurer cannot be changed.", "error")
    elif request.form.get("payer_id") == "":
        b.payer_id, b.claim_status = None, ""
        audit("remove payer", "bill", b.id)
        db.session.commit()
        flash("Insurer removed; the bill is self-pay.", "ok")
    elif not p or not p.active:
        flash("Choose the insurer / TPA.", "error")
    else:
        b.payer_id = p.id
        b.policy_no, b.member_id = request.form.get("policy_no", "").strip()[:60], request.form.get("member_id", "").strip()[:60]
        b.claim_status = b.claim_status or "Prepared"
        audit("set payer", "bill", b.id, p.code)
        db.session.commit()
        flash(f"Insurer set to {p.name}.", "ok")
    return _back(b)


@bp.route("/bill/<int:bid>/rates", methods=["POST"])
@roles_required("billing")
def apply_rates(bid):
    """Re-price existing lines at the insurer's rate card (adds difference lines; the original lines stay)."""
    b = get_or_404(Bill, bid)
    adjusted = {i.ref_id for i in b.items if i.ref_type == "rate_adj"}
    n = 0
    for i in list(b.items):
        if i.amount > 0 and i.ref_type in ("service", "lab_order") and i.id not in adjusted and not i.reversed:
            r = payer_rate(b.payer_id, i.ref_type, i.ref_id)
            if r is not None and money(r) != i.unit_price:
                diff = money((money(r) - i.unit_price) * i.qty)
                db.session.add(BillItem(bill_id=b.id, source=i.source, description=f"Insurer rate for: {i.description}"[:255], qty=1,
                                        unit_price=diff, amount=diff, ref_type="rate_adj", ref_id=i.id, created_by=g.user.id))
                n += 1
    if n:
        audit("apply rate card", "bill", b.id, str(n))
        db.session.commit()
    flash(f"{n} line(s) re-priced at {b.payer.name if b.payer else 'insurer'} rates." if n else "Nothing to re-price.", "ok")
    return _back(b)


@bp.route("/bill/<int:bid>/package", methods=["POST"])
@roles_required("billing")
def apply_package(bid):
    b = get_or_404(Bill, bid)
    pk = db.session.get(PayerPackage, request.form.get("package_id", type=int) or 0)
    ids = [int(x) for x in request.form.getlist("item") if x.isdigit()]
    if b.package_id:
        flash("A package is already applied to this bill.", "error")
    elif not pk or pk.payer_id != b.payer_id or not pk.active:
        flash("Choose a package of this insurer.", "error")
    elif not ids:
        flash("Tick the charges the package covers.", "error")
    else:
        charge(b, "Package", f"Package {pk.code}: {pk.name}", 1, pk.rate, "package", pk.id)
        for i in BillItem.query.filter(BillItem.bill_id == b.id, BillItem.id.in_(ids)).all():
            if i.amount > 0 and i.ref_type not in ("package", "in_package", "rate_adj") and not i.reversed:
                adj = sum((x.amount for x in b.items if x.ref_type == "rate_adj" and x.ref_id == i.id), Decimal("0"))
                db.session.add(BillItem(bill_id=b.id, source=i.source, description=f"Included in package: {i.description}"[:255], qty=1,
                                        unit_price=-(i.amount + adj), amount=-(i.amount + adj), ref_type="in_package", ref_id=i.id,
                                        created_by=g.user.id))
        b.package_id = pk.id
        audit("apply package", "bill", b.id, f"{pk.code} {len(ids)} lines")
        db.session.commit()
        flash(f"Package {pk.code} applied. Charges outside the package stay payable.", "ok")
    return _back(b)


# --------------------------------------------------------------------------- pre-authorisation
@bp.route("/bill/<int:bid>/preauth", methods=["POST"])
@roles_required("billing")
def new_preauth(bid):
    b = get_or_404(Bill, bid)
    amt = _amount("requested_amount")
    if not b.payer:
        flash("Set the insurer first.", "error")
    elif amt <= 0:
        flash("Enter the amount to request.", "error")
    else:
        kind = request.form.get("kind") if request.form.get("kind") in ("Initial", "Enhancement", "Final") else "Initial"
        coded = icd.for_admission(b.admission) if b.admission else icd.for_visit(b.visit) if b.visit else []
        dx = request.form.get("diagnosis", "").strip() or "; ".join(f"{d.code} {d.title}" for d in coded)
        p = PreAuth(bill_id=b.id, payer_id=b.payer_id, kind=kind, requested_amount=amt, diagnosis=dx[:255],
                    procedure=request.form.get("procedure", "").strip()[:255], justification=request.form.get("justification", "").strip(),
                    created_by=g.user.id)
        db.session.add(p)
        db.session.flush()
        audit("new preauth", "bill", b.id, f"{kind} {amt}")
        db.session.commit()
        flash(f"{kind} pre-authorisation drafted. Add the medical justification, then mark it submitted.", "ok")
    return _back(b, "#preauth")


@bp.route("/preauth/<int:pid>", methods=["POST"])
@roles_required("billing")
def update_preauth(pid):
    p = get_or_404(PreAuth, pid)
    b = db.session.get(Bill, p.bill_id)
    f = request.form
    status = f.get("status", p.status)
    if status not in PREAUTH_STATES:
        abort(400)
    if p.status in ("Draft", "Query raised"):
        p.justification = f.get("justification", p.justification).strip()
        p.procedure = f.get("procedure", p.procedure).strip()[:255]
        p.diagnosis = f.get("diagnosis", p.diagnosis).strip()[:255]
    if status == "Submitted" and p.status in ("Draft", "Query raised"):
        if len((p.justification or "").strip()) < 20:
            flash("Write the medical justification before submitting.", "error")
            return _back(b, "#preauth")
        p.submitted_at = now()
    if status in ("Approved", "Partially approved"):
        amt = _amount("approved_amount")
        if amt <= 0 or amt > p.requested_amount:
            flash("Enter the approved amount (not more than requested).", "error")
            return _back(b, "#preauth")
        p.approved_amount, p.decided_at = amt, now()
        if amt < p.requested_amount and status == "Approved":
            status = "Partially approved"
    if status == "Rejected":
        p.decided_at = now()
    if status == "Query raised":
        if not f.get("query_note", "").strip():
            flash("Write the insurer's query.", "error")
            return _back(b, "#preauth")
    p.query_note = f.get("query_note", p.query_note or "").strip()[:500]
    p.ref_no = f.get("ref_no", p.ref_no or "").strip()[:60]
    p.status = status
    if status in ("Approved", "Partially approved") and p.ref_no and not b.claim_ref:
        b.claim_ref = p.ref_no
    audit(f"preauth {status.lower()}", "bill", b.id, f"{p.id} {p.approved_amount or ''}")
    db.session.commit()
    flash(f"Pre-authorisation {status.lower()}.", "ok")
    return _back(b, "#preauth")


@bp.route("/preauth/<int:pid>/ai", methods=["POST"])
@roles_required("billing", "doctor")
def preauth_ai(pid):
    from .ai import HOURLY_LIMIT
    p = get_or_404(PreAuth, pid)
    b = db.session.get(Bill, p.bill_id)
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif p.status not in ("Draft", "Query raised"):
        flash("Only a draft (or a queried) request can be redrafted.", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_preauth_case(b, p)
        status, text, request_id, error = ai.draft_preauth(case)
        db.session.add(AIConsult(patient_id=b.patient_id, bill_id=b.id, purpose=f"preauth:{p.id}", requested_by=g.user.id,
                                 model=ai.current_model(), request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False),
                                 output_json=json.dumps({"text": text}, ensure_ascii=False) if text else "", error=error[:255]))
        if text:
            p.justification, p.justification_ai = text, True
        audit("ai preauth draft", "bill", b.id, status)
        db.session.commit()
        flash(error or "Justification drafted from the medical record. A doctor must check it before you submit.", "error" if error else "ok")
    return redirect(request.referrer or url_for("insurance.case", bid=b.id))


# --------------------------------------------------------------------------- documents
@bp.route("/bill/<int:bid>/docs", methods=["POST"])
@roles_required("billing")
def upload(bid):
    b = get_or_404(Bill, bid)
    f = request.files.get("file")
    dtype = request.form.get("doc_type", "")
    if dtype not in DOC_TYPES:
        flash("Choose the document type.", "error")
        return _back(b, "#docs")
    if not f or not f.filename:
        flash("Choose a file.", "error")
        return _back(b, "#docs")
    data = f.read(MAX_DOC + 1)
    ext = next((e for m, e in MAGIC.items() if data.startswith(m)), None)
    if len(data) > MAX_DOC:
        flash("The file is larger than 10 MB. Scan at a lower resolution.", "error")
    elif not ext:
        flash("Only PDF, JPEG or PNG files.", "error")
    else:
        name = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(docs_dir(b.id), name), "wb") as fh:
            fh.write(data)
        db.session.add(ClaimDocument(bill_id=b.id, doc_type=dtype, filename=os.path.basename(f.filename)[:150], stored_name=name,
                                     size=len(data), uploaded_by=g.user.id))
        audit("upload claim doc", "bill", b.id, dtype)
        db.session.commit()
        flash(f"{dtype} uploaded.", "ok")
    return _back(b, "#docs")


@bp.route("/doc/<int:did>")
@roles_required("billing", "management")
def doc(did):
    d = get_or_404(ClaimDocument, did)
    path = os.path.join(docs_dir(d.bill_id), d.stored_name)
    if not os.path.exists(path):
        abort(404)
    audit("view claim doc", "bill", d.bill_id, d.doc_type)
    db.session.commit()
    return send_file(path, download_name=d.filename or d.stored_name, max_age=0)


@bp.route("/doc/<int:did>/delete", methods=["POST"])
@roles_required("billing")
def delete_doc(did):
    d = get_or_404(ClaimDocument, did)
    b = db.session.get(Bill, d.bill_id)
    if b.claim_status in ("Submitted", "Approved", "Partially approved", "Settled"):
        flash("The claim is submitted; documents cannot be removed.", "error")
    else:
        try:
            os.remove(os.path.join(docs_dir(d.bill_id), d.stored_name))
        except OSError:
            pass
        audit("delete claim doc", "bill", b.id, d.doc_type)
        db.session.delete(d)
        db.session.commit()
    return _back(b, "#docs")


# --------------------------------------------------------------------------- claim
@bp.route("/bill/<int:bid>/claim", methods=["POST"])
@roles_required("billing")
def claim(bid):
    b = get_or_404(Bill, bid)
    f = request.form
    action = f.get("action")
    if not b.payer:
        flash("Set the insurer first.", "error")
        return _back(b)
    if action == "submit":
        blocks = [c for c in rule_checks(b) if c["level"] == "block"]
        if blocks:
            flash("Fix these before submitting: " + "; ".join(c["text"] for c in blocks), "error")
            return _back(b, "#claim")
        amt = _amount("claim_amount") or b.total
        if amt <= 0 or amt > b.total:
            flash("The claim amount must be more than 0 and not more than the bill total.", "error")
            return _back(b, "#claim")
        b.claim_amount, b.claim_status, b.claim_submitted_at = amt, "Submitted", now()
        b.claim_ref = f.get("claim_ref", b.claim_ref or "").strip()[:60]
        audit("submit claim", "bill", b.id, f"{amt}")
    elif action == "query":
        if not f.get("note", "").strip():
            flash("Write the insurer's query.", "error")
            return _back(b, "#claim")
        b.claim_status, b.deduction_note = "Query raised", f["note"].strip()[:255]
        audit("claim query", "bill", b.id, b.deduction_note[:60])
    elif action == "decision":
        status = f.get("status")
        if status not in ("Approved", "Partially approved", "Rejected"):
            abort(400)
        amt = _amount("approved_amount") if status != "Rejected" else Decimal("0")
        if status != "Rejected" and (amt <= 0 or amt > (b.claim_amount or b.total)):
            flash("Enter the approved amount (not more than the claim).", "error")
            return _back(b, "#claim")
        if status == "Approved" and b.claim_amount and amt < b.claim_amount:
            status = "Partially approved"
        b.claim_status, b.approved_amount = status, amt
        b.deduction_note = f.get("note", "").strip()[:255]
        audit(f"claim {status.lower()}", "bill", b.id, f"{amt} {b.deduction_note[:40]}")
    elif action == "settle":
        amt = _amount("settled_amount")
        if b.claim_status not in ("Approved", "Partially approved"):
            flash("Record the insurer's decision first.", "error")
            return _back(b, "#claim")
        if amt <= 0 or amt > b.balance:
            flash(f"The settlement must be between 1 and the balance {b.balance:,.2f}.", "error")
            return _back(b, "#claim")
        db.session.add(Payment(bill_id=b.id, number=next_number("RCPT"), amount=amt, mode="Insurance",
                               reference=(f.get("utr", "").strip() or b.claim_ref or "")[:80], received_by=g.user.id))
        db.session.flush()
        maybe_close(b)  # reloads the bill, so set the claim fields after it
        b.settled_amount, b.claim_settled_at, b.claim_status = amt, now(), "Settled"
        if f.get("note"):
            b.deduction_note = f["note"].strip()[:255]
        audit("claim settled", "bill", b.id, f"{amt}")
        flash(f"Settlement of {amt:,.2f} recorded." + (f" The patient owes {b.balance:,.2f} (deductions)." if b.balance > 0 else ""), "ok")
        db.session.commit()
        return _back(b, "#claim")
    else:
        abort(400)
    db.session.commit()
    flash(f"Claim: {b.claim_status}.", "ok")
    return _back(b, "#claim")


@bp.route("/bill/<int:bid>/ai-check", methods=["POST"])
@roles_required("billing")
def ai_check(bid):
    from .ai import HOURLY_LIMIT
    b = get_or_404(Bill, bid)
    recent = AIConsult.query.filter(AIConsult.requested_by == g.user.id, AIConsult.requested_at >= now() - timedelta(hours=1)).count()
    if not ai.ready():
        flash("The AI assistant is switched off. The admin can enable it in Settings.", "error")
    elif not b.payer:
        flash("Set the insurer first.", "error")
    elif recent >= HOURLY_LIMIT:
        flash(f"Limit of {HOURLY_LIMIT} AI questions per hour reached.", "error")
    else:
        case = ai.build_claim_case(b, rule_checks(b), ClaimDocument.query.filter_by(bill_id=b.id).all(),
                                   PreAuth.query.filter_by(bill_id=b.id).all())
        status, data, request_id, error = ai.check_claim(case)
        db.session.add(AIConsult(patient_id=b.patient_id, bill_id=b.id, purpose="claimcheck", requested_by=g.user.id, model=ai.current_model(),
                                 request_id=request_id, status=status, input_json=json.dumps(case, ensure_ascii=False, default=str),
                                 output_json=json.dumps(data, ensure_ascii=False) if data else "", error=error[:255]))
        audit("ai claim check", "bill", b.id, status)
        db.session.commit()
        if error:
            flash(error, "error")
    return _back(b, "#check")
