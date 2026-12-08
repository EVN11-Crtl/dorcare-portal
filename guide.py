"""Fixed health guides for common complaints, and the check that keeps medicines out of AI replies.

The advice is summarised from the public NHS (UK) pages linked in each entry, and the dengue warning
from the WHO dengue fact sheet. Medicine advice is deliberately left out. A clinic doctor should check
this file, including the Bisaya wording, before real use.
"""
import re

import recognition

NHS = "https://www.nhs.uk/"
DENGUE = "https://www.who.int/news-room/fact-sheets/detail/dengue-and-severe-dengue"


def entry(title, words, source, try_en, doctor_en, now_en, try_ceb, doctor_ceb, now_ceb):
    return {"title": title, "words": re.compile(words, re.IGNORECASE), "source": source,
            "en": (try_en, doctor_en, now_en), "ceb": (try_ceb, doctor_ceb, now_ceb)}


GUIDES = [
    entry("Headache",
          r"headache|head (hurts|aches)|migraine|(labad|sakit|masakit).{0,20}\bulo|\bulo.{0,20}(labad|sakit|masakit)",
          NHS + "conditions/headaches/",
          "Drink plenty of water, rest and relax, do not skip meals, avoid long screen time and alcohol.",
          "It is not improving or gets worse, keeps coming back, comes with vomiting or eye or vision problems, or is "
          "worse when you cough, bend or exercise.",
          "It started suddenly and is extremely painful, followed a head injury, or comes with weakness or numbness, "
          "trouble speaking or walking, confusion, a seizure, loss of vision, or fever with a stiff neck.",
          "Inom og daghang tubig, pahuway ug relax, ayaw laktawi ang pagkaon, likayi ang dugay nga pagtan-aw sa "
          "screen ug ang alak.",
          "Dili maayo o nagkagrabe, balik-balik, naay pagsuka o problema sa mata o panan-aw, o mosamot kung mo-ubo, "
          "moduko o mag-ehersisyo.",
          "Kalit ug grabe kaayo, human nabagok ang ulo, o naay kaluya o pamamanhid, lisod isulti o ilakaw, kalibog, "
          "kombulsyon, nawala ang panan-aw, o hilanat nga naay tig-a nga liog."),
    entry("Fever", r"fever|high temperature|hilanat|gihilantan|lagnat", DENGUE,
          "Rest and drink plenty of fluids. Do not take ibuprofen or aspirin until a doctor has ruled out dengue.",
          "The fever does not improve, keeps rising or you feel very unwell. In the Philippines a fever should be "
          "checked for dengue, so see the clinic early.",
          "Severe belly pain, vomiting that will not stop, bleeding gums or nose, blood in vomit or stool, fast "
          "breathing, extreme weakness or restlessness, or pale cold skin. These can appear as the fever goes down.",
          "Pahuway ug inom og daghang tubig o duga. Ayaw pag-inom og ibuprofen o aspirin hangtod masiguro sa doctor "
          "nga dili dengue.",
          "Dili mawala o mosaka pa ang hilanat, o dili gyud maayo imong paminaw. Sa Pilipinas, ipa-check ang hilanat "
          "para sa dengue, busa adto dayon sa clinic.",
          "Grabe nga sakit sa tiyan, sige'g suka, nagdugo ang lagos o ilong, dugo sa suka o tae, paspas ang ginhawa, "
          "grabe nga kaluya o dili mahimutang, o luspad ug bugnaw ang panit. Mahimong mogawas kini samtang mokunhod "
          "ang hilanat."),
    entry("Cough", r"\bcough|\b(gi|gina|naga|nag)?-?ubo\b|inubo", NHS + "symptoms/cough/",
          "Rest, drink plenty of fluids, and stay home if you have a fever. Warm honey and lemon may soothe.",
          "It lasts more than 3 weeks, is very bad or quickly getting worse, you lose weight for no reason, or your "
          "immune system is weak.",
          "You find it hard to breathe, have chest pain or cough up blood.",
          "Pahuway, inom og daghang tubig, ug puyo sa balay kung naay hilanat. Makatabang ang init nga honey ug lemon.",
          "Molapas og 3 ka semana, grabe o paspas nga nagkagrabe, nagniwang nga walay hinungdan, o huyang ang "
          "resistensya.",
          "Lisod moginhawa, sakit ang dughan, o naay dugo sa pag-ubo."),
    entry("Sore throat", r"sore throat|throat (hurts|pain)|(sakit|masakit).{0,20}(tutunlan|totonlan|lalamunan)",
          NHS + "symptoms/sore-throat/",
          "Gargle warm salt water and spit it out, drink plenty of fluids, eat soft or cool food, rest and avoid smoke.",
          "It has not improved after a week, keeps coming back, comes with a high fever or signs of dehydration, or "
          "there is a lump in the mouth or neck.",
          "You cannot swallow, are drooling, have trouble breathing or a high-pitched sound when breathing.",
          "Mag-gargle og init-init nga tubig nga naay asin ug iluwa, inom og daghang tubig, kaon og humok o bugnaw "
          "nga pagkaon, pahuway ug likayi ang aso.",
          "Wala maayo human sa usa ka semana, balik-balik, naay taas nga hilanat o kakulang sa tubig, o naay bukol sa "
          "baba o liog.",
          "Dili makatulon, naglaway, lisod moginhawa o naay taghoy nga tingog sa pagginhawa."),
    entry("Diarrhoea or vomiting",
          r"diarr?h?o?ea|loose stool|vomit|throwing up|kalibang|nagsuka|ga-?suka|nagtatae|pagtatae|nagsusuka",
          NHS + "conditions/diarrhoea-and-vomiting/",
          "Sip water often (oral rehydration solution helps), eat when you can, avoid fatty or spicy food, fruit juice "
          "and soft drinks, and wash your hands often.",
          "You cannot keep fluids down, pass little or dark urine, there is blood in the stool, diarrhoea lasts over "
          "7 days or vomiting over 2 days.",
          "You vomit blood or something like coffee grounds, vomit is green, there is sudden severe head or belly pain, "
          "a stiff neck, confusion, trouble breathing or blue or grey lips.",
          "Inom og tubig nga hinay-hinay ug kanunay (makatabang ang oral rehydration solution), kaon kung kaya na, "
          "likayi ang tambok o halang nga pagkaon, juice ug soft drinks, ug kanunay manghunaw.",
          "Dili makapugong og tubig sa tiyan, gamay o itom-itom ang ihi, naay dugo sa tae, kalibanga nga molapas og 7 "
          "ka adlaw o suka nga molapas og 2 ka adlaw.",
          "Nagsuka og dugo o morag kape, berde ang suka, kalit nga grabe nga sakit sa ulo o tiyan, tig-a ang liog, "
          "naglibog, lisod moginhawa o asul o abuhon ang ngabil."),
    entry("Stomach ache",
          r"stomach ?(ache|pain|hurts)|tummy|abdominal pain|(sakit|labad|masakit).{0,20}ti?yan|ti?yan.{0,20}(sakit|masakit)",
          NHS + "symptoms/stomach-ache/",
          "Rest, drink water in small sips and notice what makes it better or worse. Ask a pharmacist before any medicine.",
          "It keeps coming back or does not go away, gets much worse, you might be pregnant, there is blood in the "
          "stool or unusual bleeding, or vomiting or diarrhoea continues for days.",
          "Sudden severe pain, vomiting blood, black sticky stool, cannot pee or pass stool or wind, or trouble breathing.",
          "Pahuway, inom og tubig hinay-hinay, ug timan-i unsay makapaayo o makapasamot. Pangutana sa pharmacist usa "
          "mag-inom og tambal.",
          "Balik-balik o dili mawala, nagkagrabe, posibleng buntis, naay dugo sa tae o lahi nga pagdugo, o pipila na "
          "ka adlaw ang suka o kalibanga.",
          "Kalit nga grabe nga sakit, nagsuka og dugo, itom ug papilit nga tae, dili makaihi, makalibang o makautot, "
          "o lisod moginhawa."),
    entry("Dizziness", r"dizz|light.?headed|vertigo|lipong|nahihilo", NHS + "symptoms/dizziness",
          "Lie down until it passes, get up slowly, rest, drink water, and do not drive or climb while dizzy.",
          "It does not go away or keeps returning, or comes with hearing, ringing or vision changes, headache, "
          "vomiting or a changed heartbeat.",
          "You faint or collapse, have weakness or numbness of the face, arm or leg, or trouble speaking.",
          "Higda hangtod mawala, hinay-hinay sa pagbangon, pahuway, inom og tubig, ug ayaw pagdrive o pagsaka "
          "samtang nalipong.",
          "Dili mawala o balik-balik, o naay kausaban sa pandungog o panan-aw, nag-ing-ing ang dalunggan, sakit sa "
          "ulo, suka o lahi ang pitik sa kasingkasing.",
          "Nakuyapan o natumba, naluya o namanhid ang nawong, bukton o tiil, o lisod mosulti."),
    entry("Period pain", r"period (pain|cramp)|menstrual|dysmenorr|(sakit|masakit).{0,20}puson|\bregla\b",
          NHS + "symptoms/period-pain/",
          "Use a warm compress or warm bath, gently massage the lower belly and back, and try light walking or stretching.",
          "Periods become more painful, heavy or irregular, pain stops your normal activities, or you bleed between "
          "periods.",
          "Pain is severe or worse than usual and does not ease, or you might be pregnant and have pain or bleeding.",
          "Butangi og init nga compress o maligo og init-init, hinay nga hilot sa puson ug likod, ug gaan nga lakaw "
          "o stretching.",
          "Mosamot ang sakit, modaghan o mausab ang regla, dili na ka makabuhat sa naandan, o magdugo taliwala sa regla.",
          "Grabe o lahi sa naandan ug dili mawala, o posibleng buntis ka nga naay sakit o pagdugo."),
]
BY_TITLE = {g["title"]: g for g in GUIDES}

CEBUANO = re.compile(r"\b(ako|akong|ko|nako|kaayo|sakit|labad|naa|nga|ug|og|unsa|dili|wala|gani|kay|imong|ka|"
                     r"adlaw|hilanat|kalibang|lipong|tiyan|ubo)\b", re.IGNORECASE)


def matching(text):
    return [g for g in GUIDES if g["words"].search(text)][:2]


def card(g, text):
    """The guide as the patient reads it, in Bisaya if they wrote in Bisaya."""
    ceb = bool(CEBUANO.search(text))
    heads = (("Mahimo karon", "Magpatan-aw sa doctor kung", "Adto dayon sa emergency (911) kung") if ceb else
             ("Safe to do now", "See a doctor if", "Get emergency help (911) if"))
    return g["title"] + "\n" + "\n".join(f"\n{h}:\n{t}" for h, t in zip(heads, g["ceb" if ceb else "en"]))


def reference(guides):
    """The same facts, given to the AI so it does not rely on its memory."""
    return "\n".join(f"[{g['title']}] Safe self-care: {g['en'][0]} See a doctor if: {g['en'][1]} "
                     f"Emergency if: {g['en'][2]}" for g in guides)


MEDICINES = ["paracetamol", "acetaminophen", "biogesic", "ibuprofen", "advil", "medicol", "mefenamic", "dolfenal",
             "aspirin", "naproxen", "amoxicillin", "amoxiclav", "azithromycin", "cefalexin", "antibiotic",
             "loperamide", "diatabs", "neozep", "bioflu", "decolgen", "solmux", "carbocisteine", "cetirizine",
             "loratadine", "antihistamine", "omeprazole", "antacid", "kremil", "buscopan", "hyoscine", "meclizine",
             "dimenhydrinate", "tramadol", "salbutamol"]
MEDICINES += [d[k].lower() for d in recognition.load_drugs() for k in ("name", "generic") if len(d.get(k) or "") > 4 and "rehydration" not in d[k].lower()]
GIVES_MEDICINE = re.compile(
    r"\b(" + "|".join(sorted({re.escape(m) for m in MEDICINES}, key=len, reverse=True)) + r")s?\b|"
    r"\d+\s?(mg|mcg|milligrams?|tablets?|capsules?|tableta|kapsula)\b", re.IGNORECASE)

NO_MEDICINE = ("Dili ko makahatag og tambal o dosage. Pangutana sa pharmacist, nurse o doctor, o i-press ang "
               "Request a Doctor.\n\nI cannot recommend a medicine or dose. Please ask a pharmacist, nurse or doctor, "
               "or press Request a Doctor.")
