"""Public hospital website (no login) + the reception inbox for online booking requests, enquiries, referrals and job applications.
Everything shown here comes from the hospital app: Departments, doctor accounts, Payers, Health packages, Settings."""
import os
import re
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from sqlalchemy import or_

from ..extensions import db
from ..i18n import lang, pick, t
from ..models import (Appointment, AppointmentRequest, Article, Bed, Centre, Department, Enquiry, HealthPackage, HomeRequest, JobApplication, JobOpening,
                      Patient, Payer, Promotion, Referral, Setting, Testimonial, User, now)
from ..security import audit, roles_required
from ..slots import free_slots, has_schedule, leave_on
from . import get_or_404

bp = Blueprint("site", __name__)
inbox = Blueprint("inbox", __name__, url_prefix="/staff/requests")
MAX_FORMS_PER_HOUR = 5  # per computer (IP), to stop spam
SOURCES = ["Google search", "Facebook / Instagram", "YouTube", "WhatsApp", "Friend or family", "Doctor referral",
           "Newspaper / hoarding", "Insurance / TPA", "Old patient", "Other"]
TIMEFRAMES = ["Within 24 hours", "Within 3 days", "Routine"]
# services at home the hospital may offer - each is OFF until switched on in Settings > Website (only what CMC really provides)
HOME_KINDS = [("lab", "Blood test sample collection at home"), ("medicines", "Medicine delivery at home"),
              ("nursing", "Nursing care at home"), ("physio", "Physiotherapy at home")]
HOME_TIMES = ["Morning (7 - 10 am)", "Late morning (10 am - 1 pm)", "Afternoon (1 - 5 pm)", "Evening (5 - 8 pm)"]
SOCIAL = [("social_facebook", "Facebook"), ("social_instagram", "Instagram"), ("social_youtube", "YouTube"), ("social_linkedin", "LinkedIn")]

ICONS = [  # (words in the specialty name, icon) - drawn in site/base.html
    (("cardio", "heart"), "heart"), (("ortho", "bone", "spine", "joint", "physio"), "bone"), (("paed", "pedia", "child", "neonat"), "child"),
    (("eye", "ophthal"), "eye"), (("neuro", "brain", "psych"), "brain"), (("gyn", "obst", "women", "maternity"), "women"),
    (("dent", "tooth"), "tooth"), (("lab", "patho"), "lab"), (("radio", "imaging", "x-ray", "scan"), "scan"),
    (("emerg", "casualty", "trauma"), "emergency"), (("pharm",), "pill"), (("surg",), "surgery")]


def icon_for(name):
    n = (name or "").lower()
    for words, icon in ICONS:
        if any(w in n for w in words):
            return icon
    return "cross"


def lines(text):
    return [x.strip() for x in (text or "").splitlines() if x.strip()]


def faq_pairs(text):
    """'Question? | Answer' per line -> [(q, a)]"""
    out = []
    for ln in lines(text):
        if "|" in ln:
            q, a = ln.split("|", 1)
            if q.strip() and a.strip():
                out.append((q.strip(), a.strip()))
    return out


def timetable(text):
    """'Mon - Fri | 9am - 5pm' (or 'Mon - Sat: 8am to 8pm') per line -> [(days, time)] for a timing table."""
    out = []
    for ln in lines(text):
        if "|" in ln:
            a, b = ln.split("|", 1)
        elif ": " in ln:
            a, b = ln.split(": ", 1)
        else:
            a, b = ln, ""
        out.append((a.strip(), b.strip()))
    return out


def safe_link(v):
    v = (v or "").strip()
    if (v.startswith("/") and not v.startswith("//")) or v.startswith("https://") or v.startswith("tel:"):
        return v
    return url_for("site.book")


def promotions(where):
    today = date.today()
    q = Promotion.query.filter(Promotion.active.is_(True), Promotion.placement.in_([where, "Both"]),
                               or_(Promotion.starts_on.is_(None), Promotion.starts_on <= today),
                               or_(Promotion.ends_on.is_(None), Promotion.ends_on >= today))
    return q.order_by(Promotion.sort, Promotion.id).all()


def _centres():
    return [c for c in Centre.query.filter_by(active=True).order_by(Centre.name).all()
            if any(d.active and d.show_on_website for d in c.departments)]


def _https(v):
    return v if (v or "").startswith("https://") else ""


def _site():
    get = Setting.get
    return {"phone": get("hospital_phone"), "email": get("hospital_email"), "address": get("hospital_address"),
            "hours": get("hospital_open_hours") or "Mon - Sat: 8:00am to 8:00pm\nEmergency: 24 x 7",
            "whatsapp": re.sub(r"\D", "", get("whatsapp_number") or get("hospital_phone") or ""),
            "emergency": get("emergency_number") or get("hospital_phone"),
            "map_link": _https(get("map_link")),
            "hero_title": pick(get("site_hero_title") or t("Caring for every family, every day."), get("site_hero_title_ur")),
            "hero_text": pick(get("site_hero_text") or t("Expert doctors, modern care and one connected hospital, close to your home."),
                              get("site_hero_text_ur")),
            "about": pick(get("site_about"), get("site_about_ur")),
            "accreditations": lines(get("accreditations")),
            "social": [(label, _https(get(k))) for k, label in SOCIAL if _https(get(k))],
            "picture": get("site_picture") or "photos",
            "portal": get("portal_enabled") == "1",
            "ambulance": re.sub(r"[^\d+]", "", get("ambulance_number") or ""),
            "home": home_kinds(),
            "home_area": get("home_area"),
            "honeycomb": [stock(x) for x in HONEYCOMB if stock(x)]}


def home_kinds():
    """The home services switched on in Settings, as [(code, label)]."""
    on = set((Setting.get("home_services") or "").split(","))
    return [(k, label) for k, label in HOME_KINDS if k in on]


PHOTO_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "img", "photos")


def _uploaded(folder, ident):
    from .printing import branding_dir
    for ext in ("png", "jpg", "webp"):
        p = os.path.join(branding_dir(), folder, f"{ident}.{ext}")
        if os.path.exists(p):
            return p
    return None


def dept_photo(d):
    """URL of the specialty picture: uploaded one first, then the bundled free photo for its code, else None."""
    if d is None:
        return None
    if _uploaded("departments", d.id):
        return url_for("site.dept_photo_file", did=d.id)
    if d.code and os.path.exists(os.path.join(PHOTO_DIR, f"{d.code}.jpg")):
        return url_for("static", filename=f"img/photos/{d.code}.jpg")
    return None


def stock(name):
    return url_for("static", filename=f"img/photos/{name}.jpg") if os.path.exists(os.path.join(PHOTO_DIR, f"{name}.jpg")) else None


@bp.route("/specialty-photo/<int:did>")
def dept_photo_file(did):
    p = _uploaded("departments", did)
    if not p:
        abort(404)
    resp = send_file(p, max_age=300)
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


HONEYCOMB = ["CARDIO", "NEURO", "EYE", "NEPHRO", "ORTHO", "OBGYN", "GASTRO"]  # banner tiles (no doctors or surgeons)


@bp.app_context_processor
def site_globals():
    return {"t": t, "pick": pick, "lang": lang, "icon_for": icon_for, "lines": lines, "doctor_has_photo": doctor_has_photo,
            "dept_photo": dept_photo, "stock": stock, "timetable": timetable, "safe_link": safe_link}


def _public_doctors(dept_id=None, language=None):
    q = User.query.filter_by(role="doctor", active=True, show_on_website=True)
    if dept_id:
        q = q.filter_by(department_id=dept_id)
    if language:
        q = q.filter(User.languages.ilike(f"%{language}%"))
    return q.order_by(User.is_head.desc(), User.name).all()


def _depts():
    return Department.query.filter_by(active=True, show_on_website=True).order_by(Department.name).all()


def _packages():
    pk = HealthPackage.query.filter_by(active=True).order_by(HealthPackage.category, HealthPackage.price).all()
    return sorted(pk, key=lambda k: (k.category or "General") != "General")  # General first, rest A-Z


def render(template, **ctx):
    from .printing import image_path
    return render_template(template, s=_site(), depts_nav=_depts(), centres_nav=_centres(), has_logo=image_path("logo") is not None,
                           has_hero=image_path("hero") is not None, **ctx)


# --------------------------------------------------------------------------- doctor photos (only with consent)
def doctor_photo_path(uid):
    from .printing import branding_dir
    for ext in ("png", "jpg", "webp"):
        p = os.path.join(branding_dir(), "doctors", f"{uid}.{ext}")
        if os.path.exists(p):
            return p
    return None


def doctor_has_photo(d):
    return bool(d.photo_consent and doctor_photo_path(d.id))


@bp.route("/doctor-photo/<int:uid>")
def doctor_photo(uid):
    d = db.session.get(User, uid)
    if not d or d.role != "doctor" or not d.active or not d.show_on_website or not doctor_has_photo(d):
        abort(404)
    resp = send_file(doctor_photo_path(uid), max_age=300)
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


# --------------------------------------------------------------------------- pages
@bp.route("/")
def index():
    if db.session.query(User.id).first() is None:
        return redirect(url_for("auth.setup"))
    stats = {"specialties": len(_depts()), "doctors": len(_public_doctors()),
             "beds": Bed.query.filter_by(active=True).count()}
    docs = _public_doctors()
    return render("site/home.html", depts=_depts()[:12], doctors=docs[:8], doctors_all=docs, stats=stats,
                  payers=Payer.query.filter_by(active=True, show_on_website=True).order_by(Payer.name).limit(12).all(),
                  packages=HealthPackage.query.filter_by(active=True).order_by(HealthPackage.price).limit(3).all(),
                  testimonials=Testimonial.query.filter_by(active=True, consent=True).order_by(Testimonial.id.desc()).limit(3).all(),
                  articles=Article.query.filter_by(published=True).order_by(Article.created_at.desc()).limit(3).all(),
                  sources=SOURCES, slides=promotions("Slider"), offers=promotions("Offer")[:3], centres=_centres()[:6])


@bp.route("/lang/<code>")
def set_lang(code):
    session["lang"] = "ur" if code == "ur" else "en"
    nxt = request.args.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("site.index"))


@bp.route("/specialties")
def specialties():
    return render("site/specialties.html", depts=_depts())


@bp.route("/specialties/<int:did>")
def specialty(did):
    d = get_or_404(Department, did)
    if not d.active or not d.show_on_website:
        abort(404)
    return render("site/specialty.html", d=d, doctors=_public_doctors(d.id), services=lines(pick(d.services, d.services_ur)),
                  faqs=faq_pairs(pick(d.faq, d.faq_ur)), sources=SOURCES)


@bp.route("/doctors")
def doctors():
    dept_id = request.args.get("specialty", type=int)
    language = request.args.get("language", "").strip()[:30]
    all_langs = sorted({x.strip().title() for d in _public_doctors() for x in (d.languages or "").split(",") if x.strip()})
    docs = _public_doctors(dept_id, language)
    shown = PAGE_SIZE * max(1, request.args.get("page", 1, type=int))
    return render("site/doctors.html", doctors=docs[:shown], total=len(docs), more=len(docs) > shown, next_page=shown // PAGE_SIZE + 1,
                  depts=_depts(), dept_id=dept_id, language=language, all_langs=all_langs)


PAGE_SIZE = 12


@bp.route("/doctors/<int:uid>")
def doctor(uid):
    d = get_or_404(User, uid)
    if d.role != "doctor" or not d.active or not d.show_on_website:
        abort(404)
    return render("site/doctor.html", d=d, expertise=lines(d.expertise), education=lines(d.education),
                  related=[x for x in _public_doctors(d.department_id) if x.id != d.id][:4] if d.department_id else [])


@bp.route("/packages")
def packages():
    pk = _packages()
    cats = []
    for k in pk:
        if (k.category or "General") not in cats:
            cats.append(k.category or "General")
    return render("site/packages.html", packages=pk, cats=cats)


@bp.route("/packages/compare")
def compare():
    ids = [int(x) for x in request.args.getlist("id") if x.isdigit()][:3]
    packs = [k for k in _packages() if k.id in ids]
    if len(packs) < 2:
        flash(t("Choose 2 or 3 packages to compare."), "error")
        return redirect(url_for("site.packages"))
    rows, seen = [], set()
    for k in packs:
        for ln in lines(k.includes):
            key = ln.lower()
            if key not in seen:
                seen.add(key)
                rows.append(ln)
    has = {k.id: {ln.lower() for ln in lines(k.includes)} for k in packs}
    return render("site/compare.html", packs=packs, rows=rows, has=has)


@bp.route("/centres")
def centres():
    return render("site/centres.html", centres=_centres())


@bp.route("/centres/<int:cid>")
def centre(cid):
    c = get_or_404(Centre, cid)
    depts = [d for d in c.departments if d.active and d.show_on_website]
    if not c.active or not depts:
        abort(404)
    docs = [x for d in depts for x in _public_doctors(d.id)]
    return render("site/centre.html", c=c, depts=depts, doctors=docs)


@bp.route("/offers")
def offers():
    return render("site/offers.html", offers=promotions("Offer"))


@bp.route("/packages/<int:pid>")
def package(pid):
    k = get_or_404(HealthPackage, pid)
    if not k.active:
        abort(404)
    return render("site/package.html", k=k, others=[x for x in _packages() if x.id != k.id and x.category == k.category][:3])


@bp.route("/insurance")
def insurance():
    payers = Payer.query.filter_by(active=True, show_on_website=True).order_by(Payer.type, Payer.name).all()
    groups = {}
    for py in payers:
        groups.setdefault(py.type or "Insurer", []).append(py)
    return render("site/insurance.html", payers=payers, groups=groups)


@bp.route("/insurance/<int:pid>")
def insurer(pid):
    py = get_or_404(Payer, pid)
    if not py.active or not py.show_on_website:
        abort(404)
    return render("site/insurer.html", py=py)


@bp.route("/search")
def search():
    q = request.args.get("q", "").strip()[:60]
    docs, depts, packs = [], [], []
    if len(q) >= 2:
        like = f"%{q}%"
        depts = [d for d in _depts() if any(q.lower() in (x or "").lower() for x in (d.name, d.name_ur, d.services, d.description))]
        docs = User.query.filter(User.role == "doctor", User.active.is_(True), User.show_on_website.is_(True),
                                 or_(User.name.ilike(like), User.qualifications.ilike(like), User.expertise.ilike(like),
                                     User.languages.ilike(like))).order_by(User.name).all()
        packs = [k for k in _packages() if q.lower() in (k.name + " " + (k.includes or "")).lower()]
    return render("site/search.html", q=q, docs=docs, depts=depts, packs=packs)


@bp.route("/health-tips")
def articles():
    return render("site/articles.html", articles=Article.query.filter_by(published=True).order_by(Article.created_at.desc()).all())


@bp.route("/health-tips/<int:aid>")
def article(aid):
    a = get_or_404(Article, aid)
    if not a.published:
        abort(404)
    return render("site/article.html", a=a)


DEFAULT_GUIDE = {
    "visiting": "General wards: 11:00am to 1:00pm and 5:00pm to 7:00pm.\nICU: one visitor at a time, as allowed by the ICU staff.\nChildren under 12 should not visit the wards.",
    "bring": "Photo ID (Aadhaar, PAN, voter ID or passport).\nOld prescriptions, reports and X-rays.\nThe medicines you take now.\nYour insurance card or policy papers, if any.",
    "admission": "The admission desk gives you a file number and bed.\nPlease give the nurse a list of your allergies and medicines.\nDischarge is usually before 12 noon; the doctor gives you a discharge summary and medicines list.",
    "payment": "We accept cash, cards and UPI.\nFor cashless insurance, bring your policy card and ID; the insurance desk will help with pre-authorisation.\nAsk the billing counter for an estimate before planned treatment.",
}


@bp.route("/patient-guide")
def guide():
    get = Setting.get
    sections = [(t("Visiting hours"), pick(get("guide_visiting"), get("guide_visiting_ur")) or t(DEFAULT_GUIDE["visiting"])),
                (t("What to bring"), pick(get("guide_bring"), get("guide_bring_ur")) or t(DEFAULT_GUIDE["bring"])),
                (t("Admission and discharge"), pick(get("guide_admission"), get("guide_admission_ur")) or t(DEFAULT_GUIDE["admission"])),
                (t("Payment and insurance"), pick(get("guide_payment"), get("guide_payment_ur")) or t(DEFAULT_GUIDE["payment"]))]
    return render("site/guide.html", sections=sections)


@bp.route("/about")
def about():
    return render("site/about.html", stats={"specialties": len(_depts()), "doctors": len(_public_doctors()),
                                            "beds": Bed.query.filter_by(active=True).count()},
                  doctors=[d for d in _public_doctors() if d.is_head][:4])


PRIVACY_DEFAULT = """What we collect: when you send a form on this website we keep your name, mobile number, email (if given) and your message.
Why: only to arrange your appointment, reply to your message, handle a referral or consider a job application.
Who sees it: authorised hospital staff only. We do not sell it or share it for marketing.
How long: requests are kept in the hospital system as long as needed for these purposes and as the law requires.
Your rights: you can ask us to see, correct or delete your details by calling or writing to the hospital.
Cookies: this website uses one small cookie to remember your language and keep forms secure. No advertising or tracking cookies.
Medical information on this website is general and is not a substitute for seeing a doctor."""
TERMS_DEFAULT = """This website gives general information about the hospital and its services.
An online booking is a request; it is confirmed only when our reception calls you.
Prices shown are a guide and may change; the bill at the hospital is final.
In an emergency, do not use the website. Call the emergency number or come to the hospital straight away."""


@bp.route("/privacy")
def privacy():
    return render("site/legal.html", title=t("Privacy policy"), text=Setting.get("privacy_text") or PRIVACY_DEFAULT)


@bp.route("/terms")
def terms():
    return render("site/legal.html", title=t("Terms of use"), text=Setting.get("terms_text") or TERMS_DEFAULT)


@bp.route("/sitemap")
def sitemap():
    return render("site/sitemap.html", doctors=_public_doctors(), packages=_packages(), centres=_centres())


# --------------------------------------------------------------------------- forms
def _too_many():
    since = now() - timedelta(hours=1)
    ip = _ip()
    n = sum(m.query.filter(m.ip == ip, m.created_at >= since).count() for m in (AppointmentRequest, Enquiry, Referral, JobApplication, HomeRequest))
    return n >= MAX_FORMS_PER_HOUR


def _valid_mobile(m):
    digits = re.sub(r"\D", "", m or "")
    return 10 <= len(digits) <= 13


def _ip():
    return (request.remote_addr or "")[:45]


@bp.route("/book/slots")
def book_slots():
    """Free times for the booking form. Only times are returned - never who booked them."""
    doc = User.query.filter_by(id=request.args.get("doctor", type=int) or 0, role="doctor", active=True, show_on_website=True).first()
    try:
        d = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        d = None
    if not doc or not d or not has_schedule(doc.id):
        return jsonify(scheduled=False, leave=False, slots=[])
    return jsonify(scheduled=True, leave=bool(leave_on(doc.id, d)), slots=free_slots(doc.id, d, for_website=True))


@bp.route("/book", methods=["GET", "POST"])
def book():
    f = request.form
    if request.method == "POST":
        if f.get("website"):  # honeypot: only bots fill this hidden field
            return redirect(url_for("site.index"))
        try:
            pref = date.fromisoformat(f.get("preferred_date", "")) if f.get("preferred_date") else None
        except ValueError:
            pref = None
        if _too_many():
            flash(t("Too many requests. Please call us instead."), "error")
        elif not f.get("name", "").strip() or not _valid_mobile(f.get("mobile")):
            flash(t("Please fill in your name and a valid mobile number."), "error")
        elif pref and pref < date.today():
            flash(t("Choose a date from today onwards."), "error")
        elif not f.get("consent"):
            flash(t("Please agree to the privacy note."), "error")
        else:
            doc = db.session.get(User, f.get("doctor_id", type=int) or 0)
            dept = db.session.get(Department, f.get("department_id", type=int) or 0)
            pk = db.session.get(HealthPackage, f.get("package_id", type=int) or 0)
            if doc and (doc.role != "doctor" or not doc.active):
                doc = None
            slot = f.get("preferred_time", "") if doc and pref and has_schedule(doc.id) else ""
            if doc and pref and leave_on(doc.id, pref):
                flash(t("The doctor is not available on this day. Please choose another date."), "error")
            elif slot and slot not in free_slots(doc.id, pref, for_website=True):
                flash(t("That time was just taken. Please choose another time."), "error")
            else:
                db.session.add(AppointmentRequest(name=f["name"].strip()[:120], mobile=f["mobile"].strip()[:20], email=f.get("email", "").strip()[:120],
                                                  preferred_date=pref, preferred_time=slot,
                                                  department_id=dept.id if dept else (doc.department_id if doc else None),
                                                  doctor_id=doc.id if doc else None, message=f.get("message", "").strip()[:500],
                                                  source=f.get("source") if f.get("source") in SOURCES else "",
                                                  package_id=pk.id if pk and pk.active else None, ip=_ip()))
                db.session.commit()
                if slot:
                    flash(t("Thank you. We are holding this time for you. Our reception will call you to confirm.") + f" {pref:%d-%m-%Y} {slot}", "ok")
                else:
                    flash(t("Thank you. Your request has been received. Our reception will call you soon."), "ok")
                return redirect(url_for("site.book"))
    return render("site/book.html", f=f, depts=_depts(), doctors=_public_doctors(), packs=_packages(), sources=SOURCES,
                  sel_doc=request.args.get("doctor", type=int) or f.get("doctor_id", type=int),
                  sel_dept=request.args.get("specialty", type=int) or f.get("department_id", type=int),
                  sel_pack=request.args.get("package", type=int) or f.get("package_id", type=int), today=date.today())


@bp.route("/contact", methods=["GET", "POST"])
def contact():
    f = request.form
    if request.method == "POST":
        if f.get("website"):
            return redirect(url_for("site.index"))
        if _too_many():
            flash(t("Too many requests. Please call us instead."), "error")
        elif not f.get("name", "").strip() or not _valid_mobile(f.get("mobile")) or len(f.get("message", "").strip()) < 3:
            flash(t("Please fill in your name and a valid mobile number."), "error")
        else:
            db.session.add(Enquiry(name=f["name"].strip()[:120], mobile=f["mobile"].strip()[:20], message=f["message"].strip()[:1000], ip=_ip()))
            db.session.commit()
            flash(t("Thank you. We will get back to you soon."), "ok")
            return redirect(url_for("site.contact"))
    return render("site/contact.html", f=f)


@bp.route("/refer", methods=["GET", "POST"])
def refer():
    f = request.form
    if request.method == "POST":
        if f.get("website"):
            return redirect(url_for("site.index"))
        if _too_many():
            flash(t("Too many requests. Please call us instead."), "error")
        elif not f.get("doctor_name", "").strip() or not _valid_mobile(f.get("doctor_mobile")) \
                or not f.get("patient_name", "").strip() or not _valid_mobile(f.get("patient_mobile")):
            flash(t("Please fill in both names and valid mobile numbers."), "error")
        elif not f.get("consent"):
            flash(t("Please confirm the patient agreed to be referred."), "error")
        else:
            dept = db.session.get(Department, f.get("department_id", type=int) or 0)
            db.session.add(Referral(doctor_name=f["doctor_name"].strip()[:120], doctor_mobile=f["doctor_mobile"].strip()[:20],
                                    doctor_email=f.get("doctor_email", "").strip()[:120], facility=f.get("facility", "").strip()[:150],
                                    patient_name=f["patient_name"].strip()[:120], patient_mobile=f["patient_mobile"].strip()[:20],
                                    timeframe=f.get("timeframe") if f.get("timeframe") in TIMEFRAMES else "Routine",
                                    department_id=dept.id if dept else None, reason=f.get("reason", "").strip()[:1000], ip=_ip()))
            db.session.commit()
            flash(t("Thank you. The referral has been received. We will contact the patient."), "ok")
            return redirect(url_for("site.refer"))
    return render("site/refer.html", f=f, depts=_depts(), timeframes=TIMEFRAMES)


@bp.route("/home-services", methods=["GET", "POST"])
def home_services():
    kinds = home_kinds()
    if not kinds:
        abort(404)
    f = request.form
    if request.method == "POST":
        if f.get("website"):
            return redirect(url_for("site.index"))
        try:
            pref = date.fromisoformat(f.get("preferred_date", "")) if f.get("preferred_date") else None
        except ValueError:
            pref = None
        if _too_many():
            flash(t("Too many requests. Please call us instead."), "error")
        elif f.get("kind") not in dict(kinds):
            flash(t("Choose the service you need."), "error")
        elif not f.get("name", "").strip() or not _valid_mobile(f.get("mobile")) or len(f.get("address", "").strip()) < 8:
            flash(t("Please fill in your name, a valid mobile number and your full address."), "error")
        elif pref and pref < date.today():
            flash(t("Choose a date from today onwards."), "error")
        elif not f.get("consent"):
            flash(t("Please agree to the privacy note."), "error")
        else:
            db.session.add(HomeRequest(kind=f["kind"], name=f["name"].strip()[:120], mobile=f["mobile"].strip()[:20],
                                       address=f["address"].strip()[:300], pincode=re.sub(r"\D", "", f.get("pincode", ""))[:6],
                                       preferred_date=pref, preferred_time=f.get("preferred_time") if f.get("preferred_time") in HOME_TIMES else "",
                                       details=f.get("details", "").strip()[:1000], uhid=f.get("uhid", "").strip().upper()[:20], ip=_ip()))
            db.session.commit()
            flash(t("Thank you. Your request has been received. Our team will call you to confirm the visit and the charges."), "ok")
            return redirect(url_for("site.home_services"))
    return render("site/home_services.html", f=f, kinds=kinds, times=HOME_TIMES, today=date.today(),
                  sel=request.args.get("service") or f.get("kind"))


@bp.route("/careers", methods=["GET", "POST"])
def careers():
    f = request.form
    openings = JobOpening.query.filter_by(active=True).order_by(JobOpening.title).all()
    if request.method == "POST":
        if f.get("website"):
            return redirect(url_for("site.index"))
        op = db.session.get(JobOpening, f.get("opening_id", type=int) or 0)
        if _too_many():
            flash(t("Too many requests. Please call us instead."), "error")
        elif not f.get("name", "").strip() or not _valid_mobile(f.get("mobile")):
            flash(t("Please fill in your name and a valid mobile number."), "error")
        elif not f.get("consent"):
            flash(t("Please agree to the privacy note."), "error")
        else:
            db.session.add(JobApplication(opening_id=op.id if op and op.active else None, name=f["name"].strip()[:120],
                                          mobile=f["mobile"].strip()[:20], email=f.get("email", "").strip()[:120],
                                          qualification=f.get("qualification", "").strip()[:200],
                                          experience_years=max(0, min(60, f.get("experience_years", type=int) or 0)),
                                          message=f.get("message", "").strip()[:1000], ip=_ip()))
            db.session.commit()
            flash(t("Thank you for applying. Our HR team will contact you if your profile matches."), "ok")
            return redirect(url_for("site.careers"))
    return render("site/careers.html", f=f, openings=openings, sel=request.args.get("job", type=int))


# --------------------------------------------------------------------------- reception inbox
@inbox.route("/")
@roles_required("reception")
def requests():
    return render_template("inbox.html",
                           reqs=AppointmentRequest.query.filter_by(status="new").order_by(AppointmentRequest.id).all(),
                           done=AppointmentRequest.query.filter(AppointmentRequest.status != "new").order_by(AppointmentRequest.id.desc()).limit(30).all(),
                           enquiries=Enquiry.query.order_by(Enquiry.status, Enquiry.id.desc()).limit(50).all(),
                           referrals=Referral.query.order_by(Referral.status, Referral.id.desc()).limit(50).all(),
                           home=HomeRequest.query.order_by(HomeRequest.status, HomeRequest.id.desc()).limit(50).all(),
                           home_labels=dict(HOME_KINDS),
                           applications=JobApplication.query.order_by(JobApplication.status, JobApplication.id.desc()).limit(50).all(),
                           doctors=User.query.filter_by(role="doctor", active=True).order_by(User.name).all(), today=date.today())


@inbox.route("/<int:rid>/book", methods=["POST"])
@roles_required("reception")
def confirm(rid):
    r = get_or_404(AppointmentRequest, rid)
    f = request.form
    if r.status != "new":
        flash("This request was already handled.", "error")
        return redirect(url_for("inbox.requests"))
    doc = User.query.filter_by(id=f.get("doctor_id", type=int), role="doctor", active=True).first()
    try:
        d = date.fromisoformat(f.get("date", ""))
    except ValueError:
        d = None
    tm = f.get("time", "")
    if not doc or not d or len(tm) != 5 or d < date.today():
        flash("Choose the doctor, a date from today and a time.", "error")
        return redirect(url_for("inbox.requests"))
    if leave_on(doc.id, d):
        flash(f"{doc.name} is on leave on {d:%d %b}. Choose another date or doctor.", "error")
        return redirect(url_for("inbox.requests"))
    if Appointment.query.filter(Appointment.doctor_id == doc.id, Appointment.date == d, Appointment.time == tm,
                                Appointment.status != "cancelled").first():
        flash("That doctor already has an appointment at this time.", "error")
        return redirect(url_for("inbox.requests"))
    digits = re.sub(r"\D", "", r.mobile)[-10:]
    p = Patient.query.filter(Patient.phone.like(f"%{digits}"), Patient.name.ilike(r.name)).first()
    if p is None:  # the person agreed to the privacy note on the website form
        p = Patient(name=r.name, phone=r.mobile, consent_given=True, created_by=g.user.id)
        db.session.add(p)
        db.session.flush()
        p.uhid = f"UH{p.id:07d}"
    why = "Online request" + (f" ({r.package.name})" if r.package else "") + (": " + r.message if r.message else "")
    a = Appointment(patient_id=p.id, doctor_id=doc.id, date=d, time=tm, reason=why[:255])
    db.session.add(a)
    db.session.flush()
    r.status, r.handled_by, r.handled_at, r.appointment_id = "booked", g.user.id, now(), a.id
    audit("book online request", "appointment", a.id, f"request {r.id}")
    from ..messaging import confirm_appointment
    confirm_appointment(a)
    db.session.commit()
    flash(f"Booked {p.name} ({p.uhid}) with {doc.name} on {d:%d %b} at {tm}. Call or WhatsApp {r.mobile} to confirm.", "ok")
    return redirect(url_for("inbox.requests"))


@inbox.route("/<int:rid>/reject", methods=["POST"])
@roles_required("reception")
def reject(rid):
    r = get_or_404(AppointmentRequest, rid)
    note = request.form.get("note", "").strip()
    if r.status == "new":
        if not note:
            flash("Write the reason (e.g. duplicate, wrong number).", "error")
            return redirect(url_for("inbox.requests"))
        r.status, r.note, r.handled_by, r.handled_at = "rejected", note[:255], g.user.id, now()
        audit("reject online request", "request", r.id, note[:100])
        db.session.commit()
    return redirect(url_for("inbox.requests"))


@inbox.route("/<kind>/<int:eid>/done", methods=["POST"])
@roles_required("reception")
def mark_done(kind, eid):
    model = {"enquiry": Enquiry, "referral": Referral, "application": JobApplication, "home": HomeRequest}.get(kind)
    if model is None:
        abort(404)
    e = get_or_404(model, eid)
    e.status, e.handled_by = "done", g.user.id
    audit(f"{kind} done", kind, e.id)
    db.session.commit()
    return redirect(url_for("inbox.requests"))
