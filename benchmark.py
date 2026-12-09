import csv
import os
import statistics
import time

import recognition

IMAGES = (".png", ".jpg", ".jpeg", ".webp")
ENOUGH = 30
GOOD = 0.10


def pairs(folder):
    found = []
    for name in sorted(os.listdir(folder)):
        stem, ext = os.path.splitext(name)
        text = os.path.join(folder, stem + ".txt")
        if ext.lower() in IMAGES and os.path.isfile(text):
            with open(text, encoding="utf-8") as f:
                found.append((os.path.join(folder, name), f.read().strip()))
    return found


def evaluate(folder, reader, pause=0.0, on_row=None):
    rows = []
    for path, truth in pairs(folder):
        row = {"file": os.path.basename(path), "characters": len(truth), "cer": None, "wer": None, "seconds": None, "error": ""}
        start = time.monotonic()
        try:
            guess = reader(path).get("raw_text", "")
            row["cer"], row["wer"] = recognition.cer_wer(truth, guess)
        except Exception as error:
            row["error"] = str(error)[:200]
        row["seconds"] = round(time.monotonic() - start, 1)
        rows.append(row)
        if on_row:
            on_row(row)
        if pause:
            time.sleep(pause)
    return rows


def summarize(cers, wers=None, failed=0):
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
