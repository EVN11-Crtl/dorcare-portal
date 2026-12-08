"""e-Prescriptions the clinic writes and the patient downloads. Separate from the AI reader.

A doctor or the administrator can issue or cancel one, and must type their password. It is valid the
moment it is published: nobody else has to sign it. An issued prescription is never edited: it is
cancelled and a new one is written. The QR code on the
PDF opens a page that shows whether it is genuine and what was prescribed, so a pharmacy can compare.
"""
import hmac
import io
import json
import secrets
from datetime import date

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

import certificates
import clock
import idcard
import notify

FIELDS = (("medicine", 120), ("dosage", 60), ("quantity", 30), ("instructions", 200))
ROWS = 8
VALID_DAYS = 30  # suggested on the form; the doctor chooses


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS erx(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), "
                 "doctor_id INTEGER NOT NULL REFERENCES users(id), data TEXT NOT NULL, signature BLOB, "
                 "token TEXT UNIQUE, seal TEXT, created TEXT, revoked_at TEXT, revoke_reason TEXT)")


def typed_items(form):
    """The medicine rows that were filled in. Returns (items, error)."""
    columns = [form.getlist(name) for name, _ in FIELDS]
    items = []
    for n in range(min(ROWS, max(map(len, columns), default=0))):
        item = {name: " ".join((c[n] if n < len(c) else "").split())[:limit]
                for (name, limit), c in zip(FIELDS, columns)}
        if not any(item.values()):
            continue
        if not (item["medicine"] and item["instructions"]):
            return items, "Every medicine needs its name and how to take it."
        items.append(item)
    return items, "" if items else "Add at least one medicine."


def body(data):
    """The prescription text as (bold, line) pairs."""
    width = A4[0] - 120
    texts = [(False, f"Patient: {data['patient']}    ID No. {data['id_number']}"),
             (False, "    ".join(f"{label}: {data[key]}" for label, key in (("Age", "age"), ("Sex", "sex"))
                                 if data[key] != "")),
             (False, "Allergies on record: " + (data["allergies"] or "none recorded")), (False, " "), (True, "Rx")]
    for n, item in enumerate(data["items"], 1):
        amount = f"   # {item['quantity']}" if item["quantity"] else ""
        texts += [(True, f"{n}. {item['medicine']} {item['dosage']}{amount}"),
                  (False, "Sig: " + item["instructions"]), (False, " ")]
    if data["notes"]:
        texts.append((False, "Notes: " + data["notes"]))
    texts.append((False, "Valid until: " + data["valid_until"]))
    return [(bold, line) for bold, text in texts if text for line in certificates.wrap(text, width - 25)]


def fits(data):
    return A4[1] - 190 - 16 * len(body(data)) >= 230


def build_pdf(data, signature_png, verify_url, cancelled):
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4)
    w, h = A4
    c.setTitle("e-Prescription " + data["number"])
    certificates.draw_logo(c, h)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(w / 2, h - 70, "DAVAO ORIENTAL STATE UNIVERSITY")
    c.setFont("Helvetica", 11)
    c.drawCentredString(w / 2, h - 86, "Health Services Unit, Mati City, Davao Oriental")
    c.line(60, h - 100, w - 60, h - 100)
    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(w / 2, h - 130, "PRESCRIPTION")
    c.setFont("Helvetica", 10)
    c.drawRightString(w - 60, h - 155, f"No. {data['number']}    Date issued: {data['issued']}")
    y = h - 190
    for bold, line in body(data):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11)
        c.drawString(60, y, line)
        y -= 16
    if signature_png:
        c.drawImage(ImageReader(io.BytesIO(signature_png)), w - 240, 175, 170, 60,
                    preserveAspectRatio=True, mask="auto")
    else:
        c.setFont("Helvetica", 8)
        c.drawCentredString(w - 155, 118, "Issued through the DOrSU Health and Wellness portal")
    c.line(w - 250, 172, w - 60, 172)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(w - 155, 157, data["doctor"])
    c.setFont("Helvetica", 9)
    if data["license"]:
        c.drawCentredString(w - 155, 144, "License No. " + data["license"])
        c.drawCentredString(w - 155, 132, "PTR No. ______________")
    else:
        c.drawCentredString(w - 155, 144, "Administrator, Health Services Unit")
    c.drawImage(ImageReader(certificates.qr_image(verify_url)), 55, 100, 105, 105)
    c.setFont("Helvetica", 8)
    c.drawString(60, 90, "Pharmacist: scan to check that this prescription is genuine and not cancelled.")
    c.drawString(60, 78, verify_url)
    c.drawString(60, 62, "Not valid for dangerous drugs, which need the official DOH form.")
    if cancelled:
        c.setFont("Helvetica-Bold", 70)
        c.setFillColorRGB(0.8, 0, 0)
        c.drawCentredString(w / 2, h / 2 - 40, "CANCELLED")
    c.save()
    out.seek(0)
    return out


PNG_W = 900
NAVY, BLUE, INK, GREY = (10, 34, 96), (22, 76, 184), (20, 28, 56), (95, 107, 140)


def build_png(data, signature_png, verify_url, cancelled):
    """The prescription as a picture, like the clinic ID: easy to keep on a phone and show at the pharmacy."""
    font = idcard.font
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    def wrap(text, size, bold, width):
        lines, line = [], ""
        for word in text.split():
            trial = (line + " " + word).strip()
            if line and probe.textlength(trial, font=font(size, bold)) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        return lines + [line] if line else lines

    rows = [("Patient", f"{data['patient']}   ID No. {data['id_number']}")]
    rows.append(("Age / Sex", "   ".join(str(data[k]) for k in ("age", "sex") if data[k] != "") or "-"))
    rows.append(("Allergies", data["allergies"] or "none recorded"))
    blocks = []
    for n, item in enumerate(data["items"], 1):
        head = f"{n}. {item['medicine']} {item['dosage']}".strip() + (f"   # {item['quantity']}" if item["quantity"] else "")
        blocks.append((wrap(head, 30, True, PNG_W - 120), wrap("Sig: " + item["instructions"], 25, False, PNG_W - 140)))
    notes = wrap("Notes: " + data["notes"], 25, False, PNG_W - 120) if data["notes"] else []
    height = 330 + 62 * len(rows) + 90 + sum(40 * len(a) + 36 * len(b) + 26 for a, b in blocks) + 40 * len(notes) + 640
    img = Image.new("RGB", (PNG_W, height), "white")
    d = ImageDraw.Draw(img, "RGBA")
    d.rectangle((0, 0, PNG_W, 170), fill=NAVY)
    d.ellipse((620, -130, 940, 190), outline=(255, 255, 255, 22), width=46)
    with Image.open(idcard.LOGO) as seal:
        seal = seal.convert("RGBA").resize((118, 118), Image.LANCZOS)
    img.paste(seal, (40, 26), seal)
    d.text((184, 62), "DAVAO ORIENTAL STATE UNIVERSITY", font=font(27, True), fill="white", anchor="lm")
    d.text((184, 104), "Health Services Unit, Mati City", font=font(23), fill=(255, 255, 255, 200), anchor="lm")
    d.text((184, 138), "e-Prescription", font=font(21, True), fill=(255, 204, 0), anchor="lm")
    d.rectangle((0, 170, PNG_W, 178), fill=(255, 204, 0))
    d.text((60, 232), "PRESCRIPTION", font=font(40, True), fill=NAVY, anchor="lm")
    d.text((PNG_W - 60, 226), "No. " + data["number"], font=font(26, True), fill=BLUE, anchor="rm")
    d.text((PNG_W - 60, 258), "Issued " + data["issued"], font=font(22), fill=GREY, anchor="rm")
    y = 300
    d.line((60, y, PNG_W - 60, y), fill=(214, 222, 240), width=3)
    y += 22
    for label, value in rows:
        d.text((60, y + 16), label, font=font(21), fill=GREY, anchor="lm")
        d.text((230, y + 16), value, font=font(25, True), fill=INK, anchor="lm")
        y += 48
    y += 16
    d.text((60, y + 30), "Rx", font=font(54, True), fill=BLUE, anchor="lm")
    y += 84
    for head, sig in blocks:
        for line in head:
            d.text((80, y + 18), line, font=font(30, True), fill=INK, anchor="lm")
            y += 40
        for line in sig:
            d.text((100, y + 16), line, font=font(25), fill=INK, anchor="lm")
            y += 36
        y += 26
    for line in notes:
        d.text((60, y + 16), line, font=font(25), fill=GREY, anchor="lm")
        y += 40
    y += 14
    expired = data["valid_until"] < clock.today().isoformat()
    if cancelled:
        words, fill, edge, ink = "Cancelled. Do not use this prescription.", (252, 233, 233), (200, 60, 60), (170, 20, 20)
    elif expired:
        words, fill, edge, ink = "Expired on  " + data["valid_until"], (253, 239, 201), (226, 189, 82), (109, 75, 0)
    else:
        words, fill, edge, ink = "Valid until  " + data["valid_until"], (232, 245, 236), (60, 160, 100), (20, 105, 60)
    d.rounded_rectangle((60, y, PNG_W - 60, y + 74), radius=18, fill=fill, outline=edge, width=3)
    d.text((90, y + 37), words, font=font(30, True), fill=ink, anchor="lm")
    y += 110
    if signature_png:
        with Image.open(io.BytesIO(signature_png)) as sig:
            sig = sig.convert("RGBA")
            sig.thumbnail((300, 100))
        img.paste(sig, (PNG_W - 60 - 300 + (300 - sig.width) // 2, y), sig)
    y += 108
    d.line((PNG_W - 380, y, PNG_W - 60, y), fill=INK, width=3)
    d.text((PNG_W - 220, y + 28), data["doctor"], font=font(27, True), fill=INK, anchor="mm")
    sub = ("License No. " + data["license"]) if data["license"] else "Administrator, Health Services Unit"
    d.text((PNG_W - 220, y + 60), sub, font=font(21), fill=GREY, anchor="mm")
    qr = certificates.qr_image(verify_url).convert("RGB").resize((230, 230), Image.NEAREST)
    img.paste(qr, (60, y - 100))
    d.text((60, y + 150), "Pharmacist: scan the code to check that this", font=font(20), fill=GREY, anchor="lm")
    d.text((60, y + 178), "prescription is genuine and not cancelled.", font=font(20), fill=GREY, anchor="lm")
    d.text((PNG_W // 2, y + 232), "Not valid for dangerous drugs, which need the official DOH form.", font=font(19), fill=GREY, anchor="mm")
    img = img.crop((0, 0, PNG_W, y + 262))
    if cancelled:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((img.width // 2, img.height // 2), "CANCELLED", font=font(130, True),
                                   fill=(200, 0, 0, 170), anchor="mm")
        img = Image.alpha_composite(img.convert("RGBA"), layer.rotate(25, resample=Image.BICUBIC)).convert("RGB")
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    out.seek(0)
    return out


def age(birthdate):
    try:
        born, today = date.fromisoformat(birthdate), clock.today()
    except (TypeError, ValueError):
        return ""
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if 0 <= years < 130 else ""


def register(app, h, seal, verify_url):
    """seal(data, signature, token) and verify_url(endpoint, token) come from the portal."""
    SELECT = ("SELECT e.*, u.name patient, d.name doctor FROM erx e JOIN users u ON u.id=e.user_id "
              "JOIN users d ON d.id=e.doctor_id")

    def owned(rid):
        row = h.one(SELECT + " WHERE e.id=?", rid)
        if not row or (row["user_id"] != g.user["id"] and g.user["role"] not in h.desk_roles):
            abort(404)
        return row

    def state(row, data):
        return "cancelled" if row["revoked_at"] else "expired" if data["valid_until"] < clock.today().isoformat() else "valid"

    def listed(clause="", *args):
        return [(row, data, state(row, data)) for row in h.q(SELECT + clause + " ORDER BY e.id DESC LIMIT 200", *args)
                for data in [json.loads(row["data"])]]

    marks = ",".join("?" * len(h.patient_roles))
    WRITERS = ("doctor", "admin")  # either can publish one; it is valid at once

    def find(search):
        if not search:
            return None
        return h.q(f"SELECT id, name, id_number, role, course FROM users WHERE active=1 AND role IN ({marks}) "
                   "AND (name LIKE ? OR id_number LIKE ?) ORDER BY name LIMIT 20",
                   *h.patient_roles, f"%{search}%", f"%{search}%")

    def doctors():
        return h.q("SELECT id, name FROM users WHERE active=1 AND role='doctor' AND COALESCE(license,'')!='' ORDER BY name")

    @app.context_processor
    def inject():
        return {"erx_of": lambda uid: listed(" WHERE e.user_id=?", uid)}  # for the clinic desk page

    @app.route("/erx")
    @h.need()
    def erx_list():
        if g.user["role"] not in h.desk_roles:
            return render_template("erx_list.html", mine=True, rows=listed(" WHERE e.user_id=?", g.user["id"]))
        return render_template("erx_list.html", mine=False, rows=listed())

    @app.route("/erx/new")
    @h.need(*WRITERS)
    def erx_pick():
        search = request.args.get("q", "").strip()[:100]
        return render_template("erx_pick.html", search=search, found=find(search))

    @app.route("/erx/new/<int:uid>", methods=["GET", "POST"])
    @h.need(*WRITERS)
    def erx_new(uid):
        p = h.one(f"SELECT * FROM users WHERE id=? AND active=1 AND role IN ({marks})", uid, *h.patient_roles)
        if not p:
            abort(404)
        me = h.one("SELECT * FROM users WHERE id=?", g.user["id"])
        doctor = me["role"] == "doctor"

        def page(message=""):
            if message:
                flash(message)
            default = date.fromordinal(clock.today().toordinal() + VALID_DAYS).isoformat()
            filled = [[request.form.getlist(name)[n] if n < len(request.form.getlist(name)) else ""
                       for name, _ in FIELDS] for n in range(ROWS)]
            return render_template("erx_new.html", p=p, filled=filled, today=clock.today().isoformat(),
                                   notes=request.form.get("notes", ""), default=default, doctor=doctor,
                                   has_signature=bool(me["signature"]), licensed=bool(me["license"]))

        if request.method != "POST":
            return page()
        if doctor and not me["license"]:
            return page("Your license number is missing. Ask the administrator to add it.")
        items, error = typed_items(request.form)
        if error:
            return page(error)
        try:
            until = date.fromisoformat(request.form.get("valid_until", ""))
            if until < clock.today():
                raise ValueError
        except ValueError:
            return page("Choose a validity date that is today or later.")
        notes = " ".join(request.form.get("notes", "").split())[:300]
        sign = bool(request.form.get("sign"))
        if sign and not me["signature"]:
            return page("Add a signature under My signature, or issue it without one.")
        refused = h.confirm_password(request.form.get("password", ""))
        if refused:
            return page("Wrong password. Nothing was issued." if refused == "wrong" else refused)
        if request.form.get("patient_shown") != p["name"]:
            return page("The patient's name changed while this page was open. Check it and try again.")
        data = {"patient": p["name"], "id_number": p["id_number"], "age": age(p["birthdate"]), "sex": p["sex"] or "",
                "allergies": " ".join((p["allergies"] or "").split())[:200], "items": items,
                "notes": notes, "valid_until": until.isoformat(),
                "doctor": me["name"], "license": me["license"] or "", "role": me["role"],
                "issued": clock.today().isoformat(), "number": ""}
        if not fits(dict(data, number="RX-0000-00000")):
            return page("Too long for one page. Shorten it or write a second prescription.")
        signature = me["signature"] if sign else b""
        token = secrets.token_urlsafe(16)
        rid = h.run("INSERT INTO erx(user_id,doctor_id,data,signature,token,created) VALUES(?,?,?,?,?,?)",
                    uid, g.user["id"], "{}", signature, token, h.now()).lastrowid
        data["number"] = f"RX-{clock.today().year}-{rid:05d}"
        text = json.dumps(data, sort_keys=True)
        h.run("UPDATE erx SET data=?,seal=? WHERE id=?", text, seal(text, signature, token), rid)
        h.log(uid, f"e-Prescription #{rid} issued")
        notify.send(h, [uid], "The clinic sent you an e-Prescription. It is valid now.", "erx", rid)
        flash("e-Prescription published. The patient can download it now.")
        return redirect(url_for("erx_view", rid=rid))

    @app.route("/erx/<int:rid>", methods=["GET", "POST"])
    @h.need()
    def erx_view(rid):
        row = owned(rid)
        data = json.loads(row["data"])
        notify.opened(h, "erx", rid)
        if request.method == "POST":
            if g.user["role"] not in WRITERS:
                abort(403)
            reason = request.form.get("reason", "").strip()[:300]
            if not reason or row["revoked_at"]:
                flash("Write why it is being cancelled." if not reason else "It is already cancelled.")
            else:
                refused = h.confirm_password(request.form.get("password", ""))
                if refused:
                    flash("Wrong password. Nothing was cancelled." if refused == "wrong" else refused)
                else:
                    h.run("UPDATE erx SET revoked_at=?,revoke_reason=? WHERE id=?", h.now(), reason, rid)
                    h.log(row["user_id"], f"e-Prescription #{rid} cancelled")
                    notify.send(h, [row["user_id"]], "An e-Prescription was cancelled by the clinic.", "erx", rid)
                    flash("e-Prescription cancelled.")
            return redirect(url_for("erx_view", rid=rid))
        return render_template("erx.html", r=row, d=data, state=state(row, data),
                               link=verify_url("erx_verify", row["token"]))

    @app.route("/erx/<int:rid>/pdf")
    @h.need()
    def erx_pdf(rid):
        row = owned(rid)
        data = json.loads(row["data"])
        pdf = build_pdf(data, row["signature"], verify_url("erx_verify", row["token"]), bool(row["revoked_at"]))
        h.log(row["user_id"], f"Downloaded e-Prescription #{rid}")
        return send_file(pdf, mimetype="application/pdf", as_attachment=not request.args.get("view"), download_name=data["number"] + ".pdf")

    @app.route("/erx/<int:rid>/png")
    @h.need()
    def erx_png(rid):
        row = owned(rid)
        data = json.loads(row["data"])
        picture = build_png(data, row["signature"], verify_url("erx_verify", row["token"]), bool(row["revoked_at"]))
        h.log(row["user_id"], f"Downloaded e-Prescription #{rid} as a picture")
        return send_file(picture, mimetype="image/png", as_attachment=True, download_name=data["number"] + ".png")

    @app.route("/erx/verify/<token>")
    def erx_verify(token):
        row = h.one("SELECT * FROM erx WHERE token=?", token)
        d, found = None, "unknown"
        if row and hmac.compare_digest(row["seal"] or "", seal(row["data"], row["signature"], token)):
            d = json.loads(row["data"])
            found = state(row, d)
        return render_template("erx_verify.html", state=found, d=d), (200 if d else 404)
