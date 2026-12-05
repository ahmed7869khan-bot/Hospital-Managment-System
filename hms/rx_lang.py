"""Patient-language prescription printout (Hindi / Urdu). Medicine names stay in English (as the pharmacist reads them);
headings, when-to-take and the morning / afternoon / night boxes are in the patient's language.
Translations should be checked by a Hindi / Urdu speaking doctor before use."""

LABELS = {
    "hi": {"Medicine": "दवा", "Dose": "खुराक", "How often": "कब लेनी है", "Days": "कितने दिन", "Qty": "मात्रा",
           "Morning": "सुबह", "Afternoon": "दोपहर", "Night": "रात", "Diagnosis": "रोग", "Advice": "सलाह",
           "Investigations advised": "जाँच करवाएँ", "Complaints": "तकलीफ़", "days": "दिन", "Allergies": "एलर्जी",
           "note": "दवा डॉक्टर के बताए अनुसार ही लें। कोई परेशानी हो तो तुरंत अस्पताल आएँ या फ़ोन करें।"},
    "ur": {"Medicine": "دوا", "Dose": "خوراک", "How often": "کب لینی ہے", "Days": "کتنے دن", "Qty": "مقدار",
           "Morning": "صبح", "Afternoon": "دوپہر", "Night": "رات", "Diagnosis": "تشخیص", "Advice": "مشورہ",
           "Investigations advised": "ٹیسٹ کروائیں", "Complaints": "تکلیف", "days": "دن", "Allergies": "الرجی",
           "note": "دوا ڈاکٹر کی ہدایت کے مطابق ہی لیں۔ کوئی پریشانی ہو تو فوراً ہسپتال آئیں یا فون کریں۔"},
}
FREQ = {  # English label -> (Hindi, Urdu, morning, afternoon, night)
    "once a day": ("दिन में एक बार", "دن میں ایک بار", 1, 0, 0),
    "twice a day": ("दिन में दो बार (सुबह और रात)", "دن میں دو بار (صبح اور رات)", 1, 0, 1),
    "three times a day": ("दिन में तीन बार", "دن میں تین بار", 1, 1, 1),
    "four times a day": ("दिन में चार बार", "دن میں چار بار", 1, 1, 1),
    "at night": ("रात को सोते समय", "رات کو سوتے وقت", 0, 0, 1),
    "when needed": ("ज़रूरत पड़ने पर ही", "ضرورت پڑنے پر ہی", None, None, None),
    "stat (once now)": ("अभी एक बार", "ابھی ایک بار", None, None, None),
}


def freq_local(label, lang):
    f = FREQ.get((label or "").strip().lower())
    if not f or lang not in ("hi", "ur"):
        return label
    return f[0] if lang == "hi" else f[1]


def timing(label):
    """(morning, afternoon, night) ticks, or None when it is 'when needed' / unknown."""
    f = FREQ.get((label or "").strip().lower())
    return None if not f or f[2] is None else f[2:]


def labels(lang):
    return LABELS.get(lang, {})
