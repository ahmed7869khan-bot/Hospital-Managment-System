"""Starter clinical content. Everything here is a DRAFT for the hospital's own doctors and pharmacist to
review: protocols stay unusable until the admin approves them, and interactions can be edited or switched off."""
from .extensions import db
from .models import DrugInteraction, Item, LabTest, Protocol, ProtocolItem


def _test(*words):
    for w in words:
        t = LabTest.query.filter(LabTest.active.is_(True), (LabTest.code.ilike(w)) | (LabTest.name.ilike(f"%{w}%"))).first()
        if t:
            return t
    return None


def _item(generic):
    return Item.query.filter(Item.active.is_(True), Item.generic.ilike(f"%{generic}%")).first()


DRAFTS = [
    {"code": "DRAFT-DENGUE", "name": "Dengue fever, adult (DRAFT - review before use)", "keywords": "dengue, dhf, dss", "setting": "Both",
     "guidance": "Supportive care. Avoid NSAIDs, aspirin and IM injections.\n"
                 "Daily CBC (platelets, haematocrit) while febrile and for 2 days after fever settles.\n"
                 "Oral fluids 2.5-3 L/day if tolerated; record intake and output.\n"
                 "WARNING SIGNS - admit / escalate: abdominal pain, persistent vomiting, bleeding, lethargy or restlessness, "
                 "fluid accumulation, rising haematocrit with rapid fall in platelets.\n"
                 "Follow the national NVBDCP dengue guidelines and your physicians' fluid protocol.",
     "tests": [("CBC", "blood count"), ("DENG", "dengue")],
     "medicines": [("paracetamol", "500 mg", "Oral", "Q6H", 3, 0, "Fever. Max 4 g/day (less in liver disease). No NSAIDs."),
                   ("ors", "1 sachet in 1 L water", "Oral", "SOS", 0, 6, "After each loose stool / to keep up fluids")]},
    {"code": "DRAFT-AGE", "name": "Acute gastroenteritis, adult (DRAFT - review before use)", "keywords": "gastroenteritis, diarrhoea, diarrhea, age",
     "setting": "Both",
     "guidance": "Assess dehydration (pulse, BP, mucosa, urine output). Oral rehydration first.\n"
                 "IV fluids if severe dehydration, shock, or unable to drink.\n"
                 "RED FLAGS: blood in stool, high fever, severe abdominal pain, confusion, little or no urine for 8 hours.\n"
                 "Antibiotics only per your hospital antibiotic policy (e.g. dysentery, cholera).",
     "tests": [("CBC", "blood count"), ("RFT", "kidney")],
     "medicines": [("ors", "1 sachet in 1 L water", "Oral", "SOS", 0, 10, "Small frequent sips; after each loose stool")]},
    {"code": "DRAFT-CAP", "name": "Community-acquired pneumonia, adult (DRAFT - add your antibiotic policy)", "keywords": "pneumonia, cap, lrti",
     "setting": "Both",
     "guidance": "Assess severity (e.g. CURB-65) to decide OPD vs admission vs ICU.\n"
                 "Oxygen to keep SpO2 94-98% (88-92% if COPD risk).\n"
                 "ADD ANTIBIOTIC LINES according to the hospital antibiotic policy before approving.\n"
                 "Review at 48-72 hours; escalate if NEWS2 rises.",
     "tests": [("CBC", "blood count"), ("CXR", "chest x"), ("CRP", "c-reactive")],
     "medicines": [("paracetamol", "500 mg", "Oral", "SOS", 0, 8, "If temperature above 100.4 F. Max 4 g/day.")]},
]

INTERACTIONS = [
    ("warfarin", "aspirin", "Major", "Higher bleeding risk. Avoid unless specifically indicated; monitor INR and bleeding."),
    ("warfarin", "ibuprofen", "Major", "NSAIDs raise bleeding risk with warfarin. Prefer paracetamol."),
    ("sildenafil", "nitroglycerin", "Contraindicated", "Severe low blood pressure. Do not combine."),
    ("sildenafil", "isosorbide", "Contraindicated", "Severe low blood pressure. Do not combine."),
    ("simvastatin", "clarithromycin", "Contraindicated", "Risk of muscle breakdown (rhabdomyolysis). Pause the statin or choose another antibiotic."),
    ("methotrexate", "trimethoprim", "Major", "Bone marrow toxicity. Avoid the combination."),
    ("clopidogrel", "omeprazole", "Moderate", "May reduce clopidogrel effect; consider pantoprazole."),
]


def load_protocol_drafts():
    added, skipped = [], []
    for d in DRAFTS:
        if Protocol.query.filter_by(code=d["code"]).first():
            skipped.append(d["code"])
            continue
        p = Protocol(code=d["code"], name=d["name"], keywords=d["keywords"], setting=d["setting"], guidance=d["guidance"], status="draft")
        db.session.add(p)
        db.session.flush()
        missing = []
        for words in d["tests"]:
            t = _test(*words)
            if t:
                db.session.add(ProtocolItem(protocol_id=p.id, kind="test", test_id=t.id))
            else:
                missing.append(words[-1])
        for generic, dose, route, freq, days, qty, note in d["medicines"]:
            it = _item(generic)
            if it:
                db.session.add(ProtocolItem(protocol_id=p.id, kind="medicine", item_id=it.id, dose=dose, route=route, frequency=freq,
                                            days=days, qty=qty, instructions=note))
            else:
                missing.append(generic)
        added.append(d["code"] + (f" (not in your lists, add by hand: {', '.join(missing)})" if missing else ""))
    db.session.commit()
    return "Added DRAFT protocols: " + ("; ".join(added) or "none") + (f". Already there: {', '.join(skipped)}" if skipped else "") + \
        ". They are not usable until a senior doctor checks them and the admin approves them."


def load_interactions():
    n = 0
    for a, b, sev, note in INTERACTIONS:
        if not DrugInteraction.query.filter_by(generic_a=a, generic_b=b).first():
            db.session.add(DrugInteraction(generic_a=a, generic_b=b, severity=sev, note=note))
            n += 1
    db.session.commit()
    return f"Added {n} starter interactions. Your pharmacist should review them under Master data > Drug interactions and add more."
