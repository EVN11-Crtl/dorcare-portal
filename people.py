"""Account page, ID card and photo, QR scanner, attendance, a person's page, and the home page."""
import io
import os

from flask import abort, flash, g, redirect, render_template, request, send_file, session, url_for
from PIL import Image, ImageOps
from werkzeug.security import generate_password_hash

import admin_views
import clock
import idcard
import notify
import outbox
import security
import workflow
from settings import DESK_ROLES, LISTED, PROFILE


def register(app, h):
    q, one, run, log, need, now = h.q, h.one, h.run, h.log, h.need, h.now
    box, limits, confirm_password, whole_user = h.box, h.limits, h.confirm_password, h.whole_user
    COURSES = h.courses
    # ---- account, ID card ----
    def account_changed(what):
        if g.user["role"] != "admin":
            notify.send(h, notify.admins(h), f"{g.user['name']} updated {what}",
                        url=url_for("edit_user", uid=g.user["id"]))

    @app.route("/account", methods=["GET", "POST"])
    @need()
    def account():
        if request.method == "POST":
            action, form, uid = request.form.get("action"), request.form, g.user["id"]
            if action == "password":
                new = form.get("new", "")
                refused = confirm_password(form.get("current", ""))
                weak = security.password_problem(new, g.user["email"], g.user["name"], g.user["id_number"])
                if refused:
                    flash("Current password is wrong." if refused == "wrong" else refused)
                elif weak:
                    flash(weak)
                else:
                    run("UPDATE users SET password=? WHERE id=?", generate_password_hash(new), uid)
                    security.end_sessions(run, uid, keep=session.get("sid"))
                    log(uid, "Changed password")
                    h.tell_password_changed(g.user["email"])
                    flash("Password changed. Other devices have been signed out.")
            elif action == "profile":
                name = form.get("name", "").strip()[:100]
                if g.user["verified"]:  # it was matched with the university's records
                    name = g.user["name"]
                email = form.get("email", "").strip().lower()[:200]
                refused = confirm_password(form.get("current", "")) if email != g.user["email"] else ""
                if not name or "@" not in email:
                    flash("Name and a valid email are required.")
                elif email != g.user["email"] and not limits.allow(("email change", uid), 10, 3600):
                    flash("Too many email changes. Try again in an hour.")
                elif refused:
                    flash("Enter your current password to change the email." if refused == "wrong" else refused)
                elif one("SELECT 1 FROM users WHERE email=? AND id!=?", email, uid):
                    flash("That email already has an account.")
                else:
                    values = [form.get(c, "").strip()[:n] for c, n in PROFILE.items()]
                    course = form.get("course", "")
                    if g.user["role"] != "student" or course not in COURSES:
                        course = g.user["course"]
                    run(f"UPDATE users SET name=?,email=?,course=?,{','.join(c + '=?' for c in PROFILE)} WHERE id=?",
                        name, email, course, *values, uid)
                    log(uid, "Updated personal information")
                    if email != g.user["email"]:  # a link sent to the old address must stop working
                        run("DELETE FROM reset_tokens WHERE user_id=?", uid)
                    if name != g.user["name"]:
                        log(uid, f"Changed name from {g.user['name']} to {name}")
                    if limits.allow(("told admin", uid), 5, 3600):  # saving over and over must not flood the bell
                        account_changed("their personal information")
                    flash("Personal information saved.")
            elif action == "alerts":
                want_email, want_sms = bool(form.get("email_alerts")), bool(form.get("sms_alerts"))
                if want_sms and not outbox.mobile(g.user["phone"]):
                    want_sms = False
                    flash("For text messages, first save a mobile number like 09XXXXXXXXX under Personal information.")
                run("UPDATE users SET email_alerts=?, sms_alerts=? WHERE id=?", int(want_email), int(want_sms), uid)
                log(uid, "Changed alert settings")
                flash("Alert settings saved.")
            elif action == "photo":
                try:
                    with Image.open(request.files["photo"].stream) as im:
                        if im.format not in ("PNG", "JPEG") or im.width * im.height > security.MAX_PIXELS:
                            raise ValueError
                        im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (400, 400))
                        out = io.BytesIO()
                        im.save(out, "JPEG", quality=88)
                    run("UPDATE users SET photo=? WHERE id=?", out.getvalue(), uid)
                    log(uid, "Updated profile photo")
                    if limits.allow(("told admin", uid), 5, 3600):
                        account_changed("their profile photo")
                    flash("Photo saved.")
                except Exception:
                    flash("Upload a JPG or PNG photo.")
            return redirect(url_for("account"))
        return render_template("account.html", email_ready=box.mail_ready(), sms_ready=box.sms_ready(),
                               two_factor=h.second_step_required(g.user))

    @app.route("/id/qr.png")
    @need()
    def my_qr():
        return send_file(idcard.qr_png(g.user["qr_token"]), mimetype="image/png")

    @app.route("/id/card.png")
    @need()
    def my_card():
        # the same picture is shown on screen and downloaded
        return send_file(idcard.card_png(whole_user()), mimetype="image/png",
                         as_attachment="download" in request.args, download_name="dorsu-clinic-id.png")

    @app.route("/id/card.pdf")
    @need()
    def my_card_pdf():
        return send_file(idcard.card_pdf(whole_user()), mimetype="application/pdf", as_attachment=True,
                         download_name="dorsu-clinic-id.pdf")

    @app.route("/photo/<int:uid>")
    @need()
    def photo(uid):
        if uid != g.user["id"] and g.user["role"] not in DESK_ROLES:
            abort(404)
        row = one("SELECT photo FROM users WHERE id=?", uid)
        if not row or not row["photo"]:
            abort(404)
        picture = io.BytesIO(row["photo"])
        if request.args.get("s") == "small":  # the little round one in the menu, on every page
            with Image.open(picture) as im:
                picture = io.BytesIO()
                im.resize((96, 96), Image.LANCZOS).save(picture, "JPEG", quality=85)
            picture.seek(0)
        return send_file(picture, mimetype="image/jpeg")

    # ---- QR scanner and attendance ----
    def find_person(code):
        code = code.strip()
        if code.startswith(idcard.PREFIX):
            return one("SELECT * FROM users WHERE qr_token=?", code[len(idcard.PREFIX):])
        return one("SELECT * FROM users WHERE lower(id_number)=lower(?) AND role!='admin'", code)

    @app.route("/scan", methods=["GET", "POST"])
    @need(*DESK_ROLES)
    def scan():
        if request.method == "POST":
            code = request.form.get("code", "")
            f = request.files.get("image")
            if f and f.filename:
                try:
                    code = idcard.decode(f.stream)
                except Exception:
                    code = ""
            person = find_person(code) if code else None
            if person:
                return redirect(url_for("person", uid=person["id"]))
            flash("No matching person. Check the QR code or ID number.")
            return redirect(url_for("scan"))
        return render_template("scan.html")

    @app.post("/scan/decode")
    @need(*DESK_ROLES)
    def scan_decode():
        try:
            code = idcard.decode(request.files["frame"].stream)
        except Exception:
            code = ""
        if not code:
            return {}
        person = find_person(code) if code.startswith(idcard.PREFIX) else None
        if not person:
            return {"error": "This QR code is not a current clinic ID."}
        return {"url": url_for("person", uid=person["id"])}

    @app.route("/people/<int:uid>", methods=["GET", "POST"])
    @need(*DESK_ROLES)
    def person(uid):
        p = one("SELECT * FROM users WHERE id=? AND role!='admin'", uid)
        if not p:
            abort(404)
        if request.method == "POST":
            open_visit = one("SELECT * FROM attendance WHERE user_id=? AND time_out IS NULL", uid)
            if request.form.get("action") == "in" and p["active"] and not open_visit:
                purpose = request.form.get("purpose", "")[:60]
                run("INSERT OR IGNORE INTO attendance(user_id,purpose,time_in,recorded_by) VALUES(?,?,?,?)",
                    uid, purpose, now(), g.user["id"])
                log(uid, "Clinic time in: " + purpose)
                notify.send(h, [uid], "Your clinic time in was recorded.", url=url_for("history"))
                flash("Time in recorded.")
            elif request.form.get("action") == "out" and open_visit:
                run("UPDATE attendance SET time_out=? WHERE id=?", now(), open_visit["id"])
                log(uid, "Clinic time out")
                notify.send(h, [uid], "Your clinic time out was recorded.", url=url_for("history"))
                flash("Time out recorded.")
            return redirect(url_for("person", uid=uid))
        log(uid, "Personal information viewed at the clinic desk")
        records = {t: q(f"SELECT {LISTED[t]} FROM {t} t WHERE t.user_id=? {extra} ORDER BY t.id DESC LIMIT 10", uid)
                   for t, extra in (("labs", ""), ("prescriptions", "AND shared_at IS NOT NULL"), ("certs", ""))}
        return render_template(
            "person.html", p=p, records=records,
            open_visit=one("SELECT * FROM attendance WHERE user_id=? AND time_out IS NULL", uid),
            visits=q("SELECT * FROM attendance WHERE user_id=? ORDER BY id DESC LIMIT 30", uid),
            consults=q("SELECT v.id, v.visited, v.complaint, v.diagnosis FROM visits v WHERE v.user_id=? "
                       "ORDER BY v.id DESC LIMIT 10", uid),
            history=q(f"SELECT * FROM logs l WHERE user_id=? AND {admin_views.NOT_PRIVATE} ORDER BY id DESC LIMIT 30", uid))

    @app.route("/attendance")
    @need(*DESK_ROLES)
    def attendance():
        day = request.args.get("day") or clock.today().isoformat()
        rows = q("SELECT a.*, u.name, u.id_number, u.role, u.course FROM attendance a JOIN users u ON u.id=a.user_id "
                 "WHERE substr(a.time_in,1,10)=? ORDER BY a.id DESC", day)
        if request.args.get("format") == "csv":
            fields = ("name", "id_number", "role", "course", "purpose", "time_in", "time_out")
            log(g.user["id"], "Exported the attendance list")
            return admin_views.csv_file("attendance.csv",
                                        ["Name", "ID number", "Role", "Course", "Purpose", "Time in", "Time out"],
                                        [[r[f] for f in fields] for r in rows])
        return render_template("attendance.html", rows=rows, day=day)

    @app.route("/keepalive")
    @need()
    def keepalive():
        """One tap on "Stay signed in": any normal request renews the session; this one sends nothing back."""
        return ("", 204, {"Cache-Control": "no-store"})

    @app.route("/healthz")
    def healthz():
        """For uptime monitors: 200 when the database answers, 503 when it does not. Shows nothing private."""
        try:
            one("SELECT 1 AS ok")
        except Exception:
            return ("database unavailable", 503, {"Content-Type": "text/plain", "Cache-Control": "no-store"})
        return ("ok", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"})

    @app.route("/privacy")
    def privacy():
        """The public Privacy Notice. The officer's name, email and the keeping period come from the host's settings."""
        return render_template("privacy.html", retention=os.environ.get("PORTAL_RETENTION", "").strip(),
                               dpo={"name": os.environ.get("PORTAL_DPO_NAME", "").strip(),
                                    "email": os.environ.get("PORTAL_DPO_EMAIL", "").strip()})

    @app.route("/")
    def home():
        if not g.user:  # visitors meet the portal first, then sign in
            return render_template("landing.html")
        if g.user["role"] in DESK_ROLES:
            return render_template("dashboard.html", d=admin_views.dashboard(h))
        groups, uid = [], g.user["id"]
        for kind, (table, endpoint) in workflow.KINDS.items():
            groups.append({"kind": kind, "title": workflow.NAMES[kind], "endpoint": endpoint,
                           "rows": q(f"SELECT {LISTED[table]} FROM {table} t WHERE t.user_id=? "
                                     "ORDER BY t.id DESC LIMIT 5", uid)})
        return render_template("home.html", groups=groups)


