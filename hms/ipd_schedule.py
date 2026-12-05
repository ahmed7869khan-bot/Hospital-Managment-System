"""Medication timing, due doses and vital-sign alert rules for inpatients."""
from datetime import datetime, time, timedelta
from decimal import Decimal

# code -> (label, daily times). Empty times = given when needed / once now.
FREQUENCIES = {
    "OD": ("Once a day (OD)", [time(9)]),
    "BD": ("Twice a day (BD)", [time(9), time(21)]),
    "TDS": ("Three times a day (TDS)", [time(8), time(14), time(20)]),
    "QID": ("Four times a day (QID)", [time(6), time(12), time(18), time(23, 59)]),
    "Q6H": ("Every 6 hours", [time(0), time(6), time(12), time(18)]),
    "Q8H": ("Every 8 hours", [time(6), time(14), time(22)]),
    "HS": ("At bedtime (HS)", [time(22)]),
    "STAT": ("Once, now (STAT)", []),
    "SOS": ("When needed (SOS)", []),
}
ROUTES = ["Oral", "IV", "IM", "SC", "Inhalation", "Topical", "Sublingual", "Rectal", "Nasal", "Eye/Ear drops"]
OVERDUE_AFTER = timedelta(minutes=60)  # a dose is overdue an hour after its time


def doses_per_day(freq):
    return len(FREQUENCIES[freq][1])


def scheduled_times(order, start, end):
    """All planned dose times of an order between start and end."""
    times = FREQUENCIES[order.frequency][1]
    if not times:
        return []
    begin = max(order.start_at, start)
    stop = min(x for x in (end, order.end_at, order.stopped_at) if x)
    out = []
    day = begin.date()
    while day <= stop.date():
        for t in times:
            dt = datetime.combine(day, t)
            if begin <= dt <= stop and dt >= order.start_at:
                out.append(dt)
        day += timedelta(days=1)
    return out


def dose_rows(order, start, end, now):
    """Planned doses with what was recorded against each: [(time, administration or None, state)]."""
    recorded = {a.scheduled_at: a for a in order.administrations if a.scheduled_at}
    rows = []
    for dt in scheduled_times(order, start, end):
        a = recorded.get(dt)
        if a:
            state = a.status
        elif now > dt + OVERDUE_AFTER:
            state = "overdue"
        elif now >= dt - timedelta(minutes=30):
            state = "due"
        else:
            state = "later"
        rows.append((dt, a, state))
    return rows


def vital_alerts(v):
    """Return a short description of out-of-range values (adult ranges; doctors can override clinically)."""
    out = []
    if v.temp is not None:
        t = Decimal(str(v.temp))
        if t >= Decimal("100.4"):
            out.append(f"Fever {t}°F")
        elif t < Decimal("95"):
            out.append(f"Low temp {t}°F")
    if v.pulse is not None and (v.pulse > 120 or v.pulse < 50):
        out.append(f"Pulse {v.pulse}")
    if v.bp_sys is not None and (v.bp_sys >= 180 or v.bp_sys < 90):
        out.append(f"BP {v.bp_sys}/{v.bp_dia or '?'}")
    if v.rr is not None and (v.rr > 24 or v.rr < 10):
        out.append(f"Resp. rate {v.rr}")
    if v.spo2 is not None and v.spo2 < 92:
        out.append(f"SpO2 {v.spo2}%")
    if v.sugar is not None and (v.sugar < 70 or v.sugar > 300):
        out.append(f"Sugar {v.sugar}")
    if v.pain is not None and v.pain >= 7:
        out.append(f"Pain {v.pain}/10")
    return ", ".join(out)


def shift_now(now=None):
    h = (now or datetime.now()).hour
    return "Morning" if 7 <= h < 14 else ("Evening" if 14 <= h < 21 else "Night")
