"""Turns the fields of one medicine into words a patient understands.

The sentence is built from the saved fields, not written by the AI, so a correction by staff
changes it too, and nothing is added that is not in a field.
"""
import re

CODES = {"od": "once a day", "qd": "once a day", "bid": "twice a day", "tid": "three times a day",
         "qid": "four times a day", "hs": "at bedtime", "prn": "only when needed", "stat": "immediately",
         "q4h": "every 4 hours", "q6h": "every 6 hours", "q8h": "every 8 hours", "q12h": "every 12 hours",
         "ac": "before meals", "pc": "after meals", "po": "by mouth", "sig": "directions",
         "cap": "capsule", "caps": "capsules", "tab": "tablet", "tabs": "tablets", "syr": "syrup",
         "susp": "suspension (shake before use)", "gtt": "drop", "gtts": "drops",
         "rect": "in the rectum", "pr": "in the rectum", "sl": "under the tongue", "top": "on the skin",
         "im": "into a muscle", "iv": "into a vein", "qhs": "every night at bedtime",
         "qam": "every morning", "qpm": "every evening", "supp": "suppository", "ung": "ointment",
         "soln": "solution", "inj": "injection", "q.d": "once a day", "b.i.d": "twice a day",
         "t.i.d": "three times a day", "q.i.d": "four times a day"}
NUMBERS = {"i": "one", "ii": "two", "iii": "three", "iv": "four", "v": "five"}


def spell_out(text):
    """Writes every short code in a field in full words, so the patient never has to decode it.

    Only known codes change; any other word stays exactly as it was written.
    """
    text = str(text or "")
    if not text:
        return text
    first_upper = text[0].isupper()
    text = re.sub(r"\bprn\s+(?!for\b)([A-Za-z]+)", r"only when needed for \1", text, flags=re.I)

    def code(match):
        key = match.group(0).lower().replace(".", "")
        return CODES.get(key, match.group(0))

    def counted(match):  # "i HS" is one at bedtime
        word = match.group(2)
        return f"{NUMBERS[match.group(1).lower()]} {CODES.get(word.lower().replace('.', ''), word)}"

    codes_re = "|".join(sorted((re.escape(k) for k in CODES), key=len, reverse=True))
    text = re.sub(rf"\b(iii|ii|i)\s+({codes_re})\b", counted, text, flags=re.I)
    text = re.sub(rf"(?<![A-Za-z0-9])({codes_re})(?![A-Za-z0-9])", code, text, flags=re.I)
    text = re.sub(r"^#\s*(\d+)", r"\1", text)
    text = re.sub(r"\bIn in the\b", "In the", text)
    text = re.sub(r"\b(in|In) in the\b", r"\1 the", text)
    return text[0].upper() + text[1:] if first_upper else text


def sentence(item):
    """How to take it, or "" when no direction was read."""
    get = lambda key: str(item.get(key) or "").strip().rstrip(".")
    # each part sits in the middle of a sentence, so "Three times a day" reads "three times a day"
    low = lambda t: t[0].lower() + t[1:] if len(t) > 1 and t[0].isupper() and t[1].islower() else t
    amount, route, often, when, long = (low(get(k)) for k in ("amount", "route", "frequency", "timing", "duration"))
    if not any((amount, often, when, long)):
        return ""
    kind = f"{get('form')} {route}".lower()
    if re.search(r"cream|ointment|gel|lotion|skin", kind):
        verb = "Apply"
    elif re.search(r"drop|eye|ear|nose|nasal|inhal|puff|inject", kind):
        verb = "Use"
    else:
        verb = "Take"
    words = f"{verb} {amount or 'it'}" + (f" {route}" if route else "")
    if long and not long.lower().startswith(("for ", "until ")):
        long = "for " + long
    return ", ".join(p for p in (words, often, when, long) if p) + "."


def codes(item):
    """Meanings of the short codes in the line as it was written."""
    found = {}
    for token in re.findall(r"[A-Za-z][A-Za-z0-9.]*", str(item.get("written") or "")):
        key = token.lower().replace(".", "")
        if key == "od" and "eye" in str(item).lower():
            continue  # OD can also mean "right eye"
        if key in CODES:
            found.setdefault(key, f"{token.rstrip('.')} = {CODES[key]}")
    return list(found.values())
