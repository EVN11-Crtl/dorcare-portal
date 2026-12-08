"""Why does the website not read with AI?  Put this file beside app.py, then run:

    python diagnose.py                  (made-up sample)
    python diagnose.py myphoto.jpg      (the photo that fails; sample or anonymised only)

It never prints your API key.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def text(*parts):
    try:
        with open(os.path.join(HERE, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def key_lines(path):
    found = []
    for line in text(path).lstrip("﻿").splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() in ("AI_API_KEY", "GROQ_API_KEY", "COHERE_API_KEY", "COHERE_MODEL", "AI_API_URL", "AI_MODEL"):
            value = value.strip().strip("\"'")
            if "KEY" in name:
                value = "ends in ..." + value[-4:] if value else "(empty)"
            found.append(f"{name.strip()}: {value}")
    return found


print("1. FOLDER:", HERE)
new = "Share with Clinic for Verification" in text("templates", "prescription.html") and "DOTENV" in text("ai_reader.py")
print("2. NEW CODE:", "yes" if new else "NO. This folder has an old copy. Extract the newest zip and run from there.")

print("3. KEYS FOUND (a lower line wins over the ones above it):")
for label, path in (("   .env", ".env"), ("   instance/ai.env", os.path.join("instance", "ai.env"))):
    print(label, "->", key_lines(path) or ("file has no key line" if text(path) else "no such file"))
for name in ("AI_API_KEY", "GROQ_API_KEY", "COHERE_API_KEY", "COHERE_MODEL", "AI_API_URL", "AI_MODEL", "PORTAL_DATA"):
    if os.environ.get(name):
        shown = "ends in ..." + os.environ[name][-4:] if "KEY" in name else os.environ[name]
        print("   Windows/PowerShell variable", name, "->", shown)
if os.path.exists(os.path.join(HERE, ".env.txt")):
    print("   WARNING: you have .env.txt. Rename it to .env")

print("4. LAST UPLOADS in the website database:")
data_dir = os.environ.get("PORTAL_DATA") or os.path.join(HERE, "instance")
try:
    import database
    store = database.Database(data_dir, database.saved_url(data_dir))
    print("   kind:", "Supabase (cloud)" if store.cloud else "file on this computer")
    if not store.cloud and not os.path.exists(store.path):
        print("   no database here. The website is running from another folder or server.")
    else:
        con = store.connect()
        rows = con.execute("SELECT id, created, ai_state, engine, ai_note FROM prescriptions "
                           "ORDER BY id DESC LIMIT 5").fetchall()
        for rid, created, state, engine, note in rows:
            print(f"   #{rid} {created} | {state} | read by: {engine} | {note or 'no error'}")
        if not rows:
            print("   none")
        con.close()
except Exception as error:
    print("   could not read it:", error)

print("5. LIVE AI TEST:")
try:
    import ai_check
    import ai_reader
    state = ai_reader.status(fresh=True)
    print("  ", state["message"])
    if state["ok"]:
        photo = sys.argv[1] if len(sys.argv) > 1 else ai_check.sample()
        result = ai_reader.read_prescription(photo)
        print("   WORKS. Medicines read:", [i["medicine"] for i in result["items"]])
except Exception as error:
    print("   FAILED:", type(error).__name__, error)
