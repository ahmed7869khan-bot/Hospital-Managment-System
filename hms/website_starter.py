"""Starter content for the public website. Original text written for this app (not copied from any other hospital).

- Specialties: shown on the website. Switch off any your hospital does not offer (Master data > Departments > Show on website = No).
- Health packages: SAMPLE prices - change them to your real prices before the website goes live.
- Insurers / TPAs / government schemes: added HIDDEN from the website. Tick "Show on website" only for the ones
  your hospital is actually empanelled with (Master data > Insurers), otherwise patients may be misled.
- Health tips: added as DRAFTS (not published). A doctor should read and approve each one, then set Published = Yes.
Run:  python manage.py load-website-starter      (safe to run again: it never overwrites what you have typed)
"""
from decimal import Decimal

from .extensions import db
from .models import Article, Centre, Department, HealthPackage, Payer, Promotion

SPECIALTIES = [
    ("GENMED", "General Medicine", "جنرل میڈیسن",
     "Diagnosis and treatment of fever, infections, diabetes, blood pressure, thyroid and other common illnesses in adults.",
     "بالغوں میں بخار، انفیکشن، ذیابیطس، بلڈ پریشر، تھائرائیڈ اور دیگر عام بیماریوں کی تشخیص اور علاج۔",
     "Fever and infections (dengue, malaria, typhoid)\nDiabetes and thyroid care\nHigh blood pressure\nHealth check-ups\nAdmission and inpatient care",
     "Do I need an appointment for fever? | Walk-in patients are seen in OPD hours; booking online reduces your waiting time.\n"
     "Can I get my blood tests done the same day? | Yes, our lab collects samples during OPD hours and most reports are ready the same day."),
    ("GENSURG", "General Surgery", "جنرل سرجری",
     "Planned and emergency operations including hernia, gallbladder, appendix, piles and wound care, with keyhole (laparoscopic) surgery where suitable.",
     "ہرنیا، پتے، اپینڈکس، بواسیر اور زخموں کے آپریشن، جہاں مناسب ہو دوربین (لیپروسکوپک) سرجری کے ساتھ۔",
     "Laparoscopic (keyhole) surgery\nHernia repair\nGallbladder stones\nAppendix\nPiles, fissure and fistula\nAbscess and wound care",
     "How long will I stay after keyhole surgery? | Most patients go home in 1 to 2 days; your surgeon will advise you.\n"
     "Is surgery covered by insurance? | Most planned surgeries are covered; our insurance desk will check your policy before admission."),
    ("OBGYN", "Obstetrics and Gynaecology", "زچگی اور امراض نسواں",
     "Care for women at every stage: pregnancy, normal and caesarean delivery, family planning and treatment of women's health problems.",
     "خواتین کی ہر مرحلے پر دیکھ بھال: حمل، نارمل اور سیزیرین ڈیلیوری، خاندانی منصوبہ بندی اور خواتین کے امراض کا علاج۔",
     "Pregnancy care and scans\nNormal and caesarean delivery\nHigh-risk pregnancy\nIrregular periods and PCOS\nFamily planning\nMenopause care",
     "When should I first visit during pregnancy? | As soon as your pregnancy test is positive, ideally before 12 weeks.\n"
     "Can my husband be with me during delivery? | One family member may stay, as allowed by the labour room staff."),
    ("PAED", "Paediatrics and Neonatology", "امراض اطفال",
     "Care for newborns, infants and children: vaccination, growth checks, fever and infections, and care of babies who need special attention after birth.",
     "نومولود، شیر خوار اور بچوں کی دیکھ بھال: ویکسینیشن، نشوونما کا معائنہ، بخار اور انفیکشن کا علاج۔",
     "Vaccination as per the national schedule\nNewborn care\nGrowth and development checks\nFever, cough and diarrhoea\nAsthma and allergy in children",
     "Which vaccines does my child need? | Bring your child's vaccination card; the doctor will follow the national immunisation schedule.\n"
     "Is there a separate area for children? | Yes, children are seen in the paediatric OPD."),
    ("ORTHO", "Orthopaedics", "آرتھوپیڈکس (ہڈیاں اور جوڑ)",
     "Treatment of bone, joint and spine problems: fractures, arthritis, back and neck pain, sports injuries and joint replacement.",
     "ہڈی، جوڑ اور ریڑھ کی ہڈی کے مسائل کا علاج: فریکچر، گٹھیا، کمر اور گردن کا درد، کھیل کی چوٹیں اور جوڑوں کی تبدیلی۔",
     "Fracture care and plaster\nKnee and hip replacement\nBack and neck pain\nSports injuries\nArthritis care",
     "Do I need an X-ray before seeing the doctor? | Not always. The doctor will advise; X-ray is available in the hospital.\n"
     "How soon can I walk after knee replacement? | Most patients start walking with support within a day or two."),
    ("CARDIO", "Cardiology", "امراض قلب",
     "Diagnosis and treatment of heart problems: chest pain, high blood pressure, heart failure and irregular heartbeat.",
     "دل کے امراض کی تشخیص اور علاج: سینے میں درد، ہائی بلڈ پریشر، دل کی کمزوری اور دل کی بے ترتیب دھڑکن۔",
     "ECG and echocardiography\nTreadmill test (TMT)\nChest pain evaluation\nHigh blood pressure and cholesterol\nHeart failure care",
     "What should I do in case of chest pain? | Treat it as an emergency: call our emergency number or come to the hospital immediately.\n"
     "Do I need to fast for a heart check-up? | Fasting is needed only for blood sugar and cholesterol tests."),
    ("NEURO", "Neurology", "نیورولوجی (دماغ اور اعصاب)",
     "Care for disorders of the brain, spine and nerves, including stroke, epilepsy, headache and Parkinson's disease.",
     "دماغ، ریڑھ کی ہڈی اور اعصاب کے امراض کی دیکھ بھال، بشمول فالج، مرگی، سر درد اور پارکنسن۔",
     "Stroke care\nEpilepsy (fits)\nMigraine and headache\nNerve pain and numbness\nParkinson's disease",
     "What are the warning signs of a stroke? | Sudden weakness of the face, arm or leg, or difficulty speaking. Come to emergency at once.\n"
     "Can epilepsy be controlled? | Most people with epilepsy live normal lives with regular medicines."),
    ("NEPHRO", "Nephrology and Dialysis", "نیفرولوجی اور ڈائیلاسس",
     "Care for kidney diseases, including kidney failure, with dialysis support.",
     "گردوں کے امراض کی دیکھ بھال، بشمول گردے فیل ہونا، ڈائیلاسس کی سہولت کے ساتھ۔",
     "Kidney function tests\nHaemodialysis\nKidney stones (with urology)\nKidney care in diabetes and blood pressure",
     "How often is dialysis needed? | Usually two or three times a week, as advised by your nephrologist."),
    ("GASTRO", "Gastroenterology", "گیسٹرو انٹرولوجی (معدہ اور جگر)",
     "Treatment of stomach, intestine and liver problems such as acidity, ulcers, jaundice and fatty liver.",
     "معدہ، آنتوں اور جگر کے مسائل جیسے تیزابیت، السر، یرقان اور فیٹی لیور کا علاج۔",
     "Acidity and ulcers\nJaundice and hepatitis\nFatty liver\nEndoscopy\nConstipation and loose motions",
     "Do I need to fast before endoscopy? | Yes, usually 6 to 8 hours. You will get written instructions when you book."),
    ("PULMO", "Pulmonology (Chest)", "امراض سینہ",
     "Diagnosis and treatment of lung and breathing problems such as asthma, COPD, tuberculosis and pneumonia.",
     "پھیپھڑوں اور سانس کے مسائل جیسے دمہ، سی او پی ڈی، ٹی بی اور نمونیا کی تشخیص اور علاج۔",
     "Asthma and COPD\nTuberculosis (TB)\nPneumonia\nLung function test\nSleep-related breathing problems",
     "Is TB curable? | Yes. TB is curable when the full course of medicines is completed."),
    ("ENT", "ENT (Ear, Nose and Throat)", "ای این ٹی (کان، ناک اور گلا)",
     "Treatment of ear, nose and throat problems including sinus, tonsils, hearing loss and ear infections.",
     "کان، ناک اور گلے کے مسائل بشمول سائنس، ٹانسلز، سماعت میں کمی اور کان کے انفیکشن کا علاج۔",
     "Ear infections and hearing tests\nSinus problems\nTonsils and adenoids\nNose bleeding\nVoice and throat problems",
     ""),
    ("EYE", "Ophthalmology (Eye)", "امراض چشم",
     "Complete eye care: eye check-ups, glasses, cataract surgery and treatment of eye diseases.",
     "آنکھوں کی مکمل دیکھ بھال: آنکھوں کا معائنہ، چشمے، موتیا کا آپریشن اور آنکھوں کے امراض کا علاج۔",
     "Eye check-up and glasses\nCataract surgery\nDiabetic eye check\nGlaucoma\nRed and painful eyes",
     "How long does cataract surgery take? | The operation itself is short and most patients go home the same day."),
    ("DERMA", "Dermatology", "امراض جلد",
     "Treatment of skin, hair and nail problems such as acne, allergies, fungal infections and hair fall.",
     "جلد، بالوں اور ناخنوں کے مسائل جیسے مہاسے، الرجی، فنگل انفیکشن اور بال گرنے کا علاج۔",
     "Acne and pimples\nSkin allergy and itching\nFungal infections\nHair fall\nPsoriasis and eczema",
     ""),
    ("PSYCH", "Psychiatry", "نفسیات",
     "Confidential care for stress, anxiety, depression, sleep problems and addiction.",
     "ذہنی دباؤ، بے چینی، ڈپریشن، نیند کے مسائل اور نشے کی رازدارانہ دیکھ بھال۔",
     "Stress and anxiety\nDepression\nSleep problems\nDe-addiction\nCounselling",
     "Is my visit confidential? | Yes. Your details are seen only by the staff treating you."),
    ("URO", "Urology", "یورولوجی",
     "Treatment of kidney stones, prostate and urinary problems in men and women.",
     "گردے کی پتھری، پروسٹیٹ اور پیشاب کے مسائل کا علاج۔",
     "Kidney and bladder stones\nProstate problems\nUrinary infections\nBurning or difficulty passing urine",
     ""),
    ("ENDO", "Diabetes and Endocrinology", "ذیابیطس اور اینڈوکرائنولوجی",
     "Care for diabetes, thyroid and hormone problems, with diet advice and regular follow-up.",
     "ذیابیطس، تھائرائیڈ اور ہارمون کے مسائل کی دیکھ بھال، غذا کے مشورے اور باقاعدہ فالو اپ کے ساتھ۔",
     "Diabetes care and insulin start\nThyroid disorders\nDiabetic foot check\nDiet and lifestyle advice",
     "How often should I check my sugar? | Your doctor will advise; many patients check fasting sugar weekly and HbA1c every 3 months."),
    ("DENTAL", "Dental", "دانتوں کا علاج",
     "Dental check-ups, fillings, root canal treatment, extraction, cleaning and dentures.",
     "دانتوں کا معائنہ، فلنگ، روٹ کینال، دانت نکالنا، صفائی اور مصنوعی دانت۔",
     "Fillings and root canal\nTooth extraction\nCleaning and scaling\nDentures and crowns\nChildren's dental care",
     ""),
    ("PHYSIO", "Physiotherapy", "فزیوتھراپی",
     "Exercise and therapy to recover from injuries, surgery, stroke and long-standing pain.",
     "چوٹ، آپریشن، فالج اور پرانے درد سے صحت یابی کے لیے ورزش اور تھراپی۔",
     "Back and neck pain\nAfter fracture or surgery\nStroke rehabilitation\nSports injuries",
     ""),
    ("EMERG", "Emergency and Trauma", "ایمرجنسی اور ٹراما",
     "Open 24 hours, 7 days a week for accidents, chest pain, breathing difficulty, high fever and other emergencies.",
     "حادثات، سینے میں درد، سانس میں دشواری، تیز بخار اور دیگر ہنگامی حالات کے لیے 24 گھنٹے، ہفتے کے 7 دن کھلا ہے۔",
     "Accident and injury care\nChest pain and stroke\nBreathing difficulty\nPoisoning and snake bite\nAmbulance support",
     "Do I need to book for emergency? | No. Come straight to the emergency department or call the emergency number."),
    ("ICU", "Critical Care (ICU)", "انتہائی نگہداشت (آئی سی یو)",
     "Round-the-clock monitoring and treatment for seriously ill patients by trained doctors and nurses.",
     "شدید بیمار مریضوں کے لیے تربیت یافتہ ڈاکٹروں اور نرسوں کی جانب سے چوبیس گھنٹے نگرانی اور علاج۔",
     "Ventilator support\nCardiac monitoring\nCare after major surgery\nSevere infections",
     "Can family visit the ICU? | Yes, at fixed times and one visitor at a time, as allowed by the ICU staff."),
    ("RADIO", "Radiology and Imaging", "ریڈیالوجی اور امیجنگ",
     "X-ray, ultrasound and other scans with reports by radiologists.",
     "ایکسرے، الٹراساؤنڈ اور دیگر اسکین، ریڈیالوجسٹ کی رپورٹ کے ساتھ۔",
     "Digital X-ray\nUltrasound and pregnancy scans\nDoppler",
     ""),
    ("LAB", "Laboratory and Pathology", "لیبارٹری اور پیتھالوجی",
     "Blood, urine and other tests with quality checks, and reports available quickly.",
     "خون، پیشاب اور دیگر ٹیسٹ، معیار کی جانچ اور جلد رپورٹ کے ساتھ۔",
     "Blood tests\nUrine and stool tests\nHormone and thyroid tests\nCulture tests",
     "Do I need to fast for blood tests? | Only for sugar (fasting) and cholesterol tests: 10 to 12 hours, water allowed."),
]

PACKAGES = [  # code, name, name_ur, category, SAMPLE price, for whom, includes (same test names in every package)
    ('PKG-BASIC', 'Basic Health Check', 'بنیادی ہیلتھ چیک', 'General', 999, 'Adults, once a year',
     'Physician consultation\nComplete blood count (CBC)\nBlood sugar (fasting)\nUrine routine\nBlood pressure and BMI'),
    ('PKG-FULL', 'Full Body Check-up', 'مکمل جسمانی معائنہ', 'General', 2499, 'Adults over 30',
     'Physician consultation\nComplete blood count (CBC)\nESR\nBlood sugar (fasting)\nHbA1c\nLipid profile\nLiver function test\nKidney function test\nThyroid profile (T3, T4, TSH)\nUrine routine\nECG\nChest X-ray'),
    ('PKG-EXEC', 'Executive Health Check', 'ایگزیکٹو ہیلتھ چیک', 'General', 4999, 'Working adults over 35',
     'Physician consultation\nComplete blood count (CBC)\nESR\nBlood sugar (fasting)\nBlood sugar (post-meal)\nHbA1c\nLipid profile\nLiver function test\nKidney function test\nThyroid profile (T3, T4, TSH)\nVitamin D\nVitamin B12\nUric acid\nUrine routine\nECG\nEchocardiography\nChest X-ray\nUltrasound abdomen\nDiet consultation'),
    ('PKG-DIAB', 'Diabetes Check', 'ذیابیطس چیک', 'Diabetes', 1499, 'People with diabetes or a family history',
     'Physician consultation\nBlood sugar (fasting)\nBlood sugar (post-meal)\nHbA1c\nLipid profile\nKidney function test\nUrine microalbumin\nDiabetic eye check\nDiabetic foot check'),
    ('PKG-HEART', 'Heart Check', 'دل کا معائنہ', 'Heart', 3499, 'Adults over 40, smokers, people with BP or diabetes',
     'Cardiologist consultation\nECG\nEchocardiography\nTreadmill test (TMT)\nLipid profile\nBlood sugar (fasting)\nKidney function test'),
    ('PKG-WOMEN', "Women's Health Check", 'خواتین کا ہیلتھ چیک', 'Women', 2999, 'Women over 30',
     'Gynaecologist consultation\nComplete blood count (CBC)\nBlood sugar (fasting)\nThyroid profile (T3, T4, TSH)\nVitamin D\nPap smear\nUltrasound pelvis\nBreast examination\nUrine routine'),
    ('PKG-MEN', "Men's Health Check", 'مردوں کا ہیلتھ چیک', 'Men', 2799, 'Men over 35',
     'Physician consultation\nComplete blood count (CBC)\nBlood sugar (fasting)\nHbA1c\nLipid profile\nLiver function test\nKidney function test\nPSA (prostate)\nUric acid\nECG\nUltrasound abdomen'),
    ('PKG-SENIOR', 'Senior Citizen Check', 'بزرگ شہریوں کا ہیلتھ چیک', 'Senior citizens', 3299, 'Men and women over 60',
     'Physician consultation\nComplete blood count (CBC)\nBlood sugar (fasting)\nHbA1c\nLipid profile\nLiver function test\nKidney function test\nThyroid profile (T3, T4, TSH)\nVitamin D\nVitamin B12\nCalcium\nECG\nChest X-ray\nEye check\nBone health advice'),
    ('PKG-CHILD', 'Child Health Check', 'بچوں کا ہیلتھ چیک', 'Children', 1199, 'Children 2 to 12 years',
     'Paediatrician consultation\nGrowth and development check\nComplete blood count (CBC)\nUrine routine\nStool routine\nEye check\nDental check\nVaccination review'),
    ('PKG-PREEMP', 'Pre-employment Check', 'ملازمت سے پہلے کا معائنہ', 'Pre-employment', 799, 'Job applicants (as asked by employer)',
     'Physician examination and fitness certificate\nComplete blood count (CBC)\nBlood sugar (fasting)\nUrine routine\nChest X-ray\nEye check'),
]

PAYERS = [  # (code, name, type) - added HIDDEN from the website and with standard documents
    ("PMJAY", "Ayushman Bharat PM-JAY", "Govt scheme"), ("CGHS", "CGHS", "Govt scheme"), ("ECHS", "ECHS", "Govt scheme"),
    ("ESIC", "ESIC", "Govt scheme"),
    ("STAR", "Star Health Insurance", "Insurer"), ("NIVA", "Niva Bupa Health Insurance", "Insurer"), ("CARE", "Care Health Insurance", "Insurer"),
    ("HDFCERGO", "HDFC ERGO General Insurance", "Insurer"), ("ICICIL", "ICICI Lombard General Insurance", "Insurer"),
    ("BAJAJ", "Bajaj General Insurance", "Insurer"), ("TATAAIG", "Tata AIG General Insurance", "Insurer"),
    ("NIA", "The New India Assurance", "Insurer"), ("UIIC", "United India Insurance", "Insurer"), ("NIC", "National Insurance", "Insurer"),
    ("OIC", "The Oriental Insurance", "Insurer"), ("ABHI", "Aditya Birla Health Insurance", "Insurer"),
    ("MCIGNA", "ManipalCigna Health Insurance", "Insurer"), ("SBIG", "SBI General Insurance", "Insurer"),
    ("MEDIASSIST", "Medi Assist", "TPA"), ("MDINDIA", "MDIndia Health Insurance TPA", "TPA"), ("PARAMOUNT", "Paramount Health Services TPA", "TPA"),
    ("VIDAL", "Vidal Health TPA", "TPA"), ("FHPL", "Family Health Plan TPA", "TPA"), ("HEALTHINDIA", "Health India TPA", "TPA"),
    ("ERICSON", "Ericson TPA", "TPA"), ("GHPL", "Good Health Insurance TPA", "TPA"), ("RAKSHA", "Raksha Health Insurance TPA", "TPA"),
]
DOCS = "Policy / e-card, Photo ID (Aadhaar or PAN), Doctor's admission note, Pre-authorisation form, Previous reports"

ARTICLES = [  # DRAFTS: a doctor must review and publish
    ("Protect your family from dengue", "اپنے خاندان کو ڈینگی سے بچائیں", "Simple steps at home stop mosquitoes from breeding.",
     "Dengue spreads through the bite of the Aedes mosquito, which breeds in clean, still water and bites mostly in the daytime.\n"
     "Empty and scrub water containers, coolers, flower pots and old tyres at least once a week. Cover water tanks.\n"
     "Wear full sleeves, use mosquito repellent and nets, especially for children and elderly people.\n"
     "See a doctor if you have high fever with body ache, pain behind the eyes, rash, vomiting or bleeding from gums or nose.\n"
     "Do not take painkillers like ibuprofen or aspirin for fever without a doctor's advice. Drink plenty of fluids."),
    ("Know your blood sugar numbers", "اپنی شوگر کے نمبر جانیں", "Why regular sugar checks matter even if you feel well.",
     "Diabetes often has no symptoms in the early years, so many people do not know they have it.\n"
     "A fasting sugar test and an HbA1c test tell your doctor how your sugar has been over the last 2 to 3 months.\n"
     "If you are over 30, overweight, or have a parent with diabetes, ask your doctor how often to get tested.\n"
     "Walking 30 minutes a day, eating less sugar and refined flour, and keeping a healthy weight all help keep sugar under control."),
    ("Heart attack: signs you should never ignore", "دل کا دورہ: علامات جنہیں نظر انداز نہ کریں", "Acting fast saves heart muscle and lives.",
     "Pain, pressure or tightness in the chest that lasts more than a few minutes, or spreads to the arm, jaw or back, may be a heart attack.\n"
     "Other signs are sweating, breathlessness, nausea and sudden tiredness. Women and people with diabetes may have milder signs.\n"
     "Call the emergency number or come to the emergency department at once. Do not drive yourself.\n"
     "Quick treatment in the first hours makes the biggest difference."),
    ("Safe drinking water in the rainy season", "برسات میں صاف پانی", "Most stomach infections in monsoon come from unsafe water.",
     "Drink boiled or properly filtered water, and keep it covered.\n"
     "Wash hands with soap before eating and after using the toilet.\n"
     "Avoid cut fruit and street food that has been kept open.\n"
     "For loose motions, give ORS and fluids, and see a doctor if there is blood in stool, high fever, or the person is drowsy or not passing urine."),
]


CENTRES = [  # code, name, name_ur, photo, specialty codes, description, description_ur
    ("HEART", "Heart Centre", "ہارٹ سینٹر", "CARDIO", ["CARDIO", "ICU"],
     "Heart check-ups, ECG, echo and treadmill tests, and round-the-clock care for heart emergencies, all in one place.",
     "دل کا معائنہ، ای سی جی، ایکو اور ٹریڈمل ٹیسٹ، اور دل کی ایمرجنسی کے لیے چوبیس گھنٹے دیکھ بھال، سب ایک جگہ۔"),
    ("MOTHERCHILD", "Mother and Child Centre", "ماں اور بچے کا سینٹر", "OBGYN", ["OBGYN", "PAED"],
     "Care for mothers through pregnancy and delivery, and for babies and children as they grow.",
     "حمل اور ڈیلیوری کے دوران ماؤں کی، اور بڑھتے ہوئے بچوں کی دیکھ بھال۔"),
    ("BONEJOINT", "Bone and Joint Centre", "ہڈی اور جوڑ کا سینٹر", "ORTHO", ["ORTHO", "PHYSIO"],
     "Fracture care, joint replacement, back pain treatment and physiotherapy to get you moving again.",
     "فریکچر، جوڑوں کی تبدیلی، کمر درد کا علاج اور فزیوتھراپی تاکہ آپ دوبارہ چل پھر سکیں۔"),
    ("KIDNEY", "Kidney and Urology Centre", "گردہ اور یورولوجی سینٹر", "NEPHRO", ["NEPHRO", "URO"],
     "Kidney care, dialysis, and treatment of stones and prostate problems.",
     "گردوں کی دیکھ بھال، ڈائیلاسس، اور پتھری و پروسٹیٹ کے مسائل کا علاج۔"),
    ("BRAIN", "Brain and Nerve Centre", "دماغ اور اعصاب کا سینٹر", "NEURO", ["NEURO", "PSYCH"],
     "Stroke, epilepsy, headache and nerve problems, with support for mental health.",
     "فالج، مرگی، سر درد اور اعصابی مسائل کا علاج، ذہنی صحت کی مدد کے ساتھ۔"),
    ("EMERGCC", "Emergency and Critical Care", "ایمرجنسی اور انتہائی نگہداشت", "EMERG", ["EMERG", "ICU"],
     "Open 24 x 7 for accidents and emergencies, with an ICU for patients who need close monitoring.",
     "حادثات اور ایمرجنسی کے لیے 24 گھنٹے کھلا، قریبی نگرانی کے لیے آئی سی یو کے ساتھ۔"),
]
PROMOTIONS = [  # title, title_ur, text, text_ur, button, link, photo, placement
    ("Health check-up packages", "ہیلتھ چیک اپ پیکجز", "Full body, heart, diabetes, women's and senior citizen check-ups.",
     "مکمل جسمانی، دل، ذیابیطس، خواتین اور بزرگ شہریوں کے معائنے۔", "View packages", "/packages", "checkup", "Both"),
    ("Emergency care, 24 x 7", "ایمرجنسی علاج، 24 گھنٹے", "For accidents, chest pain or breathing difficulty, come straight to our emergency department.",
     "حادثے، سینے میں درد یا سانس کی تکلیف میں سیدھے ہماری ایمرجنسی آئیں۔", "Contact us", "/contact", "EMERG", "Slider"),
    ("Mother and child care", "ماں اور بچے کی دیکھ بھال", "Pregnancy care, safe delivery and children's vaccination under one roof.",
     "حمل کی دیکھ بھال، محفوظ ڈیلیوری اور بچوں کی ویکسینیشن ایک ہی جگہ۔", "Book appointment", "/book", "OBGYN", "Both"),
]


def _fill(obj, **values):
    """Set only fields that are still empty, so nothing the hospital has typed is overwritten."""
    for k, v in values.items():
        if not getattr(obj, k):
            setattr(obj, k, v)


def load_website_starter():
    added = {"specialties": 0, "packages": 0, "insurers": 0, "articles": 0}
    for code, name, name_ur, desc, desc_ur, services, faq in SPECIALTIES:
        d = Department.query.filter((Department.code == code) | (db.func.lower(Department.name) == name.lower())).first()
        if d is None:
            d = Department(code=code, name=name, active=True, show_on_website=True)
            db.session.add(d)
            added["specialties"] += 1
        _fill(d, name_ur=name_ur, description=desc, description_ur=desc_ur, services=services, faq=faq)
    for code, name, name_ur, cat, price, who, includes in PACKAGES:
        if HealthPackage.query.filter_by(code=code).first() is None:
            db.session.add(HealthPackage(code=code, name=name, name_ur=name_ur, category=cat, price=Decimal(price), for_whom=who,
                                         includes=includes, active=True))
            added["packages"] += 1
    for code, name, kind in PAYERS:
        if Payer.query.filter((Payer.code == code) | (db.func.lower(Payer.name) == name.lower())).first() is None:
            db.session.add(Payer(code=code, name=name, type=kind, preauth_required=True, documents=DOCS, active=True,
                                 show_on_website=False))
            added["insurers"] += 1
    for title, title_ur, summary, body in ARTICLES:
        if Article.query.filter_by(title=title).first() is None:
            db.session.add(Article(title=title, title_ur=title_ur, summary=summary, body=body, published=False))
            added["articles"] += 1
    db.session.flush()
    added["centres"] = added["slides"] = 0
    for code, name, name_ur, photo, depts, desc, desc_ur in CENTRES:
        c = Centre.query.filter_by(code=code).first()
        if c is None:
            c = Centre(code=code, name=name, name_ur=name_ur, photo=photo, description=desc, description_ur=desc_ur, active=True)
            db.session.add(c)
            db.session.flush()
            added["centres"] += 1
            for dcode in depts:
                d = Department.query.filter_by(code=dcode).first()
                if d is not None and d.centre_id is None:
                    d.centre_id = c.id
    for i, (title, title_ur, text, text_ur, button, link, photo, placement) in enumerate(PROMOTIONS):
        if Promotion.query.filter_by(title=title).first() is None:
            db.session.add(Promotion(title=title, title_ur=title_ur, text=text, text_ur=text_ur, button=button, link=link, photo=photo,
                                     placement=placement, sort=i, active=True))
            added["slides"] += 1
    db.session.commit()
    return (f"Added {added['centres']} centres of excellence, {added['slides']} banner slides/offers, {added['specialties']} specialties, {added['packages']} health packages (SAMPLE prices - edit them), "
            f"{added['insurers']} insurers/TPAs/schemes (HIDDEN - tick Show on website for the ones you are empanelled with), "
            f"{added['articles']} health tips (DRAFTS - a doctor should review, then publish).")


# More specialties, added SWITCHED OFF (Active = No, Show on website = No). Turn on only the ones your hospital really has,
# with a doctor in place: Master data > Departments > edit > Active = Yes, Show on website = Yes. Text written for this app.
MORE_SPECIALTIES = [  # code, name, name_ur, description, services (one per line)
    ("ONCO", "Oncology (Cancer Care)", "کینسر کا علاج",
     "Diagnosis, chemotherapy and follow-up care for cancer, planned together with surgeons and radiologists.",
     "Cancer screening and diagnosis\nChemotherapy day care\nTumour board planning\nPain and supportive care"),
    ("NSURG", "Neurosurgery", "نیورو سرجری",
     "Operations on the brain, spine and nerves, including head injury and tumour surgery.",
     "Head injury care\nBrain tumour surgery\nSpine and disc surgery\nNerve compression surgery"),
    ("SPINE", "Spine Surgery", "ریڑھ کی ہڈی کی سرجری",
     "Treatment of back and neck problems, from physiotherapy and injections to surgery when needed.",
     "Slipped disc\nSpinal stenosis\nSpine fractures\nBack pain clinic"),
    ("CTVS", "Cardiothoracic and Vascular Surgery", "دل، سینے اور شریانوں کی سرجری",
     "Surgery of the heart, lungs, chest and blood vessels.",
     "Bypass surgery\nHeart valve surgery\nLung and chest surgery\nVaricose veins and vein clinic\nDialysis access (AV fistula)"),
    ("PLAST", "Plastic and Reconstructive Surgery", "پلاسٹک اور ری کنسٹرکٹیو سرجری",
     "Repair after injury, burns or cancer surgery, and correction of birth differences.",
     "Burns care\nScar and wound repair\nCleft lip and palate\nHand surgery"),
    ("PSURG", "Paediatric Surgery", "بچوں کی سرجری",
     "Operations for babies and children, with care suited to their age.",
     "Hernia and hydrocele in children\nUndescended testis\nBirth defects\nChildhood tumours"),
    ("HNS", "Head and Neck Surgery", "سر اور گردن کی سرجری",
     "Surgery for thyroid, salivary gland and head and neck tumours, with the ENT team.",
     "Thyroid surgery\nSalivary gland surgery\nNeck lumps\nHead and neck cancer"),
    ("BARIA", "Bariatric (Weight-loss) Surgery", "وزن کم کرنے کی سرجری",
     "Keyhole operations for severe obesity, with diet and follow-up support.",
     "Sleeve gastrectomy\nGastric bypass\nDiet counselling before and after surgery"),
    ("GISURG", "GI, Liver and Colorectal Surgery", "معدہ، جگر اور بڑی آنت کی سرجری",
     "Surgery of the food pipe, stomach, liver, pancreas, gallbladder and bowel.",
     "Liver, pancreas and bile duct (HPB) surgery\nColorectal surgery\nPiles and fistula\nKeyhole GI surgery"),
    ("HEPAT", "Hepatology (Liver)", "جگر کے امراض",
     "Care for hepatitis, fatty liver, cirrhosis and other liver diseases.",
     "Hepatitis B and C\nFatty liver\nCirrhosis care\nLiver function follow-up"),
    ("HAEM", "Haematology", "خون کے امراض",
     "Diagnosis and treatment of anaemia, bleeding and clotting problems and blood cancers.",
     "Anaemia\nThalassaemia and sickle cell\nBleeding and clotting disorders\nBlood cancers"),
    ("RHEUM", "Rheumatology", "جوڑوں اور گٹھیا کے امراض",
     "Care for arthritis, joint pain and autoimmune diseases.",
     "Rheumatoid arthritis\nGout\nLupus and other autoimmune diseases\nBack and joint pain"),
    ("ID", "Infectious Diseases", "متعدی امراض",
     "Expert care for difficult infections, travel illnesses and antibiotic advice.",
     "Long-lasting fever\nTB and HIV care\nTravel and tropical illnesses\nVaccination advice for adults"),
    ("ALLERGY", "Allergy and Immunology", "الرجی اور امیونولوجی",
     "Testing and treatment for allergies and problems of the immune system.",
     "Allergy testing\nAsthma and skin allergies\nFood and drug allergies"),
    ("GERI", "Geriatric Medicine (Elderly Care)", "بزرگوں کی دیکھ بھال",
     "Care for older adults with several illnesses, memory problems, falls or frailty.",
     "Memory clinic\nFalls and balance\nMedicine review for older adults\nCare planning with families"),
    ("FAMMED", "Family Medicine", "فیملی میڈیسن",
     "First-contact doctor for the whole family, for everyday illnesses and long-term care.",
     "Everyday illnesses\nLong-term conditions\nHealth check-ups\nReferral to specialists"),
    ("ANAES", "Anaesthesiology", "اینستھیزیا",
     "Safe anaesthesia and pain relief for operations, deliveries and procedures.",
     "Pre-anaesthetic check\nGeneral and spinal anaesthesia\nPainless delivery (epidural)\nPain relief after surgery"),
    ("PAIN", "Pain Management", "درد کا علاج",
     "Treatment of long-lasting pain with medicines, injections and therapy.",
     "Back and neck pain\nNerve pain\nJoint injections\nCancer pain"),
    ("IR", "Interventional Radiology", "انٹروینشنل ریڈیالوجی",
     "Image-guided procedures through a small needle hole instead of open surgery.",
     "Image-guided biopsy\nDrainage of fluid collections\nVein and artery procedures"),
    ("NICU", "Neonatal Intensive Care (NICU)", "نوزائیدہ بچوں کی انتہائی نگہداشت",
     "Intensive care for premature and sick newborn babies.",
     "Care of premature babies\nNewborn jaundice (phototherapy)\nBreathing support for newborns"),
    ("FETAL", "Fetal Medicine", "فیٹل میڈیسن",
     "Detailed scans and care for high-risk pregnancies and for the baby before birth.",
     "Anomaly scan\nHigh-risk pregnancy care\nTwin pregnancy care"),
    ("BREAST", "Breast Clinic", "بریسٹ کلینک",
     "Check-up and treatment of breast lumps and breast problems.",
     "Breast lump check\nMammography and breast ultrasound\nBreast surgery"),
    ("THYROID", "Thyroid Clinic", "تھائرائیڈ کلینک",
     "Care for thyroid problems, from tests and medicines to surgery when needed.",
     "Hypo- and hyperthyroidism\nThyroid nodules\nThyroid in pregnancy"),
    ("WOMENSURG", "Endometriosis and Fibroid Clinic", "اینڈومیٹریوسس اور فائبرائڈ کلینک",
     "Treatment of painful periods, endometriosis, fibroids and pelvic floor problems.",
     "Endometriosis\nFibroids\nPelvic floor problems\nKeyhole gynaecology surgery"),
    ("ANDRO", "Andrology (Men's Health)", "مردوں کی صحت",
     "Care for male fertility and men's health problems, with the urology team.",
     "Male infertility\nErectile problems\nProstate check"),
    ("DIET", "Dietetics and Nutrition", "غذائیت",
     "Diet advice for diabetes, heart and kidney disease, weight control, pregnancy and children.",
     "Diabetic diet\nWeight management\nDiet for kidney and heart patients\nNutrition for mothers and children"),
    ("PSYCHO", "Clinical Psychology", "کلینیکل سائیکالوجی",
     "Counselling and talking therapy for stress, anxiety, depression and relationship problems.",
     "Counselling\nStress and anxiety\nChild and adolescent counselling\nPsychological tests"),
    ("PODIA", "Podiatry (Foot Care)", "پاؤں کی دیکھ بھال",
     "Foot care, especially for people with diabetes, to prevent wounds and amputations.",
     "Diabetic foot check\nFoot wounds and ulcers\nNail and heel problems"),
]


def load_more_specialties():
    """Add the extra specialties SWITCHED OFF. Never changes a department that already exists."""
    n = 0
    for code, name, name_ur, desc, services in MORE_SPECIALTIES:
        if Department.query.filter((Department.code == code) | (db.func.lower(Department.name) == name.lower())).first() is None:
            db.session.add(Department(code=code, name=name, name_ur=name_ur, description=desc, services=services,
                                      active=False, show_on_website=False))
            n += 1
    db.session.commit()
    return (f"Added {n} specialties SWITCHED OFF. Turn on only the ones your hospital really offers: "
            "Master data > Departments > edit > Active = Yes and Show on website = Yes.")
