"""Outbox: patient messages waiting to be sent (WhatsApp one-click) and the history."""
from datetime import date, timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import messaging
from ..extensions import db
from ..models import Message, now
from ..security import audit, roles_required
from . import get_or_404

bp = Blueprint("messages", __name__, url_prefix="/messages")


@bp.route("/")
@roles_required("reception")
def outbox():
    waiting = Message.query.filter_by(status="queued").order_by(Message.id).all()
    done = Message.query.filter(Message.status != "queued").order_by(Message.id.desc()).limit(50).all()
    return render_template("outbox.html", waiting=waiting, done=done, kinds=messaging.KINDS, wa=messaging.wa_link,
                           provider=messaging.provider_ready(), tomorrow=date.today() + timedelta(days=1))


@bp.route("/<int:mid>/<action>", methods=["POST"])
@roles_required("reception")
def mark(mid, action):
    m = get_or_404(Message, mid)
    if m.status == "queued" and action in ("sent", "cancel"):
        m.status = "sent" if action == "sent" else "cancelled"
        if action == "sent":
            m.sent_at, m.sent_by, m.channel = now(), g.user.id, m.channel or "whatsapp"
        audit(f"message {m.status}", "message", m.id, m.kind)
        db.session.commit()
    return redirect(url_for("messages.outbox"))


@bp.route("/reminders", methods=["POST"])
@roles_required("reception")
def reminders():
    n = messaging.queue_reminders()
    audit("prepare reminders", "message", detail=str(n))
    db.session.commit()
    flash(f"{n} reminder(s) for tomorrow's appointments added." if n else "No new reminders (already made, or no bookings tomorrow).", "ok")
    return redirect(url_for("messages.outbox"))
