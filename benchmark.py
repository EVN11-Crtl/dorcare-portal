"""Measuring how well the AI reader works, with numbers instead of impressions.

Two ways to get numbers:
1. Live: every time a doctor types what a prescription really says ("transcription") while verifying it, the
   portal stores the character and word error rates. The Evaluation page shows them, and they download as CSV.
2. Offline: put prescription photos in a folder, each next to a text file with the doctor's transcription
   (rx01.png + rx01.txt), then run:  flask --app app benchmark FOLDER
   It reads every photo with the AI, compares with the text, and saves a CSV plus a summary.

CER = character error rate, WER = word error rate. 0% is perfect. Lower is better.
"""
import csv
import os
import statistics
import time

import recognition

IMAGES = (".png", ".jpg", ".jpeg", ".webp")
ENOUGH = 30  # fewer samples than this say very little
GOOD = 0.10  # a reading within 10% of the doctor's text is useful to a clinician


def pairs(folder):
    """(photo, transcription) for every photo that has a text file with the same name."""
    found = []
    for name in sorted(os.listdir(folder)):
        stem, ext = os.path.splitext(name)
        text = os.path.join(folder, stem + ".txt")
        if ext.lower() in IMAGES and os.path.isfile(text):
            with open(text, encoding="utf-8") as f:
                found.append((os.path.join(folder, name), f.read().strip()))
    return found


def evaluate(folder, reader, pause=0.0, on_row=None):
    """Reads each photo with `reader(path) -> {"raw_text": ...}` and compares it with the doctor's text."""
    rows = []
    for path, truth in pairs(folder):
        row = {"file": os.path.basename(path), "characters": len(truth), "cer": None, "wer": None, "seconds": None, "error": ""}
        start = time.monotonic()
        try:
            guess = reader(path).get("raw_text", "")
            row["cer"], row["wer"] = recognition.cer_wer(truth, guess)
        except Exception as error:  # one bad photo must not stop the run
            row["error"] = str(error)[:200]
        row["seconds"] = round(time.monotonic() - start, 1)
        rows.append(row)
        if on_row:
            on_row(row)
        if pause:
            time.sleep(pause)
    return rows


def summarize(cers, wers=None, failed=0):
    """Plain numbers and a plain-language verdict for a list of error rates (fractions)."""
    n = len(cers)
    out = {"n": n, "failed": failed, "enough": n >= ENOUGH}
    if not n:
        out["verdict"] = "No samples yet."
        return out
    out["cer"] = statistics.mean(cers)
    out["cer_median"] = statistics.median(cers)
    out["good"] = sum(1 for c in cers if c <= GOOD) / n
    if wers:
        out["wer"] = statistics.mean(wers)
    if not out["enough"]:
        out["verdict"] = f"Only {n} sample{'s' if n != 1 else ''}. Collect at least {ENOUGH} before trusting these numbers."
    else:
        out["verdict"] = (f"{out['good']:.0%} of the readings were within {GOOD:.0%} of what the doctor wrote. "
                          "The rest need a clinician's correction, which is why every reading is checked.")
    return out


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "characters", "cer_percent", "wer_percent", "seconds", "error"])
        for r in rows:
            w.writerow([r["file"], r["characters"], "" if r["cer"] is None else round(r["cer"] * 100, 1),
                        "" if r["wer"] is None else round(r["wer"] * 100, 1), r["seconds"], r["error"]])
