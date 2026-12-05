"""Pharmacy: dispensing (earliest expiry first), stock and batches, adjustments, purchase orders, goods receipt."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from ..billing import bill_for_visit, charge
from ..extensions import db
from ..inventory import EXPIRY_WARNING_DAYS, StockError, adjust, consume, ensure_opening_batch, expiry_status, receive, usable_qty
from ..models import (GoodsReceipt, GRNLine, Item, ItemBatch, POLine, Prescription, PurchaseOrder, StockMove, Supplier, now)
from ..numbering import next_number
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("pharmacy", __name__, url_prefix="/pharmacy")
ADJUST_REASONS = ("Damaged / broken", "Expired - written off", "Physical count lower", "Physical count higher", "Returned by patient", "Other")
GRN_ROWS = 12


# --------------------------------------------------------------------------- dispensing
@bp.route("/")
@roles_required("pharmacy")
def index():
    pending = Prescription.query.filter_by(status="pending").order_by(Prescription.id).all()
    usable = {r.item_id: usable_qty(r.item_id) for r in pending}
    return render_template("pharmacy.html", pending=pending, usable=usable)


@bp.route("/<int:rid>/dispense", methods=["POST"])
@roles_required("pharmacy")
def dispense(rid):
    r = get_or_404(Prescription, rid)
    if r.status != "pending":
        flash("Already dispensed or cancelled.", "error")
        return redirect(url_for("pharmacy.index"))
    try:
        taken = consume(r.item, r.qty, "prescription", r.id)
    except StockError as e:
        db.session.rollback()
        flash(str(e), "error")
        return redirect(url_for("pharmacy.index"))
    r.status, r.dispensed_at, r.dispensed_by = "dispensed", now(), g.user.id
    bill = bill_for_visit(r.visit)
    for b, n in taken:  # one bill line per batch, at that batch's MRP
        exp = f", exp {b.expiry:%m/%y}" if b.expiry else ""
        charge(bill, "Pharmacy", f"{r.item.label} (batch {b.batch_no}{exp})", n, b.mrp if b.mrp else r.item.price, "prescription", r.id)
    audit("dispense", "prescription", r.id, ", ".join(f"{b.batch_no} x{n}" for b, n in taken))
    db.session.commit()
    flash("Dispensed from batch " + ", ".join(f"{b.batch_no} ({n})" for b, n in taken) + ". Stock and bill updated.", "ok")
    return redirect(url_for("pharmacy.index"))


@bp.route("/<int:rid>/cancel", methods=["POST"])
@roles_required("pharmacy", "doctor")
def cancel(rid):
    r = get_or_404(Prescription, rid)
    if r.status == "pending":
        r.status = "cancelled"
        audit("cancel", "prescription", r.id)
        db.session.commit()
    return redirect(request.referrer or url_for("pharmacy.index"))


# --------------------------------------------------------------------------- stock
@bp.route("/stock")
@roles_required("pharmacy", "management")
def stock():
    view = request.args.get("view", "all")
    q = request.args.get("q", "").strip()
    today = date.today()
    soon = today + timedelta(days=EXPIRY_WARNING_DAYS)
    items = Item.query.filter_by(active=True)
    if q:
        items = items.filter(Item.generic.ilike(f"%{q}%") | Item.code.ilike(f"%{q}%") | Item.brand.ilike(f"%{q}%"))
    items = items.order_by(Item.generic).all()
    batches = {}
    for b in ItemBatch.query.filter(ItemBatch.qty > 0).all():
        batches.setdefault(b.item_id, []).append(b)
    rows, value = [], Decimal("0")
    for it in items:
        bs = batches.get(it.id, [])
        usable = sum(b.qty for b in bs if b.expiry is None or b.expiry >= today)
        expired = sum(b.qty for b in bs if b.expiry and b.expiry < today)
        expiring = sum(b.qty for b in bs if b.expiry and today <= b.expiry <= soon)
        next_exp = min((b.expiry for b in bs if b.expiry and b.expiry >= today), default=None)
        val = sum((Decimal(str(b.cost or 0)) * b.qty for b in bs), Decimal("0"))
        value += val
        row = {"item": it, "usable": usable, "expired": expired, "expiring": expiring, "next_exp": next_exp, "value": val,
               "low": usable <= (it.reorder_level or 0)}
        if view == "low" and not row["low"]:
            continue
        if view == "expiring" and not expiring:
            continue
        if view == "expired" and not expired:
            continue
        rows.append(row)
    return render_template("stock.html", rows=rows, view=view, q=q, value=value, soon_days=EXPIRY_WARNING_DAYS,
                           suppliers=Supplier.query.filter_by(active=True).order_by(Supplier.name).all())


@bp.route("/items/<int:iid>")
@roles_required("pharmacy", "management")
def item(iid):
    it = get_or_404(Item, iid)
    ensure_opening_batch(it)
    db.session.commit()
    batches = ItemBatch.query.filter_by(item_id=it.id).order_by(ItemBatch.expiry.is_(None).desc(), ItemBatch.expiry).all()
    moves = StockMove.query.filter_by(item_id=it.id).order_by(StockMove.id.desc()).limit(150).all()
    return render_template("stock_item.html", it=it, batches=batches, moves=moves, status=expiry_status, reasons=ADJUST_REASONS)


@bp.route("/items/<int:iid>/adjust", methods=["POST"])
@roles_required("pharmacy")
def adjust_stock(iid):
    it = get_or_404(Item, iid)
    f = request.form
    b = db.session.get(ItemBatch, f.get("batch_id", type=int) or 0)
    reason = f.get("reason", "")
    delta = f.get("qty", type=int) or 0
    if not b or b.item_id != it.id or reason not in ADJUST_REASONS:
        flash("Choose the batch and a reason.", "error")
        return redirect(url_for("pharmacy.item", iid=iid))
    if reason == "Other" and not f.get("note", "").strip():
        flash("Write what happened when the reason is 'Other'.", "error")
        return redirect(url_for("pharmacy.item", iid=iid))
    if f.get("direction") == "out":
        delta = -abs(delta)
    else:
        delta = abs(delta)
    try:
        adjust(it, b, delta, f"{reason}. {f.get('note', '').strip()}".strip())
    except StockError as e:
        db.session.rollback()
        flash(str(e), "error")
        return redirect(url_for("pharmacy.item", iid=iid))
    audit("stock adjustment", "item", it.id, f"{b.batch_no} {delta:+d} {reason}")
    db.session.commit()
    flash(f"Stock adjusted: batch {b.batch_no} {delta:+d}.", "ok")
    return redirect(url_for("pharmacy.item", iid=iid))


# --------------------------------------------------------------------------- purchase orders
@bp.route("/po")
@roles_required("pharmacy", "management")
def po_list():
    return render_template("po_list.html", pos=PurchaseOrder.query.order_by(PurchaseOrder.id.desc()).limit(200).all(),
                           suppliers=Supplier.query.filter_by(active=True).order_by(Supplier.name).all())


@bp.route("/po/new", methods=["POST"])
@roles_required("pharmacy")
def po_new():
    s = db.session.get(Supplier, request.form.get("supplier_id", type=int) or 0)
    if not s or not s.active:
        flash("Choose a supplier. Add suppliers under Master data first.", "error")
        return redirect(url_for("pharmacy.po_list"))
    po = PurchaseOrder(number=next_number("PO"), supplier_id=s.id, created_by=g.user.id)
    db.session.add(po)
    db.session.flush()
    added = 0
    if request.form.get("fill") == "low":  # start from everything at or below its reorder level
        for it in Item.query.filter_by(active=True).all():
            usable = usable_qty(it.id)
            if it.reorder_level and usable <= it.reorder_level:
                db.session.add(POLine(po_id=po.id, item_id=it.id, qty=max(it.reorder_level * 2 - usable, 1), rate=_last_rate(it.id)))
                added += 1
    audit("create", "purchase order", po.id, f"{s.code}, {added} lines from low stock")
    db.session.commit()
    flash(f"Purchase order {po.number} created" + (f" with {added} low-stock item(s). Check the quantities." if added else "."), "ok")
    return redirect(url_for("pharmacy.po", poid=po.id))


def _last_rate(item_id):
    b = ItemBatch.query.filter(ItemBatch.item_id == item_id, ItemBatch.grn_line_id.isnot(None)).order_by(ItemBatch.id.desc()).first()
    if b:
        line = db.session.get(GRNLine, b.grn_line_id)
        return line.rate if line else 0
    return 0


@bp.route("/po/<int:poid>", methods=["GET", "POST"])
@roles_required("pharmacy", "management")
def po(poid):
    p = get_or_404(PurchaseOrder, poid)
    if request.method == "POST":
        if g.user.role not in ("pharmacy", "admin"):
            abort(403)
        action = request.form.get("action")
        if p.status != "draft" and action in ("add", "remove", "send"):
            flash("Only a draft order can be changed.", "error")
        elif action == "add":
            it = db.session.get(Item, request.form.get("item_id", type=int) or 0)
            qty = request.form.get("qty", type=int) or 0
            try:
                rate = Decimal(request.form.get("rate") or "0")
            except InvalidOperation:
                rate = Decimal("-1")
            if not it or qty <= 0 or rate < 0:
                flash("Choose an item, a quantity and a rate.", "error")
            else:
                db.session.add(POLine(po_id=p.id, item_id=it.id, qty=qty, rate=rate))
        elif action == "remove":
            line = db.session.get(POLine, request.form.get("line_id", type=int) or 0)
            if line and line.po_id == p.id:
                db.session.delete(line)
        elif action == "send":
            if not p.lines:
                flash("Add at least one item before sending.", "error")
            else:
                p.status, p.sent_at = "sent", now()
                try:
                    p.expected_date = date.fromisoformat(request.form.get("expected_date", ""))
                except ValueError:
                    p.expected_date = None
                audit("send", "purchase order", p.id)
                flash(f"{p.number} marked as sent. Print it and send it to {p.supplier.name}.", "ok")
        elif action == "cancel":
            if p.status in ("draft", "sent"):
                p.status = "cancelled"
                audit("cancel", "purchase order", p.id)
                flash("Order cancelled.", "ok")
        db.session.commit()
        return redirect(url_for("pharmacy.po", poid=p.id))
    return render_template("po.html", p=p, items=Item.query.filter_by(active=True).order_by(Item.generic).all())


# --------------------------------------------------------------------------- goods receipt
@bp.route("/grn")
@roles_required("pharmacy", "management")
def grn_list():
    return render_template("grn_list.html", grns=GoodsReceipt.query.order_by(GoodsReceipt.id.desc()).limit(200).all(),
                           open_pos=PurchaseOrder.query.filter(PurchaseOrder.status.in_(["sent", "partly received"])).order_by(PurchaseOrder.id).all(),
                           suppliers=Supplier.query.filter_by(active=True).order_by(Supplier.name).all())


def _parse_rows(form):
    rows, errors = [], []
    today = date.today()
    for i in range(GRN_ROWS):
        item_id = form.get(f"item_{i}", type=int)
        if not item_id:
            continue
        it = db.session.get(Item, item_id)
        batch = form.get(f"batch_{i}", "").strip()
        try:
            expiry = date.fromisoformat(form.get(f"expiry_{i}", ""))
            qty, free = int(form.get(f"qty_{i}") or 0), int(form.get(f"free_{i}") or 0)
            rate, mrp = Decimal(form.get(f"rate_{i}") or "0"), Decimal(form.get(f"mrp_{i}") or "0")
            gst = Decimal(form.get(f"gst_{i}") or str(it.gst_rate or 0))
        except (ValueError, InvalidOperation):
            errors.append(f"Row {i + 1}: check the expiry date and numbers.")
            continue
        if not it or not batch:
            errors.append(f"Row {i + 1}: item and batch number are required.")
        elif expiry <= today:
            errors.append(f"Row {i + 1}: {it.generic} batch {batch} is already expired - do not accept it.")
        elif qty <= 0 or free < 0 or rate < 0 or mrp <= 0 or not 0 <= gst <= 28:
            errors.append(f"Row {i + 1}: quantity and MRP must be above zero; GST between 0 and 28%.")
        else:
            rows.append({"item": it, "batch": batch[:40], "expiry": expiry, "qty": qty, "free": free, "rate": rate, "mrp": mrp, "gst": gst,
                         "po_line_id": form.get(f"poline_{i}", type=int)})
    return rows, errors


@bp.route("/grn/new", methods=["GET", "POST"])
@roles_required("pharmacy")
def grn_new():
    po = db.session.get(PurchaseOrder, request.values.get("po_id", type=int) or 0)
    supplier = po.supplier if po else db.session.get(Supplier, request.values.get("supplier_id", type=int) or 0)
    if request.method == "POST":
        f = request.form
        invoice = f.get("invoice_no", "").strip()
        rows, errors = _parse_rows(f)
        if not supplier:
            errors.insert(0, "Choose the supplier.")
        if not invoice:
            errors.insert(0, "Enter the supplier's invoice number.")
        if not rows and not errors:
            errors.append("Enter at least one line.")
        if supplier and invoice and GoodsReceipt.query.filter_by(supplier_id=supplier.id, invoice_no=invoice).first():
            errors.insert(0, f"Invoice {invoice} from {supplier.name} has already been received.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("grn_new.html", po=po, supplier=supplier, form=f, rows_n=GRN_ROWS,
                                   items=Item.query.filter_by(active=True).order_by(Item.generic).all(), prefill=[])
        try:
            inv_date = date.fromisoformat(f.get("invoice_date", ""))
        except ValueError:
            inv_date = None
        grn = GoodsReceipt(number=next_number("GRN"), supplier_id=supplier.id, po_id=po.id if po else None, invoice_no=invoice[:60],
                           invoice_date=inv_date, received_by=g.user.id, notes=f.get("notes", "")[:255])
        db.session.add(grn)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            flash("This invoice was just entered by someone else.", "error")
            return redirect(url_for("pharmacy.grn_list"))
        warnings = []
        for r in rows:
            line = GRNLine(grn_id=grn.id, item_id=r["item"].id, batch_no=r["batch"], expiry=r["expiry"], qty=r["qty"], free_qty=r["free"],
                           rate=r["rate"], mrp=r["mrp"], gst_rate=r["gst"])
            if po and r["po_line_id"]:
                pl = db.session.get(POLine, r["po_line_id"])
                if pl and pl.po_id == po.id and pl.item_id == r["item"].id:
                    line.po_line_id = pl.id
                    pl.received_qty = (pl.received_qty or 0) + r["qty"] + r["free"]
            db.session.add(line)
            db.session.flush()
            receive(line, grn, supplier.id)
            if r["expiry"] <= date.today() + timedelta(days=EXPIRY_WARNING_DAYS):
                warnings.append(f"{r['item'].generic} batch {r['batch']} expires within {EXPIRY_WARNING_DAYS} days")
            if r["mrp"] < r["rate"]:
                warnings.append(f"{r['item'].generic}: MRP is below the purchase rate")
        if po:
            db.session.flush()
            po.status = "received" if all(pl.pending == 0 for pl in po.lines) else "partly received"
        audit("goods received", "grn", grn.id, f"{supplier.code} inv {invoice}, {len(rows)} lines")
        db.session.commit()
        flash(f"{grn.number} posted: {len(rows)} line(s) added to stock." + (" CHECK: " + "; ".join(warnings) + "." if warnings else ""),
              "error" if warnings else "ok")
        return redirect(url_for("pharmacy.grn", gid=grn.id))
    prefill = [pl for pl in po.lines if pl.pending > 0] if po else []
    return render_template("grn_new.html", po=po, supplier=supplier, form={}, rows_n=GRN_ROWS, prefill=prefill,
                           suppliers=Supplier.query.filter_by(active=True).order_by(Supplier.name).all(),
                           items=Item.query.filter_by(active=True).order_by(Item.generic).all())


@bp.route("/grn/<int:gid>")
@roles_required("pharmacy", "management")
def grn(gid):
    return render_template("grn.html", grn=get_or_404(GoodsReceipt, gid))


# --------------------------------------------------------------------------- stock forecast (calculation, not AI)
@bp.route("/forecast")
@roles_required("pharmacy", "management")
def forecast():
    """Days of stock left from the average use over the last N days, a suggested order to cover lead time + cover days,
    and batches that will expire before they are likely to be used up."""
    days = request.args.get("days", type=int) or 90
    days = max(14, min(days, 365))
    lead = max(1, min(request.args.get("lead", type=int) or 7, 60))
    cover = max(7, min(request.args.get("cover", type=int) or 30, 180))
    since = now() - timedelta(days=days)
    used = dict(db.session.query(StockMove.item_id, db.func.sum(-StockMove.qty))
                .filter(StockMove.kind == "dispense", StockMove.at >= since).group_by(StockMove.item_id).all())
    today = date.today()
    batches = {}
    for b in ItemBatch.query.filter(ItemBatch.qty > 0).all():
        batches.setdefault(b.item_id, []).append(b)
    rows, waste = [], []
    for it in Item.query.filter_by(active=True).order_by(Item.generic).all():
        bs = sorted(batches.get(it.id, []), key=lambda b: (b.expiry is None, b.expiry or today))
        usable = sum(b.qty for b in bs if b.expiry is None or b.expiry >= today)
        per_day = (used.get(it.id) or 0) / days
        left = usable / per_day if per_day else None
        need = max(0, round(per_day * (lead + cover) - usable)) if per_day else 0
        if per_day or usable <= (it.reorder_level or 0):
            rows.append({"item": it, "usable": usable, "per_day": per_day, "left": left, "need": need,
                         "urgent": left is not None and left <= lead, "soon": left is not None and lead < left <= lead + 14})
        # earliest-expiry-first use: how much of each batch will still be there on its expiry date?
        ahead = 0
        for b in bs:
            if b.expiry is None or b.expiry < today:
                continue
            can_use = per_day * (b.expiry - today).days - ahead
            left_over = b.qty - max(0, int(can_use))
            if left_over > 0:
                waste.append({"item": it, "batch": b, "left_over": min(b.qty, left_over),
                              "value": Decimal(str(b.cost or 0)) * min(b.qty, left_over)})
            ahead += b.qty
    rows.sort(key=lambda r: (r["left"] is None, r["left"] if r["left"] is not None else 0))
    waste.sort(key=lambda w: w["batch"].expiry)
    return render_template("forecast.html", rows=rows, waste=waste[:100], days=days, lead=lead, cover=cover,
                           waste_value=sum((w["value"] for w in waste), Decimal("0")))
