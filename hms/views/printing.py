"""Print-ready documents on the hospital letterhead. Print, or 'Save as PDF' from the print dialog."""
import os

from flask import Blueprint, abort, current_app, request, send_file

from ..extensions import db
from ..models import Admission, Appointment, Bill, LabOrder, Payment, Prescription, Setting, Visit
from ..numbering import rupees_in_words
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("print", __name__, url_prefix="/print")
LOGO_NAMES = ("logo.png", "logo.jpg")


def branding_dir():
    path = current_app.config.get("BRANDING_DIR") or os.path.join(current_app.instance_path, "branding")
    os.makedirs(path, exist_ok=True)
    return path


def image_path(kind):
    """kind = 'logo' or 'hero'; returns the stored PNG/JPEG path or None."""
    for ext in ("png", "jpg", "webp"):
        p = os.path.join(branding_dir(), f"{kind}.{ext}")
        if os.path.exists(p):
            return p
    return None


def logo_path():
    return image_path("logo")


def letterhead():
    keys = ("hospital_name", "hospital_address", "hospital_phone", "hospital_email", "hospital_gstin", "hospital_reg_no", "print_footer")
    h = {k: Setting.get(k) for k in keys}
    h["has_logo"] = logo_path() is not None
    return h


def render_doc(template, title, size="a4", **ctx):
    from flask import render_template
    if request.args.get("size") in ("a4", "80mm"):
        size = request.args["size"]
    db.session.commit()  # save the 'print' audit entry
    return render_template(template, title=title, size=size, h=letterhead(), auto=request.args.get("auto") == "1", **ctx)


@bp.route("/logo")
@roles_required(*("admin", "management", "reception", "doctor", "nurse", "lab", "pharmacy", "billing"))
def logo():
    p = logo_path()
    if not p:
        abort(404)
    resp = send_file(p, max_age=300)
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


@bp.route("/bill/<int:bid>")
@roles_required("billing", "reception", "management")
def bill(bid):
    b = get_or_404(Bill, bid)
    audit("print", "bill", b.id)
    groups = {}
    for i in b.items:
        groups.setdefault(i.source, []).append(i)
    final = bool(b.finalised_at)
    return render_doc("print/bill.html", f"{'Final bill' if final else 'Interim bill'} {b.number or '#' + str(b.id)}", b=b,
                      groups=groups, final=final, words=rupees_in_words(b.total))


@bp.route("/op-note/<int:sid>")
@roles_required("doctor", "nurse", "management")
def op_note(sid):
    from ..models import Surgery
    from .ot import CHECKLIST, STEPS, checklist
    s = get_or_404(Surgery, sid)
    if not s.note_at:
        abort(404)
    audit("print", "operation note", s.id)
    return render_doc("print/op_note.html", f"Operation note · {s.patient.name}", s=s, cl=checklist(s), steps=STEPS,
                      titles={k: v[0].split(" - ")[0] for k, v in CHECKLIST.items()})


@bp.route("/credit-note/<int:aid>")
@roles_required("billing", "management")
def credit_note(aid):
    from ..models import BillAdjustment, BillItem
    a = get_or_404(BillAdjustment, aid)
    if not a.credit_note_no:
        abort(404)
    lines = BillItem.query.filter_by(bill_id=a.bill_id, credit_note_no=a.credit_note_no).all()
    total = -sum((i.amount for i in lines), 0)
    audit("print", "credit note", a.id)
    return render_doc("print/credit_note.html", f"Credit note {a.credit_note_no}", a=a, b=a.bill, lines=lines, total=total,
                      words=rupees_in_words(total))


@bp.route("/receipt/<int:pid>")
@roles_required("billing", "reception", "management")
def receipt(pid):
    p = get_or_404(Payment, pid)
    audit("print", "receipt", p.id)
    return render_doc("print/receipt.html", f"{'Refund voucher' if p.amount < 0 else 'Receipt'} {p.number or '#' + str(p.id)}",
                      size="80mm", p=p, b=p.bill, words=rupees_in_words(abs(p.amount)))


@bp.route("/prescription/<int:vid>")
@roles_required("doctor", "nurse", "pharmacy", "reception")
def prescription(vid):
    v = get_or_404(Visit, vid)
    audit("print", "prescription", v.id)
    from .. import rx_lang
    lang = request.args.get("lang") if request.args.get("lang") in ("hi", "ur") else "en"
    return render_doc("print/prescription.html", f"Prescription · {v.patient.name}", v=v, p=v.patient, lang=lang,
                      L=rx_lang.labels(lang), freq_local=rx_lang.freq_local, timing=rx_lang.timing,
                      rx=Prescription.query.filter(Prescription.visit_id == v.id, Prescription.status != "cancelled").all(),
                      tests=LabOrder.query.filter_by(visit_id=v.id).all())


@bp.route("/lab/<int:vid>")
@roles_required("lab", "doctor", "nurse", "reception")
def lab_report(vid):
    v = get_or_404(Visit, vid)
    orders = LabOrder.query.filter_by(visit_id=v.id, status="reported").order_by(LabOrder.id).all()
    one = request.args.get("order", type=int)
    if one:
        orders = [o for o in orders if o.id == one]
    if not orders:
        abort(404)
    audit("print", "lab report", v.id, ",".join(str(o.id) for o in orders))
    return render_doc("print/lab_report.html", f"Lab report · {v.patient.name}", v=v, p=v.patient, orders=orders)


@bp.route("/discharge/<int:aid>")
@roles_required("doctor", "nurse", "reception", "billing")
def discharge(aid):
    a = get_or_404(Admission, aid)
    audit("print", "discharge summary", a.id)
    visits = Visit.query.filter_by(admission_id=a.id).all()
    vids = [v.id for v in visits]
    labs = LabOrder.query.filter(LabOrder.visit_id.in_(vids), LabOrder.status == "reported").all() if vids else []
    return render_doc("print/discharge.html", f"Discharge summary · {a.patient.name}", a=a, p=a.patient, labs=labs)


@bp.route("/po/<int:poid>")
@roles_required("pharmacy", "management")
def purchase_order(poid):
    from ..models import PurchaseOrder
    p = get_or_404(PurchaseOrder, poid)
    audit("print", "purchase order", p.id)
    return render_doc("print/po.html", f"Purchase order {p.number}", p=p, words=rupees_in_words(p.total))


@bp.route("/pharmacy-invoice/<int:bid>")
@roles_required("billing", "reception", "pharmacy", "management")
def pharmacy_invoice(bid):
    """GST tax invoice for the medicines on a bill. MRP includes GST, so tax is taken out of the MRP."""
    from decimal import Decimal
    from ..models import Item
    b = get_or_404(Bill, bid)
    lines, slabs = [], {}
    for i in b.items:
        if i.source != "Pharmacy" or i.ref_type != "prescription":
            continue
        rx = db.session.get(Prescription, i.ref_id)
        item = db.session.get(Item, rx.item_id) if rx else None
        rate = Decimal(str(item.gst_rate or 0)) if item else Decimal("0")
        amount = Decimal(str(i.amount))
        taxable = (amount * 100 / (100 + rate)).quantize(Decimal("0.01"))
        tax = amount - taxable
        lines.append({"line": i, "hsn": item.hsn if item else "", "rate": rate, "taxable": taxable, "tax": tax})
        s = slabs.setdefault(rate, {"taxable": Decimal("0"), "tax": Decimal("0")})
        s["taxable"] += taxable
        s["tax"] += tax
    if not lines:
        abort(404)
    for s in slabs.values():  # CGST rounded, SGST takes the remainder, so the two always add up exactly
        s["cgst"] = (s["tax"] / 2).quantize(Decimal("0.01"))
        s["sgst"] = s["tax"] - s["cgst"]
    total = sum((x["line"].amount for x in lines), Decimal("0"))
    audit("print", "pharmacy invoice", b.id)
    return render_doc("print/pharmacy_invoice.html", f"Pharmacy tax invoice {b.number}", b=b, lines=lines,
                      slabs=sorted(slabs.items()), total=total, words=rupees_in_words(total))


@bp.route("/token/<int:aid>")
@roles_required("reception")
def token(aid):
    a = get_or_404(Appointment, aid)
    if not a.token:
        abort(404)
    audit("print", "token", a.id)
    return render_doc("print/token.html", f"Token {a.token}", size="80mm", a=a)
