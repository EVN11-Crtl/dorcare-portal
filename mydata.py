"""A person's right over their own data (RA 10173): get a copy, and have it erased.

Download: one zip with everything the portal holds about the person (a readable data.json, plus the files and
photo they uploaded). Passwords, sign-in secrets and QR keys are never in it.

Erase: the account is closed and the personal details, uploaded files, chats, notifications and device
registrations are deleted for good. What the clinic must keep as its own medical records stays, under
"Erased account" with no name or contact details: consultations, issued medical certificates and
e-prescriptions, and clinic visit times. `flask purge-erased --years N` deletes those too once the
retention period has passed. Doctors, nurses and administrators cannot be erased this way.
"""
import io
import json
import os
import secrets
import zipfile
from datetime import timedelta

import click
from flask import flash, g, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import generate_password_hash

import clock

ASK = "ERASE"
SECRET = {"password", "totp_nonce", "totp_last", "totp_on", "recovery", "qr_token", "token", "seal"}  # never exported
KEPT = ("consultations (visit notes, vital signs, medicines given), issued medical certificates and "
        "e-prescriptions, and the times you visited the clinic")


def plain(row, drop=()):
    """A database row as a dict a person can read: no secrets, no raw bytes."""
    return {k: row[k] for k in row.keys() if k not in SECRET and k not in drop
            and not isinstance(row[k], (bytes, bytearray, memoryview))}


def safe_name(text):
    keep = "".join(c if c.isalnum() or c in "._- " else "_" for c in os.path.basename(text or ""))
    return keep.strip(" .")[:80] or "file"


def photo_extension(data):
    return "jpg" if data[:2] == b"\xff\xd8" else "png" if data[:4] == b"\x89PNG" else "bin"


def register(app, h):
    data_dir = app.config["DATA_DIR"]
    uploads = os.path.join(data_dir, "uploads")

    def stamp():
        return clock.now().strftime("%Y-%m-%d %H:%M:%S")

    def copy_of(uid):
        """(data, files): the JSON-ready record and [(name in the zip, path on disk)]."""
        files = []

        def rows(sql, *args, drop=()):
            return [plain(r, drop) for r in h.q(sql, *args)]

        def with_files(table, label, found):
            for r in found:
                if r.get("file") and os.path.isfile(os.path.join(uploads, os.path.basename(r["file"]))):
                    name = f"files/{label}-{r['id']}-{safe_name(r.get('original') or r['file'])}"
                    files.append((name, os.path.join(uploads, os.path.basename(r["file"]))))
                    r["file_in_this_zip"] = name
                r.pop("file", None)
            return found

        profile = plain(h.one("SELECT * FROM users WHERE id=?", uid), drop=("signature", "photo"))
        data = {
            "about_this_file": "A copy of the information DOrCare (DOrSU Health and Wellness) holds about you.",
            "made_on": stamp(),
            "profile": profile,
            "consultations": rows(
                "SELECT v.*, s.name AS seen_by FROM visits v LEFT JOIN users s ON s.id=v.staff_id "
                "WHERE v.user_id=? ORDER BY v.id", uid, drop=("staff_id", "updated_by")),
            "medicines_given": rows(
                "SELECT d.visit_id, m.name AS medicine, d.qty AS quantity, d.created FROM dispenses d "
                "JOIN medicines m ON m.id=d.medicine_id JOIN visits v ON v.id=d.visit_id WHERE v.user_id=? "
                "ORDER BY d.id", uid),
            "laboratory_results": with_files("labs", "laboratory", rows(
                "SELECT * FROM labs WHERE user_id=? ORDER BY id", uid, drop=("reviewer_id", "intake_by", "stage_by"))),
            "prescription_uploads": with_files("prescriptions", "prescription", rows(
                "SELECT * FROM prescriptions WHERE user_id=? ORDER BY id", uid,
                drop=("reviewer_id", "intake_by", "stage_by", "edited_by"))),
            "medical_certificates": rows("SELECT * FROM certs WHERE user_id=? ORDER BY id", uid,
                                         drop=("reviewer_id", "intake_by", "stage_by")),
            "e_prescriptions": rows("SELECT e.id, e.data, e.created, e.revoked_at, e.revoke_reason FROM erx e "
                                    "WHERE e.user_id=? ORDER BY e.id", uid),
            "clinic_visits": rows("SELECT purpose, time_in, time_out FROM attendance WHERE user_id=? ORDER BY id", uid),
            "health_chats": [{**plain(c, drop=("doctor_id",)),
                              "messages": rows("SELECT sender, body, created FROM chat_messages WHERE chat_id=? "
                                               "ORDER BY id", c["id"])}
                             for c in h.q("SELECT * FROM chats WHERE user_id=? ORDER BY id", uid)],
            "notifications": rows("SELECT text, created, read_at FROM notifications WHERE user_id=? ORDER BY id", uid),
            "activity": rows("SELECT action, created, ip FROM logs WHERE user_id=? ORDER BY id", uid)}
        return data, files

    def build_zip(uid):
        data, files = copy_of(uid)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("data.json", json.dumps(data, indent=2, ensure_ascii=False, default=str))
            for name, path in files:
                try:
                    z.write(path, name)
                except OSError:
                    pass  # a file lost from the disk is simply not in the copy
            photo = h.one("SELECT photo FROM users WHERE id=?", uid)["photo"]
            if photo:
                photo = bytes(photo)
                z.writestr(f"photo.{photo_extension(photo)}", photo)
        out.seek(0)
        return out

    def erase(uid):
        """Close the account and delete the personal data. Returns the number of files removed."""
        conn = h.db()
        found = {t: [r["file"] for r in h.q(f"SELECT file FROM {t} WHERE user_id=?", uid) if r["file"]]
                 for t in ("labs", "prescriptions")}
        with conn:
            for kind, table in (("lab", "labs"), ("prescription", "prescriptions")):  # staff alerts about them
                conn.execute(f"DELETE FROM notifications WHERE kind=? AND rid IN (SELECT id FROM {table} WHERE user_id=?)",
                             (kind, uid))
            conn.execute("DELETE FROM notifications WHERE kind='chat' AND rid IN (SELECT id FROM chats WHERE user_id=?)", (uid,))
            for sql in ("DELETE FROM notifications WHERE user_id=?", "DELETE FROM push_subs WHERE user_id=?",
                        "DELETE FROM sessions WHERE user_id=?", "DELETE FROM reset_tokens WHERE user_id=?",
                        "DELETE FROM email_tokens WHERE user_id=?", "DELETE FROM problem_reports WHERE user_id=?",
                        "DELETE FROM chat_messages WHERE chat_id IN (SELECT id FROM chats WHERE user_id=?)",
                        "DELETE FROM chats WHERE user_id=?",
                        "DELETE FROM revisions WHERE prescription_id IN (SELECT id FROM prescriptions WHERE user_id=?)",
                        "DELETE FROM prescriptions WHERE user_id=?", "DELETE FROM labs WHERE user_id=?"):
                conn.execute(sql, (uid,))
            conn.execute(
                "UPDATE users SET name='Erased account', email=?, id_number=?, password=?, course='', license='', "
                "signature=NULL, active=0, phone='', birthdate='', sex='', address='', department='', "
                "blood_type='', allergies='', emergency_name='', emergency_phone='', photo=NULL, qr_token=?, "
                "totp_nonce='', totp_on=0, totp_last=0, recovery='', email_alerts=0, sms_alerts=0, verified=0, "
                "email_ok=1, erased_at=? WHERE id=?",
                (f"erased-{uid}@erased.invalid", f"erased-{uid}", generate_password_hash(secrets.token_hex(32)),
                 secrets.token_urlsafe(18), stamp(), uid))
        removed = 0
        for names in found.values():
            for name in names:
                try:
                    os.remove(os.path.join(uploads, os.path.basename(name)))
                    removed += 1
                except OSError:
                    pass  # already gone
        return removed

    h.erase_account = erase

    def patient_only():
        if g.user["role"] not in h.patient_roles:
            return False
        return True

    @app.route("/account/my-data")
    @h.need()
    def my_data():
        return render_template("my_data.html", ask=ASK, kept=KEPT, can=patient_only(),
                               counts={"visits": h.one("SELECT COUNT(*) n FROM visits WHERE user_id=?", g.user["id"])["n"]})

    @app.post("/account/my-data/download")
    @h.need(*h.patient_roles)
    def my_data_download():
        if not h.limits.allow(("export", g.user["id"]), 3, 3600):
            flash("You downloaded your data several times already. Please try again in an hour.")
            return redirect(url_for("my_data"))
        refused = h.confirm_password(request.form.get("password", ""))
        if refused:
            flash("Wrong password. Nothing was downloaded." if refused == "wrong" else refused)
            return redirect(url_for("my_data"))
        out = build_zip(g.user["id"])
        h.log(g.user["id"], "Downloaded a copy of their own data")
        return send_file(out, mimetype="application/zip", as_attachment=True,
                         download_name=f"my-dorcare-data-{clock.today().isoformat()}.zip")

    @app.post("/account/my-data/erase")
    @h.need(*h.patient_roles)
    def my_data_erase():
        f = request.form
        if f.get("phrase", "").strip().upper() != ASK or not f.get("sure"):
            flash(f"To erase your account, type {ASK} and tick the box.")
            return redirect(url_for("my_data"))
        refused = h.confirm_password(f.get("password", ""))
        if refused:
            flash("Wrong password. Your account was not erased." if refused == "wrong" else refused)
            return redirect(url_for("my_data"))
        uid = g.user["id"]
        h.log(uid, "Asked for their account and personal data to be erased")
        erase(uid)
        session.clear()
        flash("Your account and personal data were erased. You are signed out.")
        return redirect(url_for("login"))

    @app.cli.command("purge-erased")
    @click.option("--years", type=click.IntRange(min=0), required=True,
                  help="Delete the kept clinic records of erased accounts older than this many years.")
    @click.option("--dry-run", is_flag=True, help="Only count what would be deleted.")
    def purge_erased(years, dry_run):
        """Finish erasing accounts whose retention period is over."""
        cutoff = (clock.now() - timedelta(days=365 * years)).strftime("%Y-%m-%d %H:%M:%S")
        old = h.q("SELECT id FROM users WHERE erased_at IS NOT NULL AND erased_at!='' AND erased_at<=?", cutoff)
        steps = ("DELETE FROM dispenses WHERE visit_id IN (SELECT id FROM visits WHERE user_id=?)",
                 "DELETE FROM visits WHERE user_id=?", "DELETE FROM certs WHERE user_id=?",
                 "DELETE FROM erx WHERE user_id=?", "DELETE FROM attendance WHERE user_id=?",
                 "DELETE FROM logs WHERE user_id=?", "DELETE FROM users WHERE id=?")
        total = 0
        for r in old:
            if dry_run:
                total += 1
                continue
            try:
                with h.db() as conn:
                    for sql in steps:
                        conn.execute(sql, (r["id"],))
                total += 1
            except Exception as error:  # something still points at this account: leave it for next time
                click.echo(f"Account {r['id']} kept: {type(error).__name__}")
        click.echo(f"{total} erased account(s) {'would be' if dry_run else 'were'} removed completely "
                   f"(erased {years} or more years ago).")
