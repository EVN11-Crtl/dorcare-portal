"""Forgot password: a one-time link sent to the account's email, good for 30 minutes."""
import hashlib
import secrets
from datetime import timedelta

from flask import flash, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

import clock
import security

LASTS = timedelta(minutes=30)
SENT = "If that email has an account, we have sent it a link. The link works for 30 minutes."


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS reset_tokens(token TEXT PRIMARY KEY, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), created TEXT)")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()  # the database never holds a usable link


def register(app, h, outbox):
    def oldest():
        return (clock.now() - LASTS).strftime(security.STAMP)

    def tell_changed(email):
        if outbox.mail_ready():
            outbox.later(outbox.send_mail, email, "Your DOrCare password was changed",
                         "Your password was just changed. If this was not you, tell the clinic at once.\n")

    @app.route("/forgot", methods=["GET", "POST"])
    def forgot():
        ready = outbox.mail_ready()
        if request.method == "POST" and ready:
            email = request.form.get("email", "").strip().lower()[:200]
            if not h.limits.allow(("forgot from", request.remote_addr), 10, 3600):
                flash("Too many requests from this connection. Try again in an hour.")
                return render_template("forgot.html", ready=ready), 429
            u = h.one("SELECT id, email FROM users WHERE email=? AND active=1", email)
            # the same answer either way, so nobody can find out who has an account
            if u and h.limits.allow(("forgot for", email), 3, 3600):
                token = secrets.token_urlsafe(32)
                h.run("DELETE FROM reset_tokens WHERE user_id=? OR created<?", u["id"], oldest())
                h.run("INSERT INTO reset_tokens(token,user_id,created) VALUES(?,?,?)",
                      digest(token), u["id"], h.now())
                base = app.config["BASE_URL"] or request.url_root.rstrip("/")  # host names are checked
                outbox.later(outbox.send_mail, u["email"], "Reset your DOrCare password",
                             "Someone asked to reset the password of your account.\n\n"
                             f"Open this link within 30 minutes:\n{base}{url_for('reset_password', token=token)}\n\n"
                             "If it was not you, do nothing. Your password stays the same.\n")
                h.log(u["id"], "Asked for a password reset link")
            flash(SENT)
            return redirect(url_for("forgot"))
        return render_template("forgot.html", ready=ready)

    @app.route("/reset/<token>", methods=["GET", "POST"])
    def reset_password(token):
        u = h.one("SELECT u.* FROM users u JOIN reset_tokens t ON t.user_id=u.id "
                  "WHERE t.token=? AND t.created>=? AND u.active=1", digest(token), oldest())
        if not u:
            flash("That link has expired or was already used. Ask for a new one.")
            return redirect(url_for("forgot"))
        if request.method == "POST":
            new = request.form.get("new", "")
            weak = security.password_problem(new, u["email"], u["name"], u["id_number"])
            if weak:
                flash(weak)
            elif new != request.form.get("again", ""):
                flash("The two passwords are not the same.")
            elif h.run("DELETE FROM reset_tokens WHERE token=?", digest(token)).rowcount == 1:  # once only
                h.run("UPDATE users SET password=? WHERE id=?", generate_password_hash(new), u["id"])
                h.end_sessions(u["id"])
                h.unlock(u["email"])
                for key in (("email", u["email"]), ("pair", u["email"], request.remote_addr)):
                    h.limits.clear(key)
                h.log(u["id"], "Reset the password with an emailed link")
                tell_changed(u["email"])
                session.clear()
                flash("Password changed. Sign in with the new one.")
                return redirect(url_for("login"))
        return render_template("reset.html")

    h.tell_password_changed = tell_changed
