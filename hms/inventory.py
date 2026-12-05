"""Batch-wise stock: receive, dispense (earliest expiry first, never expired), adjust. Every change writes a StockMove.
Item.stock always equals the total of the item's batches (expired ones included until written off)."""
from datetime import date, timedelta
from decimal import Decimal

from flask import g
from sqlalchemy import case, func

from .extensions import db
from .models import Item, ItemBatch, StockMove, now

EXPIRY_WARNING_DAYS = 90


class StockError(Exception):
    pass


def _user():
    return g.user.id if g.get("user") else None


def batch_total(item_id):
    return db.session.query(func.coalesce(func.sum(ItemBatch.qty), 0)).filter(ItemBatch.item_id == item_id).scalar() or 0


def ensure_opening_batch(item):
    """Stock that existed before batches (or was typed in directly) becomes an 'OPENING' batch, so totals always match."""
    gap = (item.stock or 0) - batch_total(item.id)
    if gap > 0:
        b = ItemBatch(item_id=item.id, batch_no="OPENING", expiry=None, qty=gap, cost=0, mrp=item.price or 0)
        db.session.add(b)
        db.session.flush()
        db.session.add(StockMove(item_id=item.id, batch_id=b.id, qty=gap, kind="opening", reason="Stock before batch tracking", by=_user()))
        db.session.flush()


def usable_batches(item_id, on=None):
    """Batches that can be dispensed, earliest expiry first (unknown-expiry opening stock goes first)."""
    on = on or date.today()
    return (ItemBatch.query.filter(ItemBatch.item_id == item_id, ItemBatch.qty > 0,
                                   (ItemBatch.expiry.is_(None)) | (ItemBatch.expiry >= on))
            .order_by(case((ItemBatch.expiry.is_(None), 0), else_=1), ItemBatch.expiry, ItemBatch.id).all())


def usable_qty(item_id, on=None):
    return sum(b.qty for b in usable_batches(item_id, on))


def consume(item, qty, ref_type, ref_id, reason="Dispensed"):
    """Take qty out, earliest expiry first. Returns [(batch, taken)]. Raises StockError if not enough usable stock."""
    ensure_opening_batch(item)
    if usable_qty(item.id) < qty:
        raise StockError(f"Not enough usable stock of {item.generic} ({usable_qty(item.id)} in date).")
    taken, left = [], qty
    for b in usable_batches(item.id):
        if left == 0:
            break
        n = min(b.qty, left)
        # conditional update: if another counter took this stock a moment ago, nothing changes and we fail safely
        if not ItemBatch.query.filter(ItemBatch.id == b.id, ItemBatch.qty >= n).update({ItemBatch.qty: ItemBatch.qty - n}, synchronize_session=False):
            raise StockError("Stock changed while dispensing. Please try again.")
        db.session.add(StockMove(item_id=item.id, batch_id=b.id, qty=-n, kind="dispense", reason=reason, ref_type=ref_type, ref_id=ref_id, by=_user()))
        taken.append((b, n))
        left -= n
    if not Item.query.filter(Item.id == item.id, Item.stock >= qty).update({Item.stock: Item.stock - qty}, synchronize_session=False):
        raise StockError("Stock changed while dispensing. Please try again.")
    db.session.flush()
    for b, _n in taken:
        db.session.refresh(b)
    db.session.refresh(item)
    return taken


def receive(line, grn, supplier_id):
    """Post one GRN line: a new batch (or top up the same batch number + expiry), stock up by qty + free qty."""
    total = line.qty + (line.free_qty or 0)
    b = ItemBatch.query.filter_by(item_id=line.item_id, batch_no=line.batch_no, expiry=line.expiry).first()
    if b is None:
        b = ItemBatch(item_id=line.item_id, batch_no=line.batch_no, expiry=line.expiry, qty=0, supplier_id=supplier_id, grn_line_id=line.id)
        db.session.add(b)
        db.session.flush()
    # cost per unit including free goods, so stock value is right
    b.cost = (Decimal(str(line.rate)) * line.qty / total).quantize(Decimal("0.01")) if total else 0
    b.mrp = line.mrp
    ItemBatch.query.filter_by(id=b.id).update({ItemBatch.qty: ItemBatch.qty + total}, synchronize_session=False)
    Item.query.filter_by(id=line.item_id).update({Item.stock: Item.stock + total}, synchronize_session=False)
    item = db.session.get(Item, line.item_id)
    if line.mrp and Decimal(str(line.mrp)) > 0:
        item.price = line.mrp  # newest MRP becomes the default selling price
    db.session.add(StockMove(item_id=line.item_id, batch_id=b.id, qty=total, kind="receipt", reason=f"GRN {grn.number} · invoice {grn.invoice_no}",
                             ref_type="grn", ref_id=grn.id, by=_user()))
    db.session.flush()
    return b


def adjust(item, batch, delta, reason):
    """Manual correction (damage, expiry write-off, count difference). Never takes a batch below zero."""
    if delta == 0:
        raise StockError("Enter a quantity other than zero.")
    if delta < 0 and (batch.qty + delta) < 0:
        raise StockError(f"Batch {batch.batch_no} has only {batch.qty}.")
    ItemBatch.query.filter_by(id=batch.id).update({ItemBatch.qty: ItemBatch.qty + delta}, synchronize_session=False)
    Item.query.filter_by(id=item.id).update({Item.stock: Item.stock + delta}, synchronize_session=False)
    db.session.add(StockMove(item_id=item.id, batch_id=batch.id, qty=delta, kind="adjustment", reason=reason[:255], by=_user()))
    db.session.flush()


def expiry_status(b, today=None):
    today = today or date.today()
    if b.expiry is None:
        return "unknown"
    if b.expiry < today:
        return "expired"
    if b.expiry <= today + timedelta(days=EXPIRY_WARNING_DAYS):
        return "soon"
    return "ok"
