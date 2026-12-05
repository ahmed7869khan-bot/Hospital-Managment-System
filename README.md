# Hospital Management System

One connected system for the whole hospital: registration, appointments, OPD, doctor's visit screen,
lab and radiology, pharmacy, automatic billing, insurance claims, beds and admissions, a management
dashboard, users and roles, master data, Excel import, audit log and backups.

Runs on a server inside the hospital. Staff use it in a web browser on any hospital computer.

## Status

| Phase | What | Status |
| --- | --- | --- |
| 1 | Production foundation: real database, migrations, setup, Excel import, security, backups | **Done** |
| 2 | Printing and PDFs (bills, receipts, prescriptions, lab reports, discharge summaries, token slips) | **Done** |
| 3 | Full IPD and nursing (ward view, inpatient chart, medicine orders, medication chart, vitals chart, nursing notes, bed transfers) | **Done** |
| 3b | Clinical decision support: disease protocols, NEWS2 alerts, drug interaction/duplicate checks, AI clinical assistant (Claude) | **Done** |
| 4 | Pharmacy purchase and inventory: batches + expiry (earliest-expiry-first dispensing, expired stock blocked), purchase orders, goods receipt, stock adjustments, movement history, GST pharmacy invoice | **Done** |
| W | Public hospital website (English + Urdu): home, specialties, find a doctor, online booking, health packages, insurance partners, contact, WhatsApp/call buttons; reception "Online requests" inbox | **Done** |
| 5 | Insurance/TPA: rate cards, packages, pre-authorisation (AI justification), claim documents, claim tracking and settlement, AI claim pre-check | **Done** |
| 6 | Go-live kit: go-live checklist page, restore drill, HTTPS (Caddy) files, scheduled tasks, in-app help per role | **Done** |

## Try it on this computer

```
python -m pip install -r requirements.txt
python manage.py db upgrade
python run_server.py
```

Open http://127.0.0.1:8000 for the public website; staff log in at http://127.0.0.1:8000/login. The first-time setup page asks for the hospital name and creates the admin.
Or double-click `start.bat`, which does all three.

To practise with fictional data, use a **separate copy** of the folder and run
`python manage.py load-training-data` (staff password `Training2026`). Never run it on the live database.

## Several hospitals (multi-hospital platform)

Off by default - a single hospital works exactly as before. To switch it on (on the server):
```
python manage.py platform-init --code cmc --name "CMC Hospital"   # this database becomes the default hospital; nothing is moved
python manage.py platform-admin                                    # the group administrator for the console
```
Restart `run_server.py`. Then:
- **/platform** - console (its own login): add hospitals (each gets its own database, folders, staff accounts, logo, theme,
  backups and claim documents under `platform/hospitals/<code>/`), web addresses, switch modules on / off per hospital
  (website, inpatient, OT, lab, pharmacy, insurance, AI, protocols), deactivate a hospital, back up, restore drill.
- Each hospital opens at **/h/&lt;code&gt;/** or at its own address (e.g. `hms.city.local`); the default hospital also at **/**.
- `python manage.py platform-backup` backs up every hospital (schedule it daily instead of `backup`).

## Before go-live

Admin menu > **Go-live checklist** (automatic checks + restore drill) and **docs/GO_LIVE.md** (HTTPS with Caddy, backups to a
second disk, scheduled tasks `deploy/schedule_tasks.ps1`, real restore steps, first-patient checklist). Staff: **Help** in the menu.
`python manage.py restore-drill` restores the newest backup into a temporary copy and proves it works.

## Install at the hospital

See [docs/INSTALL.md](docs/INSTALL.md).

## Roles

| Role | Sees |
| --- | --- |
| admin | everything, plus users, master data, Excel import, settings, backup |
| management | dashboard, beds, billing, audit log |
| reception | patients, appointments and check-in, admissions, billing |
| doctor | OPD queue, visit screen, ward and inpatient chart (medicine orders), ward rounds, discharge summary, lab results |
| nurse | ward (medication chart, vitals, nursing notes, transfers), OPD queue (vitals), bed board |
| lab | lab and radiology worklist |
| pharmacy | dispensing and stock |
| billing | bills, payments, service charges, insurance claims |

## Security built in

Passwords hashed, 10+ characters with letters and numbers; first-login password change; lockout after 5
wrong attempts; automatic logout after 30 minutes idle; CSRF protection on every form; role checks on every
page; patient records not cached by the browser; every action and every record opened is in the audit log;
users are deactivated, never deleted.

## For developers

- Code: `hms/` (Flask app factory, SQLAlchemy models, one blueprint per department in `hms/views/`).
- Database changes: edit `hms/models.py`, then `python manage.py db migrate -m "what changed"` and
  `python manage.py db upgrade`. Commit the new file in `migrations/versions/`.
- Tests: `python tests/test_system.py` (702 checks, temporary database; `python tests/test_platform.py` - 36 multi-hospital checks).
- Settings: environment variables or `.env` (see `.env.example`).

The earlier click-through demo is kept in `legacy_demo/` for reference only.


## Public website

- Pages: Home, Specialties (from Departments), Find a doctor (from doctor accounts), Book appointment, Health packages, Insurance (from Payers), Contact, Search. EN / اردو switch at the top (Urdu is right-to-left).
- What to fill in: **Settings** (WhatsApp number, emergency number, Google Maps link, home page title/text in English and Urdu, theme, photo);
  **Master data > Departments** (website description + Urdu name/description, Show on website);
  **Users > a doctor** (qualifications, experience, OPD timings, about, Show on website); **Master data > Health packages**; **Master data > Insurers** (Show on website).
- Online bookings and contact messages arrive in **Online requests** (reception). Reception calls the person, then Book (creates the patient and appointment) or Reject with a reason.
- Spam protection: CSRF token, hidden bot field, max 5 forms per hour per computer, length limits. No patient data is ever shown publicly.
- Have an Urdu-speaking staff member check the Urdu text (`hms/i18n.py`) before launch.
- More pages: About, Patient guide, Health tips (Master data > Health tips; publish after a doctor reviews), Careers (Master data > Job openings),
  Refer a patient (for outside doctors), package and insurer detail pages, Privacy policy, Terms, Sitemap; specialties menu in the header.
- Specialty pages show treatments, OPD timings and FAQs (Master data > Departments). Doctor profiles show languages, expertise, education,
  head-of-department badge and a photo (only after ticking the doctor's written permission). Testimonials only with the patient's written permission.
- Banner slider and offers: Master data > Banner slides and offers (dates make them appear/disappear on their own).
  Centres of excellence: Master data > Centres, then pick the centre on each Department. Packages can be compared side by side.
  Timing tables: write OPD timings one per line as `Mon - Fri | 9am - 5pm`. Doctors list shows 12 at a time with "Load more".
- Photos: free Unsplash photos in `hms/static/img/photos/` (sources in CREDITS.md); upload your own on each Department.
- Starter content: `python manage.py load-website-starter` adds 22 specialties, 10 health packages (SAMPLE prices - change them),
  27 insurers/TPAs/government schemes (HIDDEN until you tick the ones you are empanelled with) and 4 draft health tips. It never overwrites your text.

## AI drafts for documentation

- **Discharge summary**: "AI: draft the summary from the chart" (doctor) fills the form from the de-identified chart -
  diagnoses and codes, round notes, vitals and results trends, operations, active medicines. Missing facts appear as
  [please add: ...]. Nothing is saved until the doctor checks and saves; saved summaries started from a draft are marked.
- **Nursing shift handover (SBAR)**: on the inpatient chart, "AI: draft shift handover" for the last 8 / 12 / 24 hours
  (vitals, NEWS2, doses given / held / due, results, notes). The nurse checks it and saves it as the shift note (marked).

## Permissions

- **Permissions** (admin): role x module matrix - Default (built-in rule) / No access / View / Edit / Approve.
  View opens pages, Edit also saves, Approve also covers bill approvals and lab sign-off. The menu follows the matrix.
- **Custom roles** built on a standard role (e.g. OT nurse based on Nurse); assign in Users > edit. The user keeps the
  standard role's screens; the custom role's cells override, and Default cells fall back to the standard role.
- Administration (users, settings, master data) stays admin-only. Every change is kept in the change history and audit log.

## Insurance / TPA desk (Insurance claims)

- Master data: **Insurer rate cards** (agreed price per service / test) and **Insurer packages** (fixed price, expected stay).
- On a bill, **Open insurance desk**: insurer + policy / member ID; re-price at the rate card (new charges use it automatically);
  apply a package (tick the covered charges; the rest stays payable); **pre-authorisation** (Initial / Enhancement / Final) with
  status, approved amount, insurer queries, and an **AI-drafted medical justification** from the record (a doctor checks it);
  **claim documents** (PDF / JPEG / PNG up to 10 MB, kept in instance/claim_docs, never public).
- **Checks before submitting**: missing policy no., bill not final, no approved pre-auth, bill above approved amount, missing
  required documents, no ICD code, stay longer than the package; plus an **AI pre-check** for rejection risks and items insurers
  usually do not pay. Blocking problems must be fixed before the claim can be submitted.
- Claim: Submitted -> Query raised / Approved / Partially approved / Rejected -> **Settled** (recorded as an Insurance payment
  with the UTR; deductions stay as the patient's balance). The claims list shows amounts and age.

## Operation theatre

- Master data > Operation theatres; tariff services for the surgery and anaesthesia charges.
- **Book** (doctor; admitted patients only - admit day-care cases): theatre, time, duration, surgeon, assistant, anaesthetist,
  anaesthesia, priority, consent. Theatre and surgeon clashes are refused; an Emergency can override with a written reason.
- **OT board**: the day's list per theatre with checklist progress. **WHO surgical safety checklist**: Sign in (needs consent)
  -> Time out -> Sign out, every item ticked; surgery cannot start before Time out or finish before Sign out.
- **Operation note** by the surgeon; **AI draft** from the surgeon's own points (de-identified; nothing saved until the surgeon
  checks and saves). Printable operation note with the checklist record. Charges go to the admission bill when completed.

## Family updates (family tracker)

- Settings > Family updates: switch on, set the visiting hours, and edit the English and Urdu texts if needed. Off by default.
- On the inpatient chart, **Family updates**: add an attendant (name, 10-digit mobile, relation, language, who gave consent and
  their name, ticked). Each attendant gets a welcome text and a private timeline link. Remove an attendant to stop their texts and link.
- Status changes queue one text per attendant through the Outbox: admitted, shifted to theatre (sign in), surgery started and
  completed, back to ward (button on a completed surgery), bed transfer, discharge started (first save of the discharge summary),
  ready to go home (inpatient bill final).
- Texts and the link show only the time, status, ward and bed or theatre, visiting hours and the hospital name and phone.
  They never show the diagnosis, procedure, reason, notes, results, medicines or bill amounts.
- **Public web address for family links** (Settings > Family updates): write the https address families open from outside the hospital
  (e.g. https://hms.yourhospital.in). Every family link then uses it, even when staff opened the HMS by a local address. Leave it
  empty only if staff always open the HMS through its public address.
- **SMS (DLT):** register each family text with the SMS operator and write its DLT template ID beside it in Settings. A text without
  an ID is not sent by SMS (the operator would refuse it); it waits in the Outbox for WhatsApp, with the reason shown.
- The link works while the patient is admitted and for 24 hours after discharge. Each family member's link may be opened 60 times an hour; an address that tries 30 wrong or expired links in an hour is blocked for the hour.

## Diagnosis codes (ICD-10)

- Doctors search and add ICD-10 codes on the visit screen and the discharge summary (first code = primary; can be changed).
  Codes print on the prescription, the discharge summary and the bill (when an insurer / TPA is set).
- **AI: suggest codes** from the diagnosis the doctor wrote (de-identified). Only codes in your list can be added.
- Code list: Master data > ICD-10 > **Import** your licensed list (CSV / Excel: code, title, chapter), or
  `python manage.py import-icd file.csv`. A sample of ~110 common codes is loaded (`load-icd-sample`); verify it.

## Billing controls

- **Finalise** a bill when the patient is done (inpatients after discharge). The print says Final bill; before that it is Provisional / Interim.
- Bills are never edited. **Cancel a line, discount, refund or cancel the whole bill** = a request with a reason by the billing desk,
  approved or rejected by a manager in **Bill approvals** (nobody can approve their own request). Approved reductions add a
  negative line; on a finalised bill they get a **credit note** (CN/...). Refunds are numbered **refund vouchers** (RFND/...).
  Medicines are not cancelled at the billing desk (needs a pharmacy return). A new charge on a final bill re-opens it.
- **Check for missed charges**: automatic check (tests, consultation, medicines, bed days done but not billed) plus an optional
  **AI review** of doctors' and nurses' notes against your service list (de-identified; only services from your list; staff confirm each one).

## Lab workflow

Order -> **sample collected** (sample number to write on the tube; a bad sample can be rejected with a reason and re-collected)
-> **result entered** by the technician (High/Low flagged automatically from the normal range; critical values alert doctors at once)
-> **signed off** by a pathologist / radiologist (Users > edit > "Can sign off lab reports"; admin can always sign).
Only signed-off reports print, with the sample number, the technician and the signatory's name and registration number.
After sign-off a result can only be **amended** by a signatory with a reason; the old value is kept and the print says AMENDED.
Doctors can ask the **AI to explain an abnormal result** (de-identified: test, result, age, sex, diagnosis, other recent results).

## Clinical decision support

- **Disease protocols** (menu: Disease protocols): doctors write a plan per disease; only the admin can approve it; any edit sends it back to draft. Approved protocols appear when a diagnosis matches. Starter drafts: `python manage.py load-protocol-drafts`.
- **Safety checks**: every prescription and inpatient order is checked for allergy, duplicate medicine and listed interactions (Master data > Drug interactions; starter list: `python manage.py load-interaction-starter`).
- **Alerts** (menu: Alerts): NEWS2 early-warning score from vitals, critical lab results until a doctor acknowledges them, overdue doses, missing vitals.
- **AI clinical assistant**: set `ANTHROPIC_API_KEY` in `.env`, then Admin > Settings > AI: record who approved it and switch it on. Doctors press *Ask AI* on a visit or inpatient chart. Only de-identified data is sent (no name, UHID, phone, address, ABHA). Model: Claude Opus 5.5, fixed JSON answer format, safety fallback on. Nothing is ordered unless the doctor ticks it; every question and answer is stored (table `ai_consults`). Limit: 20 questions per doctor per hour.
