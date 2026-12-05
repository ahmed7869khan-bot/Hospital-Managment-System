"""Database tables. Money is stored as exact decimals (Numeric 12,2)."""
from datetime import datetime
from decimal import Decimal

from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

Money = lambda: db.Numeric(12, 2)  # noqa: E731

ROLES = ["admin", "management", "reception", "doctor", "nurse", "lab", "pharmacy", "billing"]


def now():
    return datetime.now().replace(microsecond=0)


class Setting(db.Model):
    __tablename__ = "settings"
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text, default="")

    @staticmethod
    def get(key, default=""):
        s = db.session.get(Setting, key)
        return s.value if s and s.value is not None else default

    @staticmethod
    def put(key, value):
        s = db.session.get(Setting, key) or Setting(key=key)
        s.value = value
        db.session.add(s)


class Department(db.Model):
    __tablename__ = "departments"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    # public website
    name_ur = db.Column(db.String(120), default="")
    description = db.Column(db.Text, default="")
    description_ur = db.Column(db.Text, default="")
    show_on_website = db.Column(db.Boolean, default=True, nullable=False)
    services = db.Column(db.Text, default="")  # website: treatments offered, one per line
    services_ur = db.Column(db.Text, default="")
    faq = db.Column(db.Text, default="")  # website: "Question? | Answer" one per line
    faq_ur = db.Column(db.Text, default="")
    opd_hours = db.Column(db.Text, default="")  # "Mon - Fri | 9am - 5pm" one per line shows as a table
    centre_id = db.Column(db.Integer, db.ForeignKey("centres.id"))  # centre of excellence it belongs to
    centre = db.relationship("Centre", back_populates="departments")


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(60), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    employee_id = db.Column(db.String(40), default="")
    mobile = db.Column(db.String(20), default="")
    registration_no = db.Column(db.String(60), default="")
    hpr_id = db.Column(db.String(30), default="")  # Healthcare Professionals Registry ID (ABDM)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    consult_fee = db.Column(Money(), default=0)
    password_hash = db.Column(db.String(255), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    must_change_password = db.Column(db.Boolean, default=True, nullable=False)
    failed_logins = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime)
    last_login = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=now)
    # public website profile (doctors)
    qualifications = db.Column(db.String(200), default="")
    designation = db.Column(db.String(80), default="")  # website: e.g. "Senior Consultant - Cardiology"
    experience_years = db.Column(db.Integer, default=0)
    opd_timings = db.Column(db.String(200), default="")
    bio = db.Column(db.Text, default="")
    bio_ur = db.Column(db.Text, default="")
    show_on_website = db.Column(db.Boolean, default=True, nullable=False)
    languages = db.Column(db.String(200), default="")  # e.g. "English, Hindi, Urdu"
    expertise = db.Column(db.Text, default="")  # one per line
    education = db.Column(db.Text, default="")  # one per line
    is_head = db.Column(db.Boolean, default=False, nullable=False)  # head of department badge
    lab_signatory = db.Column(db.Boolean, default=False, nullable=False)  # may sign off lab / imaging reports
    opd_room = db.Column(db.String(20), default="")  # shown on the waiting-room display, e.g. "Room 3"
    custom_role_id = db.Column(db.Integer, db.ForeignKey("custom_roles.id"))  # optional: permissions from a custom role
    photo_consent = db.Column(db.Boolean, default=False, nullable=False)  # photo shown only with written consent
    department = db.relationship("Department")
    custom_role = db.relationship("CustomRole")

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)


class Patient(db.Model):
    __tablename__ = "patients"
    id = db.Column(db.Integer, primary_key=True)
    uhid = db.Column(db.String(20), unique=True)
    name = db.Column(db.String(120), nullable=False, index=True)
    gender = db.Column(db.String(1), default="")
    dob = db.Column(db.Date)
    phone = db.Column(db.String(20), index=True, default="")
    address = db.Column(db.String(255), default="")
    allergies = db.Column(db.String(255), default="")
    blood_group = db.Column(db.String(5), default="")
    abha = db.Column(db.String(30), default="")
    abha_address = db.Column(db.String(60), default="")  # e.g. name@abdm (ABDM health ID address)
    emergency_contact = db.Column(db.String(120), default="")
    consent_given = db.Column(db.Boolean, default=False, nullable=False)
    messages_ok = db.Column(db.Boolean, default=True, nullable=False)  # appointment / report SMS and WhatsApp (patient can opt out)
    created_at = db.Column(db.DateTime, default=now)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))

    @property
    def age(self):
        if not self.dob:
            return ""
        t = datetime.now().date()
        return t.year - self.dob.year - ((t.month, t.day) < (self.dob.month, self.dob.day))


class Appointment(db.Model):
    __tablename__ = "appointments"
    __table_args__ = (db.UniqueConstraint("doctor_id", "date", "token", name="uq_token_per_doctor_day"),)
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    time = db.Column(db.String(5), nullable=False)
    reason = db.Column(db.String(255), default="")
    status = db.Column(db.String(20), default="booked", nullable=False)  # booked, checked_in, in_consult, done, cancelled
    token = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=now)
    checked_in_at = db.Column(db.DateTime)
    mode = db.Column(db.String(10), default="In person", nullable=False)  # In person, Video
    video_room = db.Column(db.String(40), default="")  # random, unguessable
    tele_consent = db.Column(db.Boolean, default=False, nullable=False)  # Telemedicine Practice Guidelines 2020

    @property
    def video_url(self):
        if self.mode != "Video" or not self.video_room:
            return ""
        server = (Setting.get("video_server") or "https://meet.jit.si").rstrip("/")
        return f"{server}/HMS-{self.video_room}"
    patient = db.relationship("Patient")
    doctor = db.relationship("User")


class DoctorSchedule(db.Model):
    """One OPD session of a doctor on a weekday, split into appointment slots (see hms/slots.py)."""
    __tablename__ = "doctor_schedules"
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    weekday = db.Column(db.Integer, nullable=False)  # 0 = Monday ... 6 = Sunday
    start = db.Column(db.String(5), nullable=False)  # "10:00"
    end = db.Column(db.String(5), nullable=False)  # "14:00"
    slot_minutes = db.Column(db.Integer, default=15, nullable=False)


class DoctorLeave(db.Model):
    """Days a doctor is away: no slots are offered, and no appointment can be booked."""
    __tablename__ = "doctor_leaves"
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    from_date = db.Column(db.Date, nullable=False)
    to_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(120), default="")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)


class Visit(db.Model):
    __tablename__ = "visits"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    appointment_id = db.Column(db.Integer, db.ForeignKey("appointments.id"))
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"))
    started_at = db.Column(db.DateTime, default=now, index=True)
    closed_at = db.Column(db.DateTime)
    complaints = db.Column(db.Text, default="")
    temp = db.Column(db.String(10), default="")
    bp = db.Column(db.String(10), default="")
    pulse = db.Column(db.String(10), default="")
    spo2 = db.Column(db.String(10), default="")
    weight = db.Column(db.String(10), default="")
    diagnosis = db.Column(db.String(255), default="")
    notes = db.Column(db.Text, default="")
    status = db.Column(db.String(10), default="open", nullable=False)
    patient = db.relationship("Patient")
    doctor = db.relationship("User")
    appointment = db.relationship("Appointment")


class LabTest(db.Model):
    __tablename__ = "lab_tests"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(20), default="Lab")  # Lab or Radiology
    sample = db.Column(db.String(60), default="")
    unit = db.Column(db.String(30), default="")
    normal_range = db.Column(db.String(120), default="")
    tat_hours = db.Column(db.Integer, default=24)
    price = db.Column(Money(), default=0)
    active = db.Column(db.Boolean, default=True, nullable=False)


class LabOrder(db.Model):
    __tablename__ = "lab_orders"
    id = db.Column(db.Integer, primary_key=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visits.id"), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    test_id = db.Column(db.Integer, db.ForeignKey("lab_tests.id"), nullable=False)
    # ordered -> collected (sample no.) -> resulted (entered, awaiting sign-off) -> reported (signed off; only now printable)
    status = db.Column(db.String(20), default="ordered", nullable=False)
    result = db.Column(db.Text, default="")
    flag = db.Column(db.String(20), default="")
    ordered_at = db.Column(db.DateTime, default=now)
    ordered_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    collected_at = db.Column(db.DateTime)
    reported_at = db.Column(db.DateTime)  # signed off (final)
    reported_by = db.Column(db.Integer, db.ForeignKey("users.id"))  # who signed off (pathologist / radiologist)
    sample_no = db.Column(db.String(30), default="", index=True)
    collected_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    result_at = db.Column(db.DateTime)  # result entered (preliminary until signed off)
    result_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    verify_note = db.Column(db.String(255), default="")
    rejected_reason = db.Column(db.String(255), default="")  # last sample rejection (haemolysed, clotted, wrong tube ...)
    amended_at = db.Column(db.DateTime)
    amend_log = db.Column(db.Text, default="")  # every change after sign-off: old value, new value, reason, who, when
    acknowledged_by = db.Column(db.Integer, db.ForeignKey("users.id"))  # a doctor confirmed they saw a critical result
    acknowledged_at = db.Column(db.DateTime)
    test = db.relationship("LabTest")
    patient = db.relationship("Patient")
    visit = db.relationship("Visit")
    entered_by_user = db.relationship("User", foreign_keys=[result_by])
    signed_by_user = db.relationship("User", foreign_keys=[reported_by])


class Item(db.Model):
    __tablename__ = "items"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    generic = db.Column(db.String(150), nullable=False)
    brand = db.Column(db.String(150), default="")
    strength = db.Column(db.String(60), default="")
    form = db.Column(db.String(40), default="")
    hsn = db.Column(db.String(20), default="")
    gst_rate = db.Column(db.Numeric(5, 2), default=0)
    schedule = db.Column(db.String(10), default="")
    unit = db.Column(db.String(30), default="")
    price = db.Column(Money(), default=0)  # selling price per unit (MRP)
    stock = db.Column(db.Integer, default=0, nullable=False)
    reorder_level = db.Column(db.Integer, default=0)
    active = db.Column(db.Boolean, default=True, nullable=False)

    @property
    def label(self):
        return " ".join(x for x in (self.generic, self.strength, self.form) if x)


class Prescription(db.Model):
    __tablename__ = "prescriptions"
    id = db.Column(db.Integer, primary_key=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visits.id"), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    dose = db.Column(db.String(40), default="")
    frequency = db.Column(db.String(40), default="")
    days = db.Column(db.Integer, default=0)
    qty = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="pending", nullable=False)  # pending, dispensed, cancelled
    created_at = db.Column(db.DateTime, default=now)
    dispensed_at = db.Column(db.DateTime)
    dispensed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    item = db.relationship("Item")
    patient = db.relationship("Patient")
    visit = db.relationship("Visit")


class Bed(db.Model):
    __tablename__ = "beds"
    id = db.Column(db.Integer, primary_key=True)
    ward = db.Column(db.String(80), nullable=False)
    bed_no = db.Column(db.String(30), unique=True, nullable=False)
    bed_class = db.Column(db.String(30), default="General")
    daily_rate = db.Column(Money(), default=0)
    status = db.Column(db.String(20), default="free", nullable=False)  # free, occupied, cleaning, blocked
    active = db.Column(db.Boolean, default=True, nullable=False)


class Admission(db.Model):
    __tablename__ = "admissions"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    bed_id = db.Column(db.Integer, db.ForeignKey("beds.id"), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reason = db.Column(db.String(255), default="")
    admitted_at = db.Column(db.DateTime, default=now)
    discharged_at = db.Column(db.DateTime)
    status = db.Column(db.String(20), default="admitted", nullable=False)
    # discharge summary (written by the doctor, printed for the patient)
    final_diagnosis = db.Column(db.Text, default="")
    hospital_course = db.Column(db.Text, default="")
    discharge_condition = db.Column(db.String(120), default="")
    discharge_meds = db.Column(db.Text, default="")
    discharge_advice = db.Column(db.Text, default="")
    follow_up = db.Column(db.String(255), default="")
    summary_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    summary_at = db.Column(db.DateTime)
    summary_ai = db.Column(db.Boolean, default=False, nullable=False)  # started from an AI draft
    patient = db.relationship("Patient")
    bed = db.relationship("Bed")
    doctor = db.relationship("User", foreign_keys=[doctor_id])
    summary_author = db.relationship("User", foreign_keys=[summary_by])


class Service(db.Model):
    """Tariff: anything billable that is not a consultation, test, medicine or bed day."""
    __tablename__ = "services"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    price = db.Column(Money(), default=0)
    gst_rate = db.Column(db.Numeric(5, 2), default=0)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Payer(db.Model):
    __tablename__ = "payers"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    type = db.Column(db.String(30), default="Insurer")  # Insurer, TPA, Corporate, Govt scheme
    preauth_required = db.Column(db.Boolean, default=True)
    documents = db.Column(db.String(255), default="")
    active = db.Column(db.Boolean, default=True, nullable=False)
    show_on_website = db.Column(db.Boolean, default=True, nullable=False)


class Supplier(db.Model):
    __tablename__ = "suppliers"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    gstin = db.Column(db.String(20), default="")
    contact = db.Column(db.String(120), default="")
    mobile = db.Column(db.String(20), default="")
    payment_terms_days = db.Column(db.Integer, default=30)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Bill(db.Model):
    __tablename__ = "bills"
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(30), unique=True)  # INV/2026-27/000001
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visits.id"), unique=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), unique=True)
    status = db.Column(db.String(20), default="open", nullable=False)  # open, paid, cancelled
    finalised_at = db.Column(db.DateTime)  # locked: no manual changes; later reductions need a credit note
    finalised_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    cancel_reason = db.Column(db.String(255), default="")
    payer_id = db.Column(db.Integer, db.ForeignKey("payers.id"))
    claim_status = db.Column(db.String(20), default="")  # see views.insurance.CLAIM_STATES
    claim_ref = db.Column(db.String(60), default="")
    policy_no = db.Column(db.String(60), default="")
    member_id = db.Column(db.String(60), default="")  # TPA / scheme card or member ID
    claim_amount = db.Column(Money())
    approved_amount = db.Column(Money())
    settled_amount = db.Column(Money())
    claim_submitted_at = db.Column(db.DateTime)
    claim_settled_at = db.Column(db.DateTime)
    deduction_note = db.Column(db.String(255), default="")
    package_id = db.Column(db.Integer, db.ForeignKey("payer_packages.id"))
    created_at = db.Column(db.DateTime, default=now, index=True)
    closed_at = db.Column(db.DateTime)
    patient = db.relationship("Patient")
    payer = db.relationship("Payer")
    package = db.relationship("PayerPackage")
    admission = db.relationship("Admission")
    visit = db.relationship("Visit")
    items = db.relationship("BillItem", order_by="BillItem.id", lazy="select", foreign_keys="BillItem.bill_id")
    payments = db.relationship("Payment", order_by="Payment.id", lazy="select")
    adjustments = db.relationship("BillAdjustment", order_by="BillAdjustment.id", lazy="select")

    @property
    def total(self):
        return sum((i.amount for i in self.items), Decimal("0"))

    @property
    def paid(self):
        return sum((p.amount for p in self.payments), Decimal("0"))

    @property
    def balance(self):
        return self.total - self.paid


class BillItem(db.Model):
    __tablename__ = "bill_items"
    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    source = db.Column(db.String(30), nullable=False)  # Consultation, Lab, Pharmacy, Bed, Service
    ref_type = db.Column(db.String(30), default="")
    ref_id = db.Column(db.Integer)
    description = db.Column(db.String(255), nullable=False)
    qty = db.Column(db.Numeric(10, 2), default=1)
    unit_price = db.Column(Money(), default=0)
    amount = db.Column(Money(), default=0)
    created_at = db.Column(db.DateTime, default=now, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    # a cancellation / discount is a NEGATIVE line (approved adjustment); the original line is never deleted
    reversal_of = db.Column(db.Integer, db.ForeignKey("bill_items.id"))
    credit_note_no = db.Column(db.String(30), default="")  # CN/2026-27/000001 when the bill was already finalised

    @property
    def reversed(self):
        return BillItem.query.filter_by(reversal_of=self.id).first() is not None


class BillAdjustment(db.Model):
    """A request to reduce a bill (cancel a line, discount, cancel the bill) or to refund money.
    Billing staff request; a manager approves. The requester can never approve their own request."""
    __tablename__ = "bill_adjustments"
    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)  # cancel_item, discount, refund, cancel_bill
    bill_item_id = db.Column(db.Integer, db.ForeignKey("bill_items.id"))
    amount = db.Column(Money(), default=0)
    mode = db.Column(db.String(20), default="")  # refund mode
    reference = db.Column(db.String(80), default="")
    reason = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), default="pending", nullable=False)  # pending, approved, rejected
    requested_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    requested_at = db.Column(db.DateTime, default=now, index=True)
    decided_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    decided_at = db.Column(db.DateTime)
    decision_note = db.Column(db.String(255), default="")
    credit_note_no = db.Column(db.String(30), default="")
    payment_id = db.Column(db.Integer, db.ForeignKey("payments.id"))  # the refund voucher
    bill = db.relationship("Bill", viewonly=True)
    item = db.relationship("BillItem")
    requester = db.relationship("User", foreign_keys=[requested_by])
    decider = db.relationship("User", foreign_keys=[decided_by])


class Payment(db.Model):
    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(30), unique=True)  # RCPT/2026-27/000001
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    amount = db.Column(Money(), nullable=False)
    mode = db.Column(db.String(20), default="Cash")
    reference = db.Column(db.String(80), default="")
    paid_at = db.Column(db.DateTime, default=now, index=True)
    received_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    bill = db.relationship("Bill", viewonly=True)
    receiver = db.relationship("User")


class BedStay(db.Model):
    """One row per bed the patient occupied during an admission (a transfer starts a new stay)."""
    __tablename__ = "bed_stays"
    id = db.Column(db.Integer, primary_key=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    bed_id = db.Column(db.Integer, db.ForeignKey("beds.id"), nullable=False)
    start_at = db.Column(db.DateTime, default=now, nullable=False)
    end_at = db.Column(db.DateTime)
    rate = db.Column(Money(), default=0)  # daily rate at the time of the stay
    bed = db.relationship("Bed")


class MedicationOrder(db.Model):
    """Inpatient medicine order written by a doctor; the nurse records each dose against it."""
    __tablename__ = "medication_orders"
    id = db.Column(db.Integer, primary_key=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    dose = db.Column(db.String(40), nullable=False)
    route = db.Column(db.String(20), default="Oral")
    frequency = db.Column(db.String(10), nullable=False)  # code from ipd_schedule.FREQUENCIES
    instructions = db.Column(db.String(255), default="")
    start_at = db.Column(db.DateTime, default=now, nullable=False)
    end_at = db.Column(db.DateTime)  # planned end (start + days)
    status = db.Column(db.String(20), default="active", nullable=False)  # active, stopped, completed
    ordered_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    stopped_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    stopped_at = db.Column(db.DateTime)
    prescription_id = db.Column(db.Integer, db.ForeignKey("prescriptions.id"))
    item = db.relationship("Item")
    admission = db.relationship("Admission")
    doctor = db.relationship("User", foreign_keys=[ordered_by])
    administrations = db.relationship("MedAdministration", order_by="MedAdministration.id", lazy="select")


class MedAdministration(db.Model):
    __tablename__ = "med_administrations"
    __table_args__ = (db.UniqueConstraint("order_id", "scheduled_at"),)  # one record per planned dose
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("medication_orders.id"), nullable=False, index=True)
    scheduled_at = db.Column(db.DateTime)  # empty for "as needed" (SOS) and STAT doses
    status = db.Column(db.String(20), nullable=False)  # given, held, refused
    given_at = db.Column(db.DateTime, default=now)
    given_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    note = db.Column(db.String(255), default="")
    nurse = db.relationship("User")


class VitalSign(db.Model):
    __tablename__ = "vital_signs"
    id = db.Column(db.Integer, primary_key=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    taken_at = db.Column(db.DateTime, default=now, nullable=False)
    temp = db.Column(db.Numeric(4, 1))  # deg F
    pulse = db.Column(db.Integer)
    bp_sys = db.Column(db.Integer)
    bp_dia = db.Column(db.Integer)
    rr = db.Column(db.Integer)
    spo2 = db.Column(db.Integer)
    pain = db.Column(db.Integer)  # 0-10
    sugar = db.Column(db.Integer)  # mg/dL
    intake_ml = db.Column(db.Integer)
    output_ml = db.Column(db.Integer)
    note = db.Column(db.String(255), default="")
    avpu = db.Column(db.String(1), default="A")  # A alert, C new confusion, V voice, P pain, U unresponsive
    on_oxygen = db.Column(db.Boolean, default=False)
    news2 = db.Column(db.Integer)  # early warning score (only when all 7 parts were recorded)
    abnormal = db.Column(db.String(255), default="")  # which values are out of range
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    nurse = db.relationship("User")


class NursingNote(db.Model):
    __tablename__ = "nursing_notes"
    id = db.Column(db.Integer, primary_key=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    shift = db.Column(db.String(10), nullable=False)  # Morning, Evening, Night
    note = db.Column(db.Text, nullable=False)
    ai = db.Column(db.Boolean, default=False, nullable=False)  # started from an AI handover draft
    written_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    written_at = db.Column(db.DateTime, default=now)
    author = db.relationship("User")


class Protocol(db.Model):
    """A disease protocol written and approved by the hospital's doctors (e.g. Dengue - adult)."""
    __tablename__ = "protocols"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    keywords = db.Column(db.String(255), default="")  # comma-separated words matched against the diagnosis
    setting = db.Column(db.String(10), default="Both")  # OPD, IPD, Both
    guidance = db.Column(db.Text, default="")  # nursing care, diet, warning signs, when to admit/refer
    status = db.Column(db.String(10), default="draft", nullable=False)  # draft, approved, retired
    approved_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    updated_at = db.Column(db.DateTime, default=now)
    items = db.relationship("ProtocolItem", order_by="ProtocolItem.id", lazy="select", cascade="all, delete-orphan")
    approver = db.relationship("User", foreign_keys=[approved_by])

    @property
    def keyword_list(self):
        words = [w.strip().lower() for w in (self.keywords or "").split(",") if w.strip()]
        return words or [self.name.lower()]


class ProtocolItem(db.Model):
    __tablename__ = "protocol_items"
    id = db.Column(db.Integer, primary_key=True)
    protocol_id = db.Column(db.Integer, db.ForeignKey("protocols.id"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)  # test, medicine
    test_id = db.Column(db.Integer, db.ForeignKey("lab_tests.id"))
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"))
    dose = db.Column(db.String(40), default="")
    route = db.Column(db.String(20), default="Oral")
    frequency = db.Column(db.String(10), default="")  # code from ipd_schedule.FREQUENCIES
    days = db.Column(db.Integer, default=0)
    qty = db.Column(db.Integer, default=0)  # 0 = work it out from frequency x days
    instructions = db.Column(db.String(255), default="")
    preselect = db.Column(db.Boolean, default=True, nullable=False)  # ticked by default when the doctor opens it
    test = db.relationship("LabTest")
    item = db.relationship("Item")


class DrugInteraction(db.Model):
    """Pairs of generic names that should not be given together without a check (maintained by the pharmacist)."""
    __tablename__ = "drug_interactions"
    id = db.Column(db.Integer, primary_key=True)
    generic_a = db.Column(db.String(150), nullable=False)
    generic_b = db.Column(db.String(150), nullable=False)
    severity = db.Column(db.String(20), default="Major")  # Moderate, Major, Contraindicated
    note = db.Column(db.String(255), default="")
    active = db.Column(db.Boolean, default=True, nullable=False)


class AIConsult(db.Model):
    """Every AI request and answer is kept for review. The input stored here has no name, UHID, phone or address."""
    __tablename__ = "ai_consults"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visits.id"))
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"))
    requested_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    requested_at = db.Column(db.DateTime, default=now)
    model = db.Column(db.String(60), default="")
    request_id = db.Column(db.String(80), default="")
    status = db.Column(db.String(20), default="ok")  # ok, error, refused
    input_json = db.Column(db.Text, default="")
    output_json = db.Column(db.Text, default="")
    error = db.Column(db.String(255), default="")
    accepted = db.Column(db.Text, default="")  # what the doctor chose to order from it
    lab_order_id = db.Column(db.Integer, db.ForeignKey("lab_orders.id"))  # set when the AI explained one lab result
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"))  # set when the AI checked a bill for missed charges
    purpose = db.Column(db.String(20), default="")  # "" treatment; "icd"; "opnote:<id>"; "preauth:<id>"; "claimcheck"
    doctor = db.relationship("User")


class ItemBatch(db.Model):
    """Stock is held per batch. Item.stock is always the total of its batches."""
    __tablename__ = "item_batches"
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False, index=True)
    batch_no = db.Column(db.String(40), nullable=False)
    expiry = db.Column(db.Date)  # empty only for opening stock loaded before batches existed
    qty = db.Column(db.Integer, default=0, nullable=False)
    cost = db.Column(Money(), default=0)  # purchase rate per unit, before GST
    mrp = db.Column(Money(), default=0)  # selling price per unit (GST inclusive)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"))
    grn_line_id = db.Column(db.Integer, db.ForeignKey("grn_lines.id"))
    received_at = db.Column(db.DateTime, default=now)
    item = db.relationship("Item")
    supplier = db.relationship("Supplier")


class PurchaseOrder(db.Model):
    __tablename__ = "purchase_orders"
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(30), unique=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    status = db.Column(db.String(20), default="draft", nullable=False)  # draft, sent, partly received, received, cancelled
    expected_date = db.Column(db.Date)
    notes = db.Column(db.String(255), default="")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)
    sent_at = db.Column(db.DateTime)
    supplier = db.relationship("Supplier")
    lines = db.relationship("POLine", order_by="POLine.id", lazy="select", cascade="all, delete-orphan")
    author = db.relationship("User")

    @property
    def total(self):
        return sum((line.amount for line in self.lines), Decimal("0"))


class POLine(db.Model):
    __tablename__ = "po_lines"
    id = db.Column(db.Integer, primary_key=True)
    po_id = db.Column(db.Integer, db.ForeignKey("purchase_orders.id"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    qty = db.Column(db.Integer, nullable=False)
    rate = db.Column(Money(), default=0)  # expected purchase rate before GST
    received_qty = db.Column(db.Integer, default=0, nullable=False)
    item = db.relationship("Item")

    @property
    def amount(self):
        gst = Decimal(str(self.item.gst_rate or 0))
        return (Decimal(str(self.rate or 0)) * self.qty * (1 + gst / 100)).quantize(Decimal("0.01"))

    @property
    def pending(self):
        return max(0, self.qty - (self.received_qty or 0))


class GoodsReceipt(db.Model):
    """A supplier delivery. Once posted it cannot be edited; mistakes are corrected with a stock adjustment."""
    __tablename__ = "goods_receipts"
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(30), unique=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    po_id = db.Column(db.Integer, db.ForeignKey("purchase_orders.id"))
    invoice_no = db.Column(db.String(60), nullable=False)
    invoice_date = db.Column(db.Date)
    received_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    received_at = db.Column(db.DateTime, default=now)
    notes = db.Column(db.String(255), default="")
    supplier = db.relationship("Supplier")
    po = db.relationship("PurchaseOrder")
    lines = db.relationship("GRNLine", order_by="GRNLine.id", lazy="select")
    receiver = db.relationship("User")
    __table_args__ = (db.UniqueConstraint("supplier_id", "invoice_no"),)  # the same supplier invoice cannot be entered twice

    @property
    def total(self):
        return sum((line.amount for line in self.lines), Decimal("0"))


class GRNLine(db.Model):
    __tablename__ = "grn_lines"
    id = db.Column(db.Integer, primary_key=True)
    grn_id = db.Column(db.Integer, db.ForeignKey("goods_receipts.id"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    po_line_id = db.Column(db.Integer, db.ForeignKey("po_lines.id"))
    batch_no = db.Column(db.String(40), nullable=False)
    expiry = db.Column(db.Date, nullable=False)
    qty = db.Column(db.Integer, nullable=False)
    free_qty = db.Column(db.Integer, default=0)
    rate = db.Column(Money(), default=0)
    mrp = db.Column(Money(), default=0)
    gst_rate = db.Column(db.Numeric(5, 2), default=0)
    item = db.relationship("Item")

    @property
    def amount(self):
        return (Decimal(str(self.rate or 0)) * self.qty * (1 + Decimal(str(self.gst_rate or 0)) / 100)).quantize(Decimal("0.01"))


class StockMove(db.Model):
    """Every stock change, for the item ledger and audits: GRN in, dispense out, adjustment."""
    __tablename__ = "stock_moves"
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False, index=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("item_batches.id"))
    qty = db.Column(db.Integer, nullable=False)  # + in, - out
    kind = db.Column(db.String(20), nullable=False)  # opening, receipt, dispense, adjustment, return
    reason = db.Column(db.String(255), default="")
    ref_type = db.Column(db.String(30), default="")
    ref_id = db.Column(db.Integer)
    by = db.Column(db.Integer, db.ForeignKey("users.id"))
    at = db.Column(db.DateTime, default=now, index=True)
    batch = db.relationship("ItemBatch")
    user = db.relationship("User")


class HealthPackage(db.Model):
    __tablename__ = "health_packages"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    name_ur = db.Column(db.String(150), default="")
    price = db.Column(Money(), default=0)
    includes = db.Column(db.Text, default="")  # one test / service per line
    includes_ur = db.Column(db.Text, default="")
    for_whom = db.Column(db.String(200), default="")
    active = db.Column(db.Boolean, default=True, nullable=False)
    category = db.Column(db.String(60), default="General")
    description = db.Column(db.Text, default="")
    description_ur = db.Column(db.Text, default="")


class AppointmentRequest(db.Model):
    """An online booking from the public website. Reception confirms it into a real appointment."""
    __tablename__ = "appointment_requests"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    mobile = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(120), default="")
    preferred_date = db.Column(db.Date)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    doctor_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    message = db.Column(db.String(500), default="")
    source = db.Column(db.String(40), default="")  # how they heard about the hospital
    package_id = db.Column(db.Integer, db.ForeignKey("health_packages.id"))
    status = db.Column(db.String(20), default="new", nullable=False)  # new, booked, rejected
    note = db.Column(db.String(255), default="")
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    handled_at = db.Column(db.DateTime)
    appointment_id = db.Column(db.Integer, db.ForeignKey("appointments.id"))
    preferred_time = db.Column(db.String(5), default="")  # a free slot the person picked (held until reception handles the request)
    department = db.relationship("Department")
    doctor = db.relationship("User", foreign_keys=[doctor_id])
    package = db.relationship("HealthPackage")


class Enquiry(db.Model):
    __tablename__ = "enquiries"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    mobile = db.Column(db.String(20), nullable=False)
    message = db.Column(db.String(1000), nullable=False)
    status = db.Column(db.String(20), default="new", nullable=False)  # new, done
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))


class Referral(db.Model):
    """A doctor or clinic outside the hospital refers a patient (website form)."""
    __tablename__ = "referrals"
    id = db.Column(db.Integer, primary_key=True)
    doctor_name = db.Column(db.String(120), nullable=False)
    doctor_mobile = db.Column(db.String(20), nullable=False)
    doctor_email = db.Column(db.String(120), default="")
    facility = db.Column(db.String(150), default="")
    patient_name = db.Column(db.String(120), nullable=False)
    patient_mobile = db.Column(db.String(20), nullable=False)
    timeframe = db.Column(db.String(30), default="Routine")
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    reason = db.Column(db.String(1000), default="")
    status = db.Column(db.String(20), default="new", nullable=False)  # new, done
    note = db.Column(db.String(255), default="")
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    department = db.relationship("Department")


class HomeRequest(db.Model):
    """Website request for a service at home (lab sample collection, medicine delivery, nursing, physiotherapy).
    Reception calls back to arrange it - nothing is booked automatically."""
    __tablename__ = "home_requests"
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)  # lab, medicines, nursing, physio
    name = db.Column(db.String(120), nullable=False)
    mobile = db.Column(db.String(20), nullable=False)
    address = db.Column(db.String(300), nullable=False)
    pincode = db.Column(db.String(10), default="")
    preferred_date = db.Column(db.Date)
    preferred_time = db.Column(db.String(20), default="")
    details = db.Column(db.String(1000), default="")
    uhid = db.Column(db.String(20), default="")  # as typed by the person (optional)
    status = db.Column(db.String(20), default="new", nullable=False)  # new, done
    note = db.Column(db.String(255), default="")
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))


class Testimonial(db.Model):
    """Patient feedback shown on the website - only with the patient's written permission."""
    __tablename__ = "testimonials"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)  # as the patient agreed to be named, e.g. "R. Sharma"
    text = db.Column(db.Text, nullable=False)
    text_ur = db.Column(db.Text, default="")
    rating = db.Column(db.Integer, default=5)
    consent = db.Column(db.Boolean, default=False, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Article(db.Model):
    """Health tips / news on the website."""
    __tablename__ = "articles"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    title_ur = db.Column(db.String(200), default="")
    summary = db.Column(db.String(400), default="")
    body = db.Column(db.Text, default="")
    body_ur = db.Column(db.Text, default="")
    category = db.Column(db.String(60), default="Health tips")
    published = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now, index=True)


class JobOpening(db.Model):
    __tablename__ = "job_openings"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id"))
    location = db.Column(db.String(100), default="")
    description = db.Column(db.Text, default="")
    active = db.Column(db.Boolean, default=True, nullable=False)
    department = db.relationship("Department")


class JobApplication(db.Model):
    __tablename__ = "job_applications"
    id = db.Column(db.Integer, primary_key=True)
    opening_id = db.Column(db.Integer, db.ForeignKey("job_openings.id"))
    name = db.Column(db.String(120), nullable=False)
    mobile = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(120), default="")
    qualification = db.Column(db.String(200), default="")
    experience_years = db.Column(db.Integer, default=0)
    message = db.Column(db.String(1000), default="")
    status = db.Column(db.String(20), default="new", nullable=False)  # new, done
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    opening = db.relationship("JobOpening")


class Centre(db.Model):
    """Centre of excellence: groups specialties on the website (e.g. Heart Centre = Cardiology + ICU)."""
    __tablename__ = "centres"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    name_ur = db.Column(db.String(150), default="")
    description = db.Column(db.Text, default="")
    description_ur = db.Column(db.Text, default="")
    photo = db.Column(db.String(30), default="")  # bundled photo name, e.g. CARDIO
    active = db.Column(db.Boolean, default=True, nullable=False)
    departments = db.relationship("Department", back_populates="centre", order_by="Department.name")


class Promotion(db.Model):
    """Website banner slide and/or offer card, shown only between its dates."""
    __tablename__ = "promotions"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    title_ur = db.Column(db.String(150), default="")
    text = db.Column(db.String(400), default="")
    text_ur = db.Column(db.String(400), default="")
    button = db.Column(db.String(40), default="Book now")
    link = db.Column(db.String(255), default="/book")  # a page on this site (/packages) or https://...
    photo = db.Column(db.String(30), default="")  # bundled photo name
    placement = db.Column(db.String(20), default="Both")  # Slider, Offer, Both
    starts_on = db.Column(db.Date)
    ends_on = db.Column(db.Date)
    sort = db.Column(db.Integer, default=0)
    active = db.Column(db.Boolean, default=True, nullable=False)


class IcdCode(db.Model):
    """Diagnosis code list (WHO ICD-10 / ICD-11 as licensed by the hospital). Imported by the admin."""
    __tablename__ = "icd_codes"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(12), unique=True, nullable=False)
    title = db.Column(db.String(255), nullable=False, index=True)
    chapter = db.Column(db.String(120), default="")
    active = db.Column(db.Boolean, default=True, nullable=False)


class Diagnosis(db.Model):
    """A coded diagnosis on an OPD visit or an admission (discharge). The code and title are copied so the record
    stays correct even if the code list is changed later."""
    __tablename__ = "diagnoses"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visits.id"), index=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), index=True)
    icd_id = db.Column(db.Integer, db.ForeignKey("icd_codes.id"))
    code = db.Column(db.String(12), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    is_primary = db.Column(db.Boolean, default=False, nullable=False)
    via = db.Column(db.String(10), default="doctor")  # doctor, ai (chosen by the doctor from an AI suggestion)
    added_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    added_at = db.Column(db.DateTime, default=now)


class Theatre(db.Model):
    __tablename__ = "theatres"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(80), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Surgery(db.Model):
    """An operation: booking -> WHO checklist (sign in, time out, sign out) -> operation note -> charges."""
    __tablename__ = "surgeries"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    theatre_id = db.Column(db.Integer, db.ForeignKey("theatres.id"), nullable=False)
    procedure = db.Column(db.String(200), nullable=False)
    side = db.Column(db.String(20), default="")  # Left / Right / Bilateral / Not applicable
    service_id = db.Column(db.Integer, db.ForeignKey("services.id"))  # procedure charge
    anaesthesia_service_id = db.Column(db.Integer, db.ForeignKey("services.id"))  # anaesthesia charge
    surgeon_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    assistant = db.Column(db.String(120), default="")
    anaesthetist_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    anaesthesia = db.Column(db.String(20), default="General")
    priority = db.Column(db.String(12), default="Elective")  # Elective, Urgent, Emergency
    scheduled_at = db.Column(db.DateTime, nullable=False, index=True)
    minutes = db.Column(db.Integer, default=60)
    status = db.Column(db.String(15), default="scheduled", nullable=False)  # scheduled, in_progress, completed, cancelled
    consent = db.Column(db.Boolean, default=False, nullable=False)  # written informed consent on file
    started_at = db.Column(db.DateTime)
    ended_at = db.Column(db.DateTime)
    cancel_reason = db.Column(db.String(255), default="")
    checklist = db.Column(db.Text, default="{}")  # JSON {"sign_in": {"items": [...], "by": id, "at": iso}, ...}
    # operation note
    pre_op_diagnosis = db.Column(db.String(255), default="")
    post_op_diagnosis = db.Column(db.String(255), default="")
    findings = db.Column(db.Text, default="")
    procedure_details = db.Column(db.Text, default="")
    implants = db.Column(db.String(255), default="")
    blood_loss_ml = db.Column(db.Integer)
    complications = db.Column(db.String(255), default="")
    specimen = db.Column(db.String(255), default="")
    post_op_orders = db.Column(db.Text, default="")
    note_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    note_at = db.Column(db.DateTime)
    note_ai = db.Column(db.Boolean, default=False, nullable=False)  # started from an AI draft
    charged = db.Column(db.Boolean, default=False, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)
    patient = db.relationship("Patient")
    admission = db.relationship("Admission")
    theatre = db.relationship("Theatre")
    service = db.relationship("Service", foreign_keys=[service_id])
    anaesthesia_service = db.relationship("Service", foreign_keys=[anaesthesia_service_id])
    surgeon = db.relationship("User", foreign_keys=[surgeon_id])
    anaesthetist = db.relationship("User", foreign_keys=[anaesthetist_id])
    note_author = db.relationship("User", foreign_keys=[note_by])

    @property
    def ends_at(self):
        from datetime import timedelta
        return self.scheduled_at + timedelta(minutes=self.minutes or 60)


class PayerRate(db.Model):
    """Rate card: the price agreed with an insurer / TPA / scheme for one service or test."""
    __tablename__ = "payer_rates"
    id = db.Column(db.Integer, primary_key=True)
    payer_id = db.Column(db.Integer, db.ForeignKey("payers.id"), nullable=False, index=True)
    service_id = db.Column(db.Integer, db.ForeignKey("services.id"))
    lab_test_id = db.Column(db.Integer, db.ForeignKey("lab_tests.id"))
    rate = db.Column(Money(), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    payer = db.relationship("Payer")
    service = db.relationship("Service")
    lab_test = db.relationship("LabTest")


class PayerPackage(db.Model):
    """A fixed-price package agreed with an insurer / scheme (e.g. a PM-JAY procedure package)."""
    __tablename__ = "payer_packages"
    id = db.Column(db.Integer, primary_key=True)
    payer_id = db.Column(db.Integer, db.ForeignKey("payers.id"), nullable=False, index=True)
    code = db.Column(db.String(40), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    rate = db.Column(Money(), nullable=False)
    los_days = db.Column(db.Integer, default=0)  # expected length of stay
    includes = db.Column(db.Text, default="")
    active = db.Column(db.Boolean, default=True, nullable=False)
    payer = db.relationship("Payer")


class PreAuth(db.Model):
    """Pre-authorisation (cashless approval) request to an insurer / TPA."""
    __tablename__ = "preauths"
    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    payer_id = db.Column(db.Integer, db.ForeignKey("payers.id"), nullable=False)
    kind = db.Column(db.String(20), default="Initial")  # Initial, Enhancement, Final
    requested_amount = db.Column(Money(), nullable=False)
    approved_amount = db.Column(Money())
    status = db.Column(db.String(20), default="Draft", nullable=False)  # Draft, Submitted, Query raised, Approved, Partially approved, Rejected
    ref_no = db.Column(db.String(60), default="")
    diagnosis = db.Column(db.String(255), default="")
    procedure = db.Column(db.String(255), default="")
    justification = db.Column(db.Text, default="")
    justification_ai = db.Column(db.Boolean, default=False, nullable=False)
    query_note = db.Column(db.String(500), default="")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)
    submitted_at = db.Column(db.DateTime)
    decided_at = db.Column(db.DateTime)
    payer = db.relationship("Payer")
    author = db.relationship("User")


class ClaimDocument(db.Model):
    """A scanned document for an insurance claim (PDF / photo). Stored in the instance folder, never public."""
    __tablename__ = "claim_documents"
    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    doc_type = db.Column(db.String(80), nullable=False)
    filename = db.Column(db.String(150), default="")
    stored_name = db.Column(db.String(80), nullable=False)
    size = db.Column(db.Integer, default=0)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    uploaded_at = db.Column(db.DateTime, default=now)
    uploader = db.relationship("User")


class CustomRole(db.Model):
    """A hospital-defined role built on a standard one (e.g. 'OT nurse' based on Nurse). Screens follow the base role;
    the permission matrix decides what the custom role may open and do."""
    __tablename__ = "custom_roles"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(80), nullable=False)
    base_role = db.Column(db.String(20), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Permission(db.Model):
    """One cell of the permission matrix. No row = the built-in rule applies."""
    __tablename__ = "permissions"
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(30), nullable=False)  # standard role or custom role code
    module = db.Column(db.String(30), nullable=False)
    level = db.Column(db.Integer, nullable=False)  # 0 none, 1 view, 2 edit, 3 approve
    __table_args__ = (db.UniqueConstraint("role", "module"),)


class PermissionLog(db.Model):
    __tablename__ = "permission_log"
    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.String(30), nullable=False)
    module = db.Column(db.String(30), nullable=False)
    old_level = db.Column(db.Integer)  # None = default
    new_level = db.Column(db.Integer)
    changed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    changed_at = db.Column(db.DateTime, default=now, index=True)
    user = db.relationship("User")


class RxTemplate(db.Model):
    """A doctor's favourite: diagnosis, advice, medicines and tests applied to a visit in one click."""
    __tablename__ = "rx_templates"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    shared = db.Column(db.Boolean, default=False, nullable=False)  # visible to all doctors
    diagnosis = db.Column(db.String(255), default="")
    advice = db.Column(db.Text, default="")
    medicines = db.Column(db.Text, default="[]")  # JSON [{item_id, dose, frequency, days, qty}]
    tests = db.Column(db.Text, default="[]")  # JSON [lab_test_id]
    uses = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=now)
    owner = db.relationship("User")


class Vaccine(db.Model):
    """Immunisation schedule (starter: India UIP). Due age in days from birth. Edit in Master data."""
    __tablename__ = "vaccines"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    due_days = db.Column(db.Integer, nullable=False)  # age in days when due
    window_days = db.Column(db.Integer, default=28)  # overdue after due + window
    stage = db.Column(db.String(30), default="")  # "Birth", "6 weeks" ...
    active = db.Column(db.Boolean, default=True, nullable=False)


class Vaccination(db.Model):
    __tablename__ = "vaccinations"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    vaccine_id = db.Column(db.Integer, db.ForeignKey("vaccines.id"), nullable=False)
    given_on = db.Column(db.Date, nullable=False)
    batch_no = db.Column(db.String(40), default="")
    site = db.Column(db.String(40), default="")  # e.g. Left thigh
    note = db.Column(db.String(255), default="")
    given_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    recorded_at = db.Column(db.DateTime, default=now)
    vaccine = db.relationship("Vaccine")
    nurse = db.relationship("User")
    __table_args__ = (db.UniqueConstraint("patient_id", "vaccine_id"),)


class Pregnancy(db.Model):
    """Antenatal (ANC) record."""
    __tablename__ = "pregnancies"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    lmp = db.Column(db.Date, nullable=False)
    edd = db.Column(db.Date, nullable=False)  # LMP + 280 days (Naegele) unless corrected by scan
    gravida = db.Column(db.Integer, default=1)
    para = db.Column(db.Integer, default=0)
    living = db.Column(db.Integer, default=0)
    abortions = db.Column(db.Integer, default=0)
    blood_group = db.Column(db.String(5), default="")
    risk_factors = db.Column(db.String(255), default="")
    status = db.Column(db.String(15), default="active", nullable=False)  # active, delivered, ended
    outcome = db.Column(db.String(255), default="")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)
    visits = db.relationship("AncVisit", order_by="AncVisit.visit_date", lazy="select")


class AncVisit(db.Model):
    __tablename__ = "anc_visits"
    id = db.Column(db.Integer, primary_key=True)
    pregnancy_id = db.Column(db.Integer, db.ForeignKey("pregnancies.id"), nullable=False, index=True)
    visit_date = db.Column(db.Date, nullable=False)
    weight = db.Column(db.Numeric(5, 1))
    bp_sys = db.Column(db.Integer)
    bp_dia = db.Column(db.Integer)
    hb = db.Column(db.Numeric(4, 1))
    urine_albumin = db.Column(db.String(10), default="")
    urine_sugar = db.Column(db.String(10), default="")
    fundal_height = db.Column(db.Integer)  # cm
    fhr = db.Column(db.Integer)  # fetal heart rate
    presentation = db.Column(db.String(20), default="")
    td_dose = db.Column(db.String(20), default="")  # Td-1, Td-2, Td booster
    ifa_tablets = db.Column(db.Integer)
    calcium_tablets = db.Column(db.Integer)
    notes = db.Column(db.String(500), default="")
    next_visit = db.Column(db.Date)
    flags = db.Column(db.String(255), default="")
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    recorder = db.relationship("User")


class Message(db.Model):
    """Patient message outbox: appointment confirmation / reminder, report ready. Sent by the SMS provider when one is
    set up (Settings), otherwise shown in the Outbox for staff to send with WhatsApp in one click."""
    __tablename__ = "messages"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), index=True)
    to = db.Column(db.String(20), nullable=False)
    kind = db.Column(db.String(30), nullable=False)  # confirm, reminder, report, custom
    text = db.Column(db.String(640), nullable=False)
    status = db.Column(db.String(12), default="queued", nullable=False)  # queued, sent, failed, cancelled
    channel = db.Column(db.String(12), default="")  # sms, whatsapp (manual)
    ref_type = db.Column(db.String(20), default="")
    ref_id = db.Column(db.Integer)
    error = db.Column(db.String(255), default="")
    provider_ref = db.Column(db.String(80), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)
    sent_at = db.Column(db.DateTime)
    sent_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    patient = db.relationship("Patient")
    __table_args__ = (db.Index("ix_messages_ref", "kind", "ref_type", "ref_id"),)


class FamilyContact(db.Model):
    """An attendant (family member) of an admitted patient. Gets status-only updates; consent is recorded per attendant."""
    __tablename__ = "family_contacts"
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id"), nullable=False, index=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    relation = db.Column(db.String(40), default="")
    lang = db.Column(db.String(2), default="en", nullable=False)  # en / ur
    consent_by = db.Column(db.String(20), nullable=False)  # patient / next_of_kin
    consent_name = db.Column(db.String(120), nullable=False)  # who gave the consent
    token = db.Column(db.String(40), unique=True, nullable=False)  # no-login timeline link
    active = db.Column(db.Boolean, default=True, nullable=False)  # False once removed
    added_by = db.Column(db.Integer, db.ForeignKey("users.id"))  # staff user who recorded the consent
    added_at = db.Column(db.DateTime, default=now)
    removed_at = db.Column(db.DateTime)


class TrackerEvent(db.Model):
    """A status change of an admission shown on the family tracker. Stored once; messages go out from it."""
    __tablename__ = "tracker_events"
    id = db.Column(db.Integer, primary_key=True)
    admission_id = db.Column(db.Integer, db.ForeignKey("admissions.id"), nullable=False, index=True)
    surgery_id = db.Column(db.Integer, db.ForeignKey("surgeries.id"))
    kind = db.Column(db.String(20), nullable=False)
    location = db.Column(db.String(120), default="")  # ward and bed, or theatre name
    at = db.Column(db.DateTime, default=now, nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    ref = db.Column(db.String(40), default="", nullable=False)  # tells apart repeat events of one kind (e.g. a second transfer)
    __table_args__ = (db.UniqueConstraint("admission_id", "kind", "surgery_id", "ref", name="uq_tracker_event"),)


class PortalOtp(db.Model):
    """One-time login code for the patient portal. Only a hash of the code is stored."""
    __tablename__ = "portal_otps"
    id = db.Column(db.Integer, primary_key=True)
    mobile = db.Column(db.String(10), nullable=False, index=True)  # last 10 digits
    code_hash = db.Column(db.String(255), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)
    ip = db.Column(db.String(45), default="")
    created_at = db.Column(db.DateTime, default=now, index=True)


class PaymentLink(db.Model):
    """A Razorpay payment link sent to a patient for a bill. Payments are recorded only from Razorpay's own answer."""
    __tablename__ = "payment_links"
    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id"), nullable=False, index=True)
    plink_id = db.Column(db.String(40), unique=True, nullable=False)
    short_url = db.Column(db.String(255), default="")
    amount = db.Column(Money(), nullable=False)
    reference_id = db.Column(db.String(40), default="")
    status = db.Column(db.String(20), default="created", nullable=False)  # created, partially_paid, paid, expired, cancelled
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=now)
    paid_at = db.Column(db.DateTime)
    bill = db.relationship("Bill")


class Counter(db.Model):
    """Gap-free document numbers per series and financial year (e.g. INV/2026-27)."""
    __tablename__ = "counters"
    name = db.Column(db.String(40), primary_key=True)
    value = db.Column(db.Integer, default=0, nullable=False)


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(60), nullable=False)
    entity = db.Column(db.String(40), default="")
    entity_id = db.Column(db.Integer)
    detail = db.Column(db.String(255), default="")
    ip = db.Column(db.String(45), default="")
    at = db.Column(db.DateTime, default=now, index=True)
    user = db.relationship("User")
