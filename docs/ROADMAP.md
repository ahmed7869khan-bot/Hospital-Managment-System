# Roadmap (agreed 2 Dec 2026)

Status of what is built: see README.md (Phases 1-4 and clinical decision support done; 191 checks in tests/test_system.py).
Brand name: **Hospital Management System** (do not use any other company's name, e.g. "MedEthical").

## DONE: public hospital website (built 2 Dec 2026, migration 2a93da3f2f41, test section 14)

Hospital: **CMC Hospital** (address/phone in Settings). Inspired by the *structure* of a hospital services site
(cmcdubai.ae/all-services) - do NOT copy that hospital's text, logo or photos, and do not suggest any connection to it.
Decisions: connected to this app; languages **English + Urdu** (Urdu right-to-left); pages below. Est. ~6 h.

| Part | Details |
|---|---|
| Public layout | `hms/views/site.py` blueprint at `/` (staff app moves under `/staff` or keep `/login`); top bar (address, hours, emergency no., EN/اردو switch), nav, sticky mobile bar (Home, Doctors, Book, WhatsApp, Call), footer; uses current theme colours |
| Home + Specialties | hero (login_picture / uploaded photo), quick tiles (Find doctor, Book, WhatsApp, Emergency 24x7), specialties grid from Departments (+ public description, icon, photo fields), specialty detail page with its doctors |
| Find a doctor + Booking | doctors from users role=doctor with public fields (photo, qualifications, experience, languages, OPD timings, show_on_website); filter by specialty; booking form (name, mobile, date, specialty, doctor, message) -> `AppointmentRequest` table -> Reception "Online requests" page to confirm (finds/creates patient, books Appointment, SMS/WhatsApp link text) or reject |
| Health packages + Insurance | `HealthPackage` (name, price, includes list, who it is for, active) + public page; insurers/TPAs from Payers (show_on_website) |
| Contact + WhatsApp/Call | map embed (admin pastes Google Maps link), hours, enquiry form -> `Enquiry` table shown to reception; floating WhatsApp (wa.me/<number>) and tel: buttons |
| Urdu | translation dictionary for all fixed text (`hms/i18n.py`), `dir="rtl"` + RTL CSS; admin-editable text fields get an Urdu version (e.g. `description_ur`) |
| Admin editing | Settings > Website: on/off, hero text EN/UR, WhatsApp number, emergency number, map link; edit pages for specialty texts, doctor public profiles, packages |
| Safety | public forms: CSRF, rate limit per IP, honeypot field, length limits; no patient data shown publicly; doctor photos only with consent |

## Next, in this order

| # | Feature | AI assistant part | Est. |
|---|---|---|---|
| 1 | DONE 2 Dec 2026 - Lab workflow: order -> approved -> sample -> result -> finalised (pathologist sign-off); reports print only when finalised | AI explains abnormal results for the doctor | 1 h |
| 2 | DONE 2 Dec 2026 - Billing: finalise, refund, cancel with reason + approval; credit notes; audit | AI checks a bill before finalising for likely missed charges (e.g. tests done but not billed) | 1 h |
| 3 | DONE 2 Dec 2026 - Coded diagnoses: ICD-10 / ICD-11 master (import list), search on visit screen, codes on prescription/discharge/claims | AI suggests the code from free-text diagnosis | 1.5 h |
| 4 | DONE 2 Dec 2026 - Operation theatre: theatres master, OT booking (surgeon, anaesthetist, priority elective/emergency, theatre, time), WHO surgical safety checklist, OT notes, OT charges to bill, OT schedule board | AI drafts the operation note from the surgeon's points | 2.5 h |
| 5 | DONE 2 Dec 2026 - Phase 5: insurance/TPA rate cards, pre-authorisation, package billing, claim documents | AI pre-checks a claim for missing documents and rejection risks before submission; drafts the pre-auth justification | 2 h |
| 6 | DONE 2 Dec 2026 - Permission matrix: admin-editable role x module (view/edit/approve), custom roles, change history | - | 1.5 h |
| 7 | DONE 2 Dec 2026 - Multi-hospital: platform admin, one database per hospital, modules enabled per hospital, per-hospital branding | - | 3-4 h |
| 8 | ABDM: M1 ABHA create/verify/link (Aadhaar OTP / mobile), M2 HIP care contexts + consent-based sharing, M3 HIU consent requests + retrieval, FHIR R4 bundles, encryption, async gateway callbacks | AI summarises records received from other hospitals for the doctor | 8-10 h |
| 10 | DONE 2 Dec 2026 - AI summaries (deferred earlier): AI drafts discharge summary and nursing shift handover from the chart, for the doctor/nurse to edit and sign | (this is the AI feature) | 1 h |
| 9 | DONE 2 Dec 2026 - Phase 6: go-live kit (HTTPS with Caddy, restore drill, user guide per role) | - | 1-1.5 h |

## Waiting on the hospital
- ABDM sandbox registration at sandbox.abdm.gov.in (client ID + secret) - needed to test item 8.
- ANTHROPIC_API_KEY in .env + Settings > AI switched on - needed to use the AI parts for real.
- ICD code list the hospital is licensed to use (WHO ICD-10 / ICD-11).

## Rules carried forward
- Every phase: back up the DB, add a migration (tested up/down + `db check`), extend tests/test_system.py, screenshot-check new screens, update README.
- AI only suggests; the doctor always decides. Send de-identified data only. Model: claude-opus-5-5 with fallbacks "default".
