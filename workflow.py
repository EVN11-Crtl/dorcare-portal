"""One status workflow for every submission, and clinician editing of AI drafts."""
import json
import re

from flask import abort, flash, g, redirect, request, url_for

import ai_reader
import notify
import recognition

STAGES = ("pending", "wrong", "completed")
KINDS = {"prescription": ("prescriptions", "prescription"), "lab": ("labs", "lab"),
         "certificate": ("certs", "cert")}
FIELDS = ai_reader.DETAILS
REMARKS_NEEDED = "Write Status Notes / Remarks before changing the status."
NAMES = {"prescription": "Prescription Upload", "lab": "Laboratory Result", "certificate": "Medical Certificate"}
# wording saved by earlier versions, at the start of a log line or notification only
OLD_NAME = re.compile(r"^((?:New |Your |Waiting: )?)(laboratory result|lab result|lab|certificate request|"
                      r"certificate)(?= #\d)", re.IGNORECASE)


def full_names(text):
    """Show saved history with the full category names, without rewriting the stored record."""
    return OLD_NAME.sub(lambda m: m[1] + NAMES["lab" if m[2].lower().startswith("lab") else "certificate"], text or "")


def label(kind, stage):
    if stage == "wrong":
        return "Wrong Prescription" if kind == "prescription" else "Wrong Submission"
    return stage.title()


def choices(kind, role):
    """Status buttons that work for this role on the simple status card.

    Clinic staff complete a prescription from its medicine form and a doctor completes a
    certificate from the certificate form. The admin can close any item as Completed, which is
    not a clinical check, releases no medicines and creates no certificate.
    """
    if (kind == "lab" and role in ("admin", "doctor", "nurse")) or (kind != "lab" and role == "admin"):
        return ("completed", "pending", "wrong")
    return ("pending", "wrong")


def set_stage(h, kind, rid, stage, note):
    """Change one submission. Returns an error message, or None on success."""
    table = KINDS[kind][0]
    row = h.one(f"SELECT * FROM {table} WHERE id=?", rid)
    role = g.user["role"]
    if not row or (kind == "prescription" and not row["shared_at"]):
        abort(404)
    if kind == "prescription" and row["ai_state"] == "running":
        return "The photo is still being read."
    if stage not in choices(kind, role):
        return "That status is not available to you here."
    if kind == "certificate" and row["status"] in ("approved", "revoked"):
        return "This certificate was already issued. The doctor can revoke it instead."
    if kind == "certificate" and not note:
        return REMARKS_NEEDED

    changes = {"stage": stage, "stage_note": note, "stage_by": g.user["id"], "stage_at": h.now(),
               "status": "pending"}
    if stage == "completed" and role == "admin" and kind != "certificate":
        del changes["status"]  # keep whatever a clinician had or had not checked
    elif stage == "completed" and role != "admin":
        changes.update(status="reviewed", reviewer_id=g.user["id"], reviewed=h.now())
        if role == "doctor" and note:
            changes.update(feedback=note, stage_note="")  # shown as the doctor's feedback
        elif "feedback" in row.keys() and row["feedback"]:
            del changes["reviewer_id"], changes["reviewed"]  # the feedback stays signed by its writer
    elif stage == "wrong" and kind == "certificate":
        changes.update(status="rejected", remarks=note, reviewer_id=g.user["id"], reviewed=h.now())
    different = stage != row["stage"] or note not in ("", row["stage_note"] or "")
    h.run(f"UPDATE {table} SET {','.join(c + '=?' for c in changes)} WHERE id=?", *changes.values(), rid)
    h.log(row["user_id"], f"{NAMES[kind]} #{rid} marked {label(kind, stage)}" + (f": {note[:120]}" if note else ""))
    if different:
        notify.changed(h, kind, rid, row["user_id"], words(kind, stage))
    return None


def words(kind, stage):
    return {"pending": "pending", "completed": "completed"}.get(stage, f"marked {label(kind, stage)}")


def current_items(row):
    return json.loads(row["items"] or "null") if row["items"] else json.loads(row["draft"] or "[]")


def describe(before, after):
    """Human-readable list of what a reviewer changed, matching rows by their AI position."""
    old = {item.get("origin"): item for item in before}
    changes, kept = [], set()
    for item in after:
        previous = old.get(item.get("origin")) if item.get("origin") is not None else None
        if previous is None:
            changes.append(f"Added {item['medicine']}")
            continue
        kept.add(item["origin"])
        for field in FIELDS:
            a, b = previous.get(field, ""), item.get(field, "")
            if a != b:
                changes.append(f"{item['medicine']}: {field} changed from “{a or 'blank'}” to “{b or 'blank'}”")
    changes += [f"Removed {i.get('medicine') or 'an unread line'}" for k, i in old.items() if k not in kept]
    return changes


def form_items(form):
    """The medicines typed in the editor. Lines without a name are dropped."""
    columns = [form.getlist(f) for f in FIELDS]
    origins = form.getlist("origin")
    items = []
    for n, name in enumerate(columns[0]):
        if name.strip():
            item = {f: (c[n] if n < len(c) else "").strip()[:200] for f, c in zip(FIELDS, columns)}
            origin = origins[n] if n < len(origins) else ""
            item["origin"] = int(origin) if origin.isascii() and origin.isdigit() and len(origin) < 6 else None
            items.append(item)
    return items


def correct_reading(h, row):
    """The office fixes what the AI read. This is not a clinical check and releases nothing as checked."""
    rid, form = row["id"], request.form
    if row["reviewer_id"] or row["status"] != "pending":
        abort(409)
    items = form_items(form)
    changes = describe(current_items(row), items)
    if not changes:
        flash("Nothing was changed.")
        return None
    h.run("UPDATE prescriptions SET items=?,edited_by=?,edited_at=? WHERE id=?",
          json.dumps(items), g.user["id"], h.now(), rid)
    h.run("INSERT INTO revisions(prescription_id,editor_id,action,changes,items,created) "
          "VALUES(?,?,?,?,?,?)", rid, g.user["id"], "correct", json.dumps(changes), json.dumps(items), h.now())
    h.log(row["user_id"], f"Prescription #{rid} corrected by the clinic office")
    notify.changed(h, "prescription", rid, row["user_id"], "updated")
    flash("Correction saved.")
    return None


def review_prescription(h, row):
    """Handle the clinician's editor. Buttons: complete, pending or wrong."""
    rid, form = row["id"], request.form
    action = form.get("action")
    if action not in ("complete", "pending", "wrong"):
        abort(400)
    items = form_items(form)
    truth = form.get("truth", "").strip()[:5000]
    draft = json.loads(row["draft"] or "[]")
    changes = describe(current_items(row), items)
    edited = bool(row["edited_at"] or describe(draft, items))
    status = "verified" if action == "complete" else "pending"
    stage = {"complete": "completed", "pending": "pending", "wrong": "wrong"}[action]
    cer, wer = recognition.cer_wer(truth, row["raw_text"]) if truth else (row["cer"], row["wer"])
    h.run("UPDATE prescriptions SET items=?,truth=?,cer=?,wer=?,status=?,stage=?,"
          "stage_note=?,reviewer_id=?,reviewed=?,edited_by=?,edited_at=? WHERE id=?",
          json.dumps(items), truth or row["truth"], cer, wer, status, stage,
          "", g.user["id"], h.now() if action != "pending" else None,
          (g.user["id"] if changes else row["edited_by"]) if edited else None,
          (h.now() if changes else row["edited_at"]) if edited else None, rid)
    h.run("INSERT INTO revisions(prescription_id,editor_id,action,changes,items,created) "
          "VALUES(?,?,?,?,?,?)", rid, g.user["id"], action, json.dumps(changes), json.dumps(items), h.now())
    said = {"complete": "completed", "pending": "saved as pending", "wrong": "marked Wrong Prescription"}[action]
    h.log(row["user_id"], f"Prescription #{rid} {said} by clinic")
    # a hidden pending edit is not news for the patient; a status change or a release is
    what = {"complete": "completed", "pending": "pending", "wrong": "a Wrong Prescription"}[action]
    tell = action != "pending" or row["stage"] != "pending"
    notify.changed(h, "prescription", rid, row["user_id"], what, tell_patient=tell)
    flash({"complete": "Completed and released to the patient.",
           "pending": "Saved as pending. The patient cannot see your changes yet.",
           "wrong": "Marked Wrong Prescription. The patient has been told."}[action])
    return None


def register(app, h):
    @app.post("/records/<kind>/<int:rid>/status")
    @h.need("admin", "doctor", "nurse")
    def record_status(kind, rid):
        if kind not in KINDS:
            abort(404)
        stage = request.form.get("stage", "")
        note = "" if kind == "prescription" else request.form.get("note", "").strip()[:2000]
        error = set_stage(h, kind, rid, stage, note)
        flash(error or f"Saved: {label(kind, stage)}.")
        return redirect(url_for(KINDS[kind][1], rid=rid))
