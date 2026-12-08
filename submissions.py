"""Laboratory results, prescription uploads (the AI reader), medical certificates and the history page."""
import hmac
import io
import json
import os
import secrets
from datetime import date

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from PIL import Image

import ai_reader
import certificates
import clock
import notify
import recognition
import workflow
from settings import CLINIC_ROLES, PATIENT_ROLES


def register(app, h):
    q, one, run, log, need = h.q, h.one, h.run, h.log, h.need
    now, confirm_password, owned, listing, save_upload, serve = h.now, h.confirm_password, h.owned, h.listing, h.save_upload, h.serve
    may_submit, verify_url, seal, whole_user, reader, data_dir = h.may_submit, h.verify_url, h.seal, h.whole_user, h.reader, h.data_dir
    # ---- laboratory results ----
    @app.route("/labs", methods=["GET", "POST"])
    @need(*PATIENT_ROLES, *CLINIC_ROLES)
    def labs():
        if request.method == "POST":
            if g.user["role"] not in PATIENT_ROLES:
                abort(403)
            if not may_submit():
                return redirect(url_for("labs"))
            try:
                name, original = save_upload("file", ("pdf", "jpg", "png"))
                rid = run("INSERT INTO labs(user_id,test_type,note,file,original,created) VALUES(?,?,?,?,?,?)",
                          g.user["id"], request.form.get("test_type", "Other")[:60],
                          request.form.get("note", "")[:1000], name, original, now()).lastrowid
                log(g.user["id"], "Submitted a Laboratory Result")
                notify.submitted(h, "lab", rid)
                flash("Submitted. A nurse or doctor will review it.")
                return redirect(url_for("lab", rid=rid))
            except ValueError as e:
                flash(str(e))
            return redirect(url_for("labs"))
        return render_template("labs.html", **listing("labs"))

    @app.route("/labs/<int:rid>")
    @need()
    def lab(rid):
        row = owned("labs", rid)
        notify.opened(h, "lab", rid)
        if g.user["id"] != row["user_id"]:
            log(row["user_id"], f"Laboratory Result #{rid} viewed by {g.user['role']}")
        return render_template("lab.html", r=row)

    @app.route("/labs/<int:rid>/file")
    @need()
    def lab_file(rid):
        return serve(owned("labs", rid)["file"])

    # ---- prescriptions ----
    @app.route("/prescriptions", methods=["GET", "POST"])
    @need(*PATIENT_ROLES, *CLINIC_ROLES)
    def prescriptions():
        if request.method == "POST":
            if g.user["role"] not in PATIENT_ROLES:
                abort(403)
            if not may_submit():
                return redirect(url_for("prescriptions"))
            try:
                name, _ = save_upload("file", ("jpg", "png"))
            except ValueError as e:
                flash(str(e))
                return redirect(url_for("prescriptions"))
            rid = run("INSERT INTO prescriptions(user_id,file,raw_text,draft,ai_state,created,ai_ok) "
                      "VALUES(?,?,'','[]','running',?,1)", g.user["id"], name, now()).lastrowid
            log(g.user["id"], f"Uploaded prescription photo #{rid}")
            reader.submit(reader.prescription, rid, os.path.join(data_dir, "uploads", name))
            return redirect(url_for("prescription", rid=rid))
        return render_template("prescriptions.html", **listing("prescriptions"))

    @app.route("/prescriptions/<int:rid>", methods=["GET", "POST"])
    @need()
    def prescription(rid):
        row = owned("prescriptions", rid)
        notify.opened(h, "prescription", rid)
        typed = False
        if request.method == "POST":
            action = request.form.get("action")
            reread = action == "reread"
            # the owner may try the AI again while no clinician has touched the photo
            own = (reread and row["user_id"] == g.user["id"] and not row["reviewer_id"]
                   and row["stage"] == "pending")
            office = g.user["role"] == "admin" and action == "correct"
            if not (own or office or (g.user["role"] in CLINIC_ROLES and not reread)):
                abort(403)
            if row["ai_state"] == "running":
                abort(409)
            if reread:
                if row["edited_at"] or row["status"] != "pending":
                    abort(409)
                if not may_submit():
                    return redirect(url_for("prescription", rid=rid))
                run("UPDATE prescriptions SET ai_state='running', ai_note='', ai_ok=1 WHERE id=?", rid)
                log(row["user_id"], f"Prescription #{rid} sent to the AI again")
                reader.submit(reader.prescription, rid, os.path.join(data_dir, "uploads", row["file"]))
            elif action == "correct":
                if g.user["role"] != "admin":
                    abort(400)
                workflow.correct_reading(h, row)
            else:
                error = workflow.review_prescription(h, row)
                if error:
                    flash(error)
                    typed = True
            if not typed:
                return redirect(url_for("prescription", rid=rid))
        if g.user["id"] != row["user_id"]:
            log(row["user_id"], f"Prescription #{rid} viewed by {g.user['role']}")
        draft = json.loads(row["draft"] or "[]")
        for position, item in enumerate(draft):
            item.setdefault("origin", position)
        items = json.loads(row["items"]) if row["items"] else draft
        revisions = q("SELECT v.*, u.name editor FROM revisions v LEFT JOIN users u ON u.id=v.editor_id "
                      "WHERE v.prescription_id=? ORDER BY v.id DESC", rid)
        if typed:
            form = request.form
            items = workflow.form_items(form)
            row = dict(row, truth=form.get("truth", ""))
        if row["edited_at"] and not row["reviewer_id"]:  # office correction: keep the safety checks
            items = ai_reader.check_items([dict(i) for i in items], "ai")
        editor = one("SELECT name FROM users WHERE id=?", row["edited_by"]) if row["edited_by"] else None
        hard = ai_reader.how_many_unreadable(draft)
        return render_template("prescription.html", r=row, drugs=recognition.load_drugs(), draft=draft,
                               hard=hard, too_unclear=hard >= ai_reader.TOO_UNCLEAR, unreadable=ai_reader.unreadable,
                               items=items, original={i["origin"]: i for i in draft}, revisions=revisions,
                               editor=editor["name"] if editor else "")

    @app.post("/prescriptions/<int:rid>/share")
    @need()
    def prescription_share(rid):
        row = owned("prescriptions", rid)
        if row["user_id"] != g.user["id"]:
            abort(403)
        if row["ai_state"] == "running":
            abort(409)
        # the condition makes a double press share it, and tell the clinic, only once
        if run("UPDATE prescriptions SET shared_at=? WHERE id=? AND shared_at IS NULL", now(), rid).rowcount:
            log(g.user["id"], f"Shared Prescription #{rid} with the clinic")
            notify.submitted(h, "prescription", rid)
            flash("Shared with the clinic for verification.")
        return redirect(url_for("prescription", rid=rid))

    @app.route("/prescriptions/<int:rid>/state")
    @need()
    def prescription_state(rid):
        return {"state": owned("prescriptions", rid)["ai_state"]}

    @app.route("/prescriptions/<int:rid>/file")
    @need()
    def prescription_file(rid):
        return serve(owned("prescriptions", rid)["file"])

    # ---- medical certificates ----
    def name_changes(uid):
        return q("SELECT action, created FROM logs WHERE user_id=? AND action LIKE 'Changed name from %' "
                 "ORDER BY id DESC LIMIT 3", uid)

    @app.route("/certificates", methods=["GET", "POST"])
    @need(*PATIENT_ROLES, *CLINIC_ROLES)
    def certs():
        if request.method == "POST":
            if g.user["role"] not in PATIENT_ROLES:
                abort(403)
            purpose = request.form.get("purpose", "").strip()[:120]
            if purpose and may_submit():
                rid = run("INSERT INTO certs(user_id,purpose,details,created) VALUES(?,?,?,?)",
                    g.user["id"], purpose, request.form.get("details", "").strip()[:1000], now()).lastrowid
                log(g.user["id"], "Requested a Medical Certificate")
                notify.submitted(h, "certificate", rid)
                flash("Request sent to the clinic.")
                return redirect(url_for("cert", rid=rid))
            return redirect(url_for("certs"))
        return render_template("certs.html", **listing("certs"))

    @app.route("/certificates/<int:rid>", methods=["GET", "POST"])
    @need()
    def cert(rid):
        row = owned("certs", rid)
        notify.opened(h, "certificate", rid)
        if request.method == "POST":
            if g.user["role"] != "doctor":
                abort(403)
            action = request.form.get("action")
            remarks = request.form.get("remarks", "").strip()[:1200]
            back = redirect(url_for("cert", rid=rid))

            def again(message):
                flash(message)
                return render_template("cert.html", r=row, today=clock.today().isoformat(), link=None,
                                       renamed=name_changes(row["user_id"]))

            if action in ("approve", "reject", "revoke") and not remarks:
                return again(workflow.REMARKS_NEEDED)

            if action == "revoke" and row["status"] == "approved":
                status = "revoked"
                run("UPDATE certs SET status=?,stage='wrong',remarks=? WHERE id=?", status, remarks, rid)
            elif action == "reject" and row["status"] == "pending":
                status = "rejected"
                run("UPDATE certs SET status=?,stage='wrong',remarks=?,reviewer_id=?,reviewed=? WHERE id=?",
                    status, remarks, g.user["id"], now(), rid)
            elif action == "approve" and row["status"] == "pending":
                valid = request.form.get("valid_until", "")
                try:
                    until = date.fromisoformat(valid)
                    ok_date = until >= clock.today()
                    valid = until.isoformat()  # one spelling, so the expiry check can compare it
                except ValueError:
                    ok_date = False
                sign = bool(request.form.get("sign"))
                if not g.user["license"]:
                    return again("Your license number is missing. Ask the administrator to add it.")
                if sign and not g.user["has_signature"]:
                    return again("Add a signature under My signature, or complete without it.")
                refused = confirm_password(request.form.get("password", "")) if sign else ""
                if refused:
                    return again("Wrong password. The certificate was not signed." if refused == "wrong" else refused)
                if not ok_date:
                    return again("Choose a validity date that is today or later.")
                if request.form.get("patient_shown", row["patient"]) != row["patient"]:
                    return again("The patient's name changed while this page was open. Check it and try again.")
                status = "approved"
                token = secrets.token_urlsafe(16)
                data = json.dumps({
                    "number": f"MC-{clock.today().year}-{rid:05d}", "issued": clock.today().isoformat(),
                    "patient": row["patient"], "id_number": row["id_number"], "purpose": row["purpose"],
                    "course": row["course"] or "",
                    "findings": remarks, "valid_until": valid, "doctor": g.user["name"],
                    "license": g.user["license"], "signed": sign}, sort_keys=True)
                signature = whole_user()["signature"] if sign else b""
                if not certificates.fits(json.loads(data)):
                    return again("The findings are too long for a one-page certificate. Shorten them and sign again.")
                run("UPDATE certs SET status=?,stage='completed',stage_note='',remarks=?,data=?,signature=?,token=?,"
                    "seal=?,reviewer_id=?,reviewed=? "
                    "WHERE id=?", status, remarks, data, signature, token,
                    seal(data, signature, token), g.user["id"], now(), rid)
            else:
                return again("That action is not available for this certificate any more.")
            log(row["user_id"], f"Medical certificate #{rid} {status}")
            notify.changed(h, "certificate", rid, row["user_id"],
                           {"approved": "completed", "rejected": "a Wrong Submission",
                            "revoked": "revoked"}[status])
            flash({"approved": "Completed.", "rejected": "Saved: Wrong Submission.",
                   "revoked": "Certificate revoked."}[status])
            return back
        return render_template("cert.html", r=row, today=clock.today().isoformat(),
                               link=verify_url(row["token"]) if row["token"] else None,
                               renamed=name_changes(row["user_id"]))

    @app.route("/certificates/<int:rid>/pdf")
    @need()
    def cert_pdf(rid):
        row = owned("certs", rid)
        if row["status"] != "approved":
            abort(404)
        data = json.loads(row["data"])
        pdf = certificates.build_pdf(data, row["signature"], verify_url(row["token"]))
        log(row["user_id"], f"Downloaded medical certificate #{rid}")
        return send_file(pdf, mimetype="application/pdf", as_attachment=not request.args.get("view"),
                         download_name=data["number"] + ".pdf")  # ?view=1 opens it to print

    @app.route("/verify/<token>")
    def verify(token):
        row = one("SELECT * FROM certs WHERE token=?", token)
        state, data = "unknown", None
        if row and hmac.compare_digest(row["seal"], seal(row["data"], row["signature"], token)):
            data = json.loads(row["data"])
            state = ("revoked" if row["status"] == "revoked" else
                     "expired" if data["valid_until"] < clock.today().isoformat() else "valid")
        return render_template("verify.html", state=state, d=data), (200 if data else 404)

    @app.route("/signature", methods=["GET", "POST"])
    @need("doctor")
    def signature():
        if request.method == "POST":
            f = request.files.get("file")
            try:
                with Image.open(f.stream) as im:
                    if im.format != "PNG" or im.width * im.height > 4_000_000:
                        raise ValueError
                    out = io.BytesIO()
                    im.convert("RGBA").save(out, "PNG")
                run("UPDATE users SET signature=? WHERE id=?", out.getvalue(), g.user["id"])
                log(g.user["id"], "Updated e-signature")
                flash("Signature saved.")
            except Exception:
                flash("Upload a PNG image of your signature.")
            return redirect(url_for("signature"))
        return render_template("signature.html")

    # ---- history, reports, administration ----
    @app.route("/history")
    @need()
    def history():
        rows = q("SELECT l.*, a.name actor FROM logs l LEFT JOIN users a ON a.id=l.actor_id "
                 "WHERE l.user_id=? ORDER BY l.id DESC LIMIT 300", g.user["id"])
        return render_template("history.html", rows=rows)
