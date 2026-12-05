"""Doctor OPD schedules and free appointment slots.

A doctor's weekly schedule (Admin > Users > doctor) is split into slots, e.g. 10:00, 10:15, 10:30 ...
A slot is taken by a booked appointment, or held by an online request that reception has not handled yet.
On a leave day the doctor has no slots. A doctor with no schedule is booked the old way (reception picks a time).
"""
from datetime import date, datetime, timedelta

from .extensions import db
from .models import Appointment, AppointmentRequest, DoctorLeave, DoctorSchedule

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SLOT_CHOICES = (5, 10, 15, 20, 30, 45, 60)
DAYS_AHEAD = 30           # the website offers slots up to 30 days ahead
WEB_LEAD_MINUTES = 60     # a website patient cannot pick a slot starting within the next hour


def mins(hhmm):
    """'09:30' -> 570; None if not a valid HH:MM time."""
    try:
        h, m = hhmm.split(":")
        h, m = int(h), int(m)
    except (AttributeError, ValueError):
        return None
    return h * 60 + m if len(hhmm) == 5 and 0 <= h < 24 and 0 <= m < 60 else None


def hhmm(n):
    return f"{n // 60:02d}:{n % 60:02d}"


def schedule(doctor_id):
    return DoctorSchedule.query.filter_by(doctor_id=doctor_id).order_by(DoctorSchedule.weekday, DoctorSchedule.start).all()


def has_schedule(doctor_id):
    return db.session.query(DoctorSchedule.id).filter_by(doctor_id=doctor_id).first() is not None


def leave_on(doctor_id, d):
    return DoctorLeave.query.filter(DoctorLeave.doctor_id == doctor_id, DoctorLeave.from_date <= d, DoctorLeave.to_date >= d).first()


def all_slots(doctor_id, d):
    """Every slot start time of the doctor's sessions on date d, as [(time, minutes)], ignoring bookings."""
    out = []
    for s in DoctorSchedule.query.filter_by(doctor_id=doctor_id, weekday=d.weekday()).order_by(DoctorSchedule.start).all():
        a, b, step = mins(s.start), mins(s.end), max(5, s.slot_minutes or 15)
        if a is None or b is None:
            continue
        t = a
        while t + step <= b:
            out.append((hhmm(t), step))
            t += step
    return out


def free_slots(doctor_id, d, for_website=False, ignore_request=None):
    """Free slot times ('HH:MM') for the doctor on date d, earliest first."""
    if d is None or d < date.today() or leave_on(doctor_id, d):
        return []
    if for_website and d > date.today() + timedelta(days=DAYS_AHEAD):
        return []
    slots = all_slots(doctor_id, d)
    if not slots:
        return []
    booked = [mins(a.time) for a in Appointment.query.filter(Appointment.doctor_id == doctor_id, Appointment.date == d,
                                                             Appointment.status != "cancelled").all()]
    held = {r.preferred_time for r in AppointmentRequest.query.filter(
        AppointmentRequest.doctor_id == doctor_id, AppointmentRequest.preferred_date == d, AppointmentRequest.status == "new",
        AppointmentRequest.preferred_time != "", AppointmentRequest.id != (ignore_request or 0)).all()}
    earliest = -1
    if d == date.today():
        n = datetime.now()
        earliest = n.hour * 60 + n.minute + (WEB_LEAD_MINUTES if for_website else 0)
    out = []
    for t, step in slots:
        start = mins(t)
        if start < earliest or t in held:
            continue
        if any(b is not None and start <= b < start + step for b in booked):  # an appointment inside this slot
            continue
        out.append(t)
    return out


def timings_text(doctor_id):
    """The schedule as website 'OPD timings' lines, e.g. 'Mon - Fri | 10:00 - 14:00'. Days with the same hours are joined."""
    by_day = {}
    for s in schedule(doctor_id):
        by_day.setdefault(s.weekday, []).append(f"{s.start} - {s.end}")
    groups = []  # [(first day, last day, hours)]
    for wd in range(7):
        if wd not in by_day:
            continue
        hours = ", ".join(by_day[wd])
        if groups and groups[-1][2] == hours and groups[-1][1] == wd - 1:
            groups[-1] = (groups[-1][0], wd, hours)
        else:
            groups.append((wd, wd, hours))
    return "\n".join((DAYS[a] if a == b else f"{DAYS[a]} - {DAYS[b]}") + " | " + h for a, b, h in groups)
