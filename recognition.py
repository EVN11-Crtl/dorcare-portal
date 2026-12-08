"""Prescription photo recognition: enhance -> OCR -> structure.

The output is a DRAFT. A clinician must verify it before the patient sees it.
To use a better handwriting model, replace run_ocr() and keep its return shape.
"""
import csv
import difflib
import os
import re

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps

# the usual Windows install folder, for computers where PATH was not set
_WINDOWS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
if os.path.exists(_WINDOWS):
    pytesseract.pytesseract.tesseract_cmd = _WINDOWS

DRUG_FILE = os.path.join(os.path.dirname(__file__), "data", "drugs.csv")

FREQUENCY = {
    "od": "once a day", "qd": "once a day", "bid": "twice a day",
    "tid": "three times a day", "qid": "four times a day",
    "hs": "at bedtime", "prn": "as needed", "stat": "immediately",
    "q4h": "every 4 hours", "q6h": "every 6 hours",
    "q8h": "every 8 hours", "q12h": "every 12 hours",
}
INSTRUCTION = {"ac": "before meals", "pc": "after meals", "po": "by mouth"}
STRENGTH = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|mcg|ml|g|iu|%)(?![a-z])", re.I)
PLAIN_FREQ = re.compile(
    r"(once|twice|thrice|\d+\s*(?:x|times))\s*(?:a|per)?\s*(?:day|daily)"
    r"|every\s*\d+\s*(?:hours?|hrs?)|at bedtime|as needed", re.I)
PLAIN_NOTE = re.compile(
    r"(?:before|after|with)\s+(?:meals?|food|breakfast|lunch|dinner)"
    r"|for\s+\d+\s*(?:days?|weeks?)", re.I)


def load_drugs():
    with open(DRUG_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def preprocess(path):
    """Remove shadows, boost contrast and deskew a photographed page."""
    img = ImageOps.exif_transpose(Image.open(path)).convert("L")
    gray = np.array(img)
    longest = max(gray.shape)
    if longest < 1600 or longest > 3000:
        s = (1600 if longest < 1600 else 3000) / longest
        gray = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    # divide by the estimated background to flatten shadows
    background = cv2.medianBlur(cv2.dilate(gray, np.ones((7, 7), np.uint8)), 31)
    flat = cv2.divide(gray, background, scale=255)
    flat = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8)).apply(flat)
    return deskew(flat)


def deskew(gray):
    """Pick the small rotation that makes text rows sharpest."""
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    small = cv2.resize(ink, None, fx=0.35, fy=0.35)

    def rotate(a, angle, border):
        h, w = a.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        return cv2.warpAffine(a, m, (w, h), borderValue=border)

    def score(angle):
        return float(np.var(rotate(small, angle, 0).sum(axis=1)))

    best = max(np.arange(-10, 10.5, 0.5), key=score)
    return gray if abs(best) < 0.5 else rotate(gray, float(best), 255)


def run_ocr(image):
    """Return [(line_text, mean_confidence_0_to_100), ...]."""
    d = pytesseract.image_to_data(image, lang="eng", config="--psm 6",
                                  output_type=pytesseract.Output.DICT, timeout=60)
    lines = {}
    for i, word in enumerate(d["text"]):
        conf = float(d["conf"][i])
        if word.strip() and conf >= 0:
            key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
            lines.setdefault(key, []).append((word.strip(), conf))
    return [(" ".join(w for w, _ in v), sum(c for _, c in v) / len(v))
            for _, v in sorted(lines.items())]


def match_drug(line, drugs):
    """Best fuzzy dictionary match in a line: (drug, score) or (None, 0)."""
    words = re.findall(r"[A-Za-z][A-Za-z\-]+", line)
    best, best_score = None, 0.0
    for drug in drugs:
        n = len(drug["name"].split())
        for i in range(len(words) - n + 1):
            cand = " ".join(words[i:i + n]).lower()
            if len(cand) < 4:
                continue
            s = difflib.SequenceMatcher(None, cand, drug["name"].lower()).ratio()
            if s > best_score:
                best, best_score = drug, s
    return (best, best_score) if best_score >= 0.78 else (None, 0.0)


def expand(text, table):
    found = []
    for token in re.findall(r"[a-z0-9\.]+", text.lower()):
        key = token.replace(".", "")
        if key in table and table[key] not in found:
            found.append(table[key])
    return found


def parse(lines, drugs=None):
    drugs = drugs or load_drugs()
    items = []
    for text, conf in lines:
        drug, score = match_drug(text, drugs)
        strength = STRENGTH.search(text)
        freq = [m.group(0).lower() for m in PLAIN_FREQ.finditer(text)] + expand(text, FREQUENCY)
        notes = [m.group(0).lower() for m in PLAIN_NOTE.finditer(text)] + expand(text, INSTRUCTION)
        if drug:
            items.append({
                "medicine": drug["name"], "generic": drug["generic"],
                "dosage": strength.group(0) if strength else "",
                "frequency": ", ".join(dict.fromkeys(freq)),
                "instructions": ", ".join(dict.fromkeys(notes)),
                "confidence": round(score * conf), "source": text,
            })
        elif items and (freq or notes) and not strength:
            # a "Sig:" line belongs to the medicine above it
            for field, extra in (("frequency", freq), ("instructions", notes)):
                old = [p for p in items[-1][field].split(", ") if p]
                items[-1][field] = ", ".join(dict.fromkeys(old + extra))
    return items


def recognize(path):
    lines = run_ocr(preprocess(path))
    return {"raw_text": "\n".join(t for t, _ in lines), "items": parse(lines)}


def error_rate(truth, guess):
    """Levenshtein distance over len(truth). Pass strings (CER) or word lists (WER)."""
    if not truth:
        return 0.0 if not guess else 1.0
    prev = list(range(len(guess) + 1))
    for i, a in enumerate(truth, 1):
        cur = [i]
        for j, b in enumerate(guess, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a != b)))
        prev = cur
    return prev[-1] / len(truth)


def cer_wer(truth, guess):
    t, g = " ".join(truth.lower().split()), " ".join(guess.lower().split())
    return error_rate(t, g), error_rate(t.split(), g.split())
