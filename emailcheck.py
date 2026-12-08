"""Email check at sign-up: a link sent to the new account's email proves the person can read it.

It only applies when the portal can send email. Accounts made before this existed, accounts made by the
administrator and every account on a portal without email are treated as checked, so nobody is locked out.
Until the link is opened, a patient account can only see the "check your email" page.
"""
import hashlib
import secrets
from datetime import timedelta

from flask import flash, g, redirect, render_template, request, url_for

import clock
import security

LASTS = timedelta(hours=24)
# pages an account that has not checked its email may still open
OPEN = {"verify_email_page", "verify_email_resend", "verify_email_change", "verify_email_link", "logout", "privacy", "static",
        "manifest", "service_worker", "healthz", "notification_count"}


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS email_tokens(token TEXT PRIMARY KEY, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), created TEXT)")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()  # the database never holds a usable link


def register(app, h, outbox):
    def oldest():
        return (clock.now() - LASTS).strftime(security.STAMP)

    def send_link(uid, email):
        token = secrets.token_urlsafe(32)
        h.run("DELETE FROM email_tokens WHERE user_id=? OR created<?", uid, oldest())
        h.run("INSERT INTO email_tokens(token,user_id,created) VALUES(?,?,?)", digest(token), uid, h.now())
        base = app.config["BASE_URL"] or request.url_root.rstrip("/")  # host names are checked
        outbox.later(outbox.send_mail, email, "Confirm your DOrCare email",
                     "Open this link to confirm your email and start using DOrCare:\n"
                     f"{base}{url_for('verify_email_link', token=token)}\n\n"
                     "The link works for 24 hours. If you did not create an account, ignore this message.\n")

    def start(uid, email):
        """Called right after a person signs up. Returns True when a link was sent."""
        if not outbox.mail_ready():
            return False
        h.run("UPDATE users SET email_ok=0 WHERE id=?", uid)
        send_link(uid, email)
        return True

    @app.before_request
    def hold_until_checked():
        u = g.get("user")  # load_user ran first: it was registered earlier
        if u and not u["email_ok"] and u["role"] in h.patient_roles and request.endpoint not in OPEN:
            return redirect(url_for("verify_email_page"))

    @app.route("/verify-email")
    @h.need()
    def verify_email_page():
        if g.user["email_ok"]:
            return redirect(url_for("home"))
        return render_template("verify_email.html", ready=outbox.mail_ready())

    @app.post("/verify-email/resend")
    @h.need()
    def verify_email_resend():
        if g.user["email_ok"]:
            return redirect(url_for("home"))
        if not outbox.mail_ready():
            flash("Email is not set up on this portal. Ask the clinic administrator to confirm your account.")
        elif not h.limits.allow(("email check", g.user["id"]), 3, 3600):
            flash("We already sent several links. Check your inbox and spam folder, or try again in an hour.")
        else:
            send_link(g.user["id"], g.user["email"])
            flash("We sent a new link. The older one no longer works.")
        return redirect(url_for("verify_email_page"))

    @app.post("/verify-email/change")
    @h.need()
    def verify_email_change():
        """A typo in the email must not lock a person out: they can correct it until it is confirmed."""
        if g.user["email_ok"]:
            return redirect(url_for("home"))
        email = request.form.get("email", "").strip().lower()[:200]
        if "@" not in email or " " in email:
            flash("Type a valid email address.")
        elif email == g.user["email"]:
            flash("That is the address we already have. Use \u201cSend a new link\u201d.")
        elif h.one("SELECT 1 FROM users WHERE email=? AND id!=?", email, g.user["id"]):
            flash("That email already has an account.")
        elif not outbox.mail_ready():
            flash("Email is not set up on this portal. Ask the clinic administrator.")
        elif not h.limits.allow(("email check", g.user["id"]), 3, 3600):
            flash("We already sent several links. Check your inbox and spam folder, or try again in an hour.")
        else:
            h.run("UPDATE users SET email=? WHERE id=?", email, g.user["id"])
            h.log(g.user["id"], "Corrected the email address before confirming it")
            send_link(g.user["id"], email)
            flash("Email changed. We sent a link to the new address.")
        return redirect(url_for("verify_email_page"))

    @app.route("/verify-email/<token>")
    def verify_email_link(token):
        row = h.one("SELECT user_id FROM email_tokens WHERE token=? AND created>=?", digest(token), oldest())
        if not row:
            flash("That link has expired or was already used. Sign in to get a new one.")
            return redirect(url_for("login"))
        h.run("DELETE FROM email_tokens WHERE user_id=?", row["user_id"])
        h.run("UPDATE users SET email_ok=1 WHERE id=?", row["user_id"])
        h.log(row["user_id"], "Confirmed the email address")
        flash("Email confirmed. Thank you.")
        return redirect(url_for("home" if g.get("user") else "login"))

    h.start_email_check = start
    h.mark_email_ok = lambda uid: h.run("UPDATE users SET email_ok=1 WHERE id=?", uid)
