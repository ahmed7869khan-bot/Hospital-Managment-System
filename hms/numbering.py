"""Sequential document numbers per Indian financial year (April-March) and amounts in words."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .extensions import db
from .models import Counter


def financial_year(d=None):
    d = d or date.today()
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def next_number(prefix, d=None):
    """Return e.g. 'INV/2026-27/000001'. The counter row is updated in the current transaction,
    so a rolled-back bill does not use up a number."""
    series = f"{prefix}/{financial_year(d)}"
    counter = db.session.get(Counter, series, with_for_update=True)
    if counter is None:
        counter = Counter(name=series, value=0)
        db.session.add(counter)
    counter.value += 1
    db.session.flush()
    return f"{series}/{counter.value:06d}"


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _three(n):
    h, rest = divmod(n, 100)
    parts = []
    if h:
        parts.append(_ONES[h] + " Hundred")
    if rest:
        parts.append(_two(rest))
    return " ".join(parts)


def int_words(n):
    """Indian numbering: crore, lakh, thousand."""
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(int_words(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return " ".join(parts)


def rupees_in_words(amount):
    amt = Decimal(str(amount or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees = int(amt)
    paise = int((amt - rupees) * 100)
    words = "Rupees " + int_words(rupees)
    if paise:
        words += " and " + _two(paise) + " Paise"
    return words + " Only"
