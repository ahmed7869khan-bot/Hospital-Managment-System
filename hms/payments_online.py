"""Online payment with Razorpay Payment Links (UPI / card / net banking).

Flow: billing creates a link for the bill's balance -> the patient pays on Razorpay's page -> the hospital server ASKS
Razorpay for the link's status (GET /v1/payment_links/{id}, authenticated) and records what was paid. We never trust a
browser redirect: the authenticated server-to-server answer is the proof of payment. (The hospital server is inside the
hospital network, so Razorpay webhooks could not reach it anyway.)

Setup: RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env (Dashboard > API keys; use Test mode keys first),
then Settings > Online payment > On.
Docs: https://razorpay.com/docs/api/payments/payment-links/create-standard/ and .../fetch-id-standard
"""
import base64
import json
import os
import urllib.error
import urllib.request
from datetime import timedelta
from decimal import Decimal

from flask import current_app, g

from .extensions import db
from .models import Payment, PaymentLink, Setting, now
from .numbering import next_number

API = "https://api.razorpay.com/v1"


def keys():
    return os.environ.get("RAZORPAY_KEY_ID", ""), os.environ.get("RAZORPAY_KEY_SECRET", "")


def ready():
    if Setting.get("online_pay_enabled") != "1":
        return False
    return bool(current_app.config.get("RAZORPAY_CLIENT")) or all(keys())


def test_mode():
    return keys()[0].startswith("rzp_test_")


def _call(method, path, body=None):
    """Razorpay API call (HTTP Basic: key_id / key_secret). Tests inject RAZORPAY_CLIENT."""
    fake = current_app.config.get("RAZORPAY_CLIENT")
    if fake:
        return fake(method, path, body)
    key_id, secret = keys()
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Basic " + base64.b64encode(f"{key_id}:{secret}".encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 (fixed https API host)
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode()).get("error", {}).get("description", "")
        except Exception:
            err = ""
        raise RuntimeError(f"Razorpay error {e.code}: {err or e.reason}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Could not reach Razorpay: {e.reason}") from None


def create_link(bill, amount):
    """Create a payment link for `amount` (rupees, Decimal) on this bill. Returns the PaymentLink."""
    paise = int((Decimal(amount) * 100).to_integral_value())
    if paise < 100:
        raise ValueError("The amount must be at least Rs 1.")
    p = bill.patient
    ref = f"{bill.number or bill.id}-{now():%H%M%S}"[:40]
    body = {"amount": paise, "currency": "INR", "accept_partial": False, "reference_id": ref,
            "description": f"{Setting.get('hospital_name') or 'Hospital'} bill {bill.number or bill.id}"[:2048],
            "customer": {"name": p.name[:60], "contact": (p.phone or "")[-14:]},
            "notify": {"sms": False, "email": False}, "reminder_enable": False,
            "expire_by": int((now() + timedelta(days=7)).timestamp()),
            "notes": {"bill": str(bill.number or bill.id), "uhid": p.uhid or ""}}
    data = _call("POST", "/payment_links", body)
    link = PaymentLink(bill_id=bill.id, plink_id=data["id"], short_url=data.get("short_url", ""), amount=Decimal(paise) / 100,
                       reference_id=ref, status=data.get("status", "created"), created_by=g.user.id if g.get("user") else None)
    db.session.add(link)
    db.session.flush()
    return link


def refresh(link):
    """Ask Razorpay for the link's status and record any new payment. Returns the amount newly recorded (Decimal)."""
    from .billing import maybe_close
    if link.status in ("paid", "cancelled", "expired"):
        return Decimal("0")
    data = _call("GET", f"/payment_links/{link.plink_id}")
    if data.get("id") != link.plink_id:
        raise RuntimeError("Razorpay returned a different payment link.")
    link.status = data.get("status", link.status)
    paid_total = Decimal(int(data.get("amount_paid") or 0)) / 100
    recorded = sum((pay.amount for pay in Payment.query.filter_by(bill_id=link.bill_id, mode="Online")
                    if pay.reference and link.plink_id in pay.reference), Decimal("0"))
    new = paid_total - recorded
    if new > 0:
        pay_ids = ",".join(x.get("payment_id", "") for x in (data.get("payments") or []) if x.get("status") == "captured")
        db.session.add(Payment(bill_id=link.bill_id, number=next_number("RCPT"), amount=new, mode="Online",
                               reference=f"Razorpay {link.plink_id} {pay_ids}"[:80], received_by=link.created_by))
        db.session.flush()
        link.paid_at = now()
        maybe_close(link.bill)
    return new if new > 0 else Decimal("0")

