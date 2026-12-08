"""Two-factor sign-in for clinic staff and administrators: a 6-digit code from an authenticator app
(Google Authenticator, Microsoft Authenticator and others; the standard is RFC 6238).

The database holds only a random value per person. The code's secret is made from it together with
secret.key, which stays on the server, so a copy of the database alone cannot produce codes.
"""
import base64
import hashlib
import hmac
import io
import json
import secrets
import struct
import time
from urllib.parse import quote

import click
from flask import abort, flash, g, redirect, render_template, request, send_file, session, url_for

from certificates import qr_image

STEP, WAIT = 30, 600  # a code lasts 30 seconds; the second sign-in step must be finished within 10 minutes
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alikes


def secret_for(key, uid, nonce):
    raw = hmac.new(key.encode(), f"totp:{uid}:{nonce}".encode(), hashlib.sha256).digest()[:20]
    return base64.b32encode(raw).decode()


def code_at(secret, step):
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[at:at + 4])[0] & 0x7fffffff) % 1000000:06d}"


def matching_step(secret, code, after=0, now=None):
    """The time step this code belongs to (one early or late is allowed), or None.
    Steps up to `after` were used already."""
    code = "".join((code or "").split())
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return None
    current = int((time.time() if now is None else now) // STEP)
    return next((s for s in (current - 1, current, current + 1)
                 if s > after and hmac.compare_digest(code_at(secret, s), code)), None)


def link(secret, email):
    name = "DOrCare"
    return f"otpauth://totp/{quote(name)}:{quote(email)}?secret={secret}&issuer={quote(name)}"


def digest(key, code):
    tidy = "".join(c for c in code.lower() if c.isalnum())
    return hmac.new(key.encode(), ("recovery:" + tidy).encode(), hashlib.sha256).hexdigest()


def new_codes():
    return ["-".join("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(2)) for _ in range(8)]


def fingerprint(user):
    """Changes when the password does, which cancels a half-finished sign-in."""
    return hashlib.sha256(user["password"].encode()).hexdigest()[:16]


def register(app, h):
    key = app.config["SECRET_KEY"]

    def required(user):
        return bool(app.config["REQUIRE_2FA"]) and user["role"] in h.desk_roles

    def start(user):
        """The password was right; now ask for the code."""
        session.clear()
        session["pending"] = {"uid": user["id"], "mark": fingerprint(user), "at": time.time()}
        return redirect(url_for("two_factor"))

    def pending():
        p = session.get("pending")
        if not p or time.time() - p["at"] > WAIT:
            return None
        u = h.one("SELECT * FROM users WHERE id=? AND active=1", p["uid"])
        return u if u and fingerprint(u) == p["mark"] and required(u) else None

    def give_codes(uid):
        codes = new_codes()
        h.run("UPDATE users SET recovery=? WHERE id=?", json.dumps([digest(key, c) for c in codes]), uid)
        return codes

    def check(u, typed):
        """Accept an authenticator code or an unused recovery code, each only once."""
        step = matching_step(secret_for(key, u["id"], u["totp_nonce"]), typed, u["totp_last"] or 0)
        if step:
            return h.run("UPDATE users SET totp_last=? WHERE id=? AND COALESCE(totp_last,0)<?",
                         step, u["id"], step).rowcount == 1
        kept, used = json.loads(u["recovery"] or "[]"), digest(key, typed or "")
        if used not in kept:
            return False
        kept.remove(used)
        done = h.run("UPDATE users SET recovery=? WHERE id=? AND recovery=?",
                     json.dumps(kept), u["id"], u["recovery"]).rowcount == 1
        if done:
            h.log(u["id"], f"Used a two-factor recovery code ({len(kept)} left)")
        return done

    def may_try(uid):
        return h.limits.allow(("second step", uid), 5, 900)

    @app.route("/two-factor", methods=["GET", "POST"])
    def two_factor():
        u = pending()
        if not u:
            session.pop("pending", None)
            flash("Sign in with your email and password first.")
            return redirect(url_for("login"))
        enrolled = bool(u["totp_on"])
        if not enrolled and not u["totp_nonce"]:
            h.run("UPDATE users SET totp_nonce=? WHERE id=? AND COALESCE(totp_nonce,'')=''",
                  secrets.token_hex(16), u["id"])
            u = h.one("SELECT * FROM users WHERE id=?", u["id"])
        secret = secret_for(key, u["id"], u["totp_nonce"])
        if request.method == "POST":
            typed = request.form.get("code", "")[:20]
            first = None if enrolled else matching_step(secret, typed)  # worked out once: the clock moves
            if not may_try(u["id"]):
                flash("Too many wrong codes. Wait 15 minutes.")
            elif enrolled and check(u, typed):
                h.limits.clear(("second step", u["id"]))
                h.sign_in(u, second_step=True)
                return redirect(url_for("home"))
            elif first:
                h.limits.clear(("second step", u["id"]))
                h.run("UPDATE users SET totp_on=1, totp_last=? WHERE id=?", first, u["id"])
                codes = give_codes(u["id"])
                h.sign_in(u, second_step=True)
                h.log(u["id"], "Set up two-factor sign-in")
                return render_template("recovery_codes.html", codes=codes)
            else:
                h.log(u["id"], "Typed a wrong two-factor code")
                flash("That code is not right. Check that your phone's clock is automatic, then try the newest code.")
        return render_template("two_factor.html", enrolled=enrolled,
                               secret=None if enrolled else " ".join(secret[i:i + 4] for i in range(0, 32, 4)))

    @app.route("/two-factor/qr.png")
    def two_factor_qr():
        u = pending()
        if not u or u["totp_on"] or not u["totp_nonce"]:  # shown only while setting up
            abort(404)
        out = io.BytesIO()
        qr_image(link(secret_for(key, u["id"], u["totp_nonce"]), u["email"])).save(out, "PNG")
        out.seek(0)
        return send_file(out, mimetype="image/png")

    def reset(uid):
        h.run("UPDATE users SET totp_on=0, totp_nonce='', totp_last=0, recovery='' WHERE id=?", uid)
        h.end_sessions(uid)

    @app.post("/account/two-factor")
    @h.need(*h.desk_roles)
    def two_factor_settings():
        uid, action = g.user["id"], request.form.get("action")
        refused = h.confirm_password(request.form.get("current", ""))
        if refused:
            flash("Current password is wrong." if refused == "wrong" else refused)
        elif not g.user["totp_on"]:
            flash("Two-factor sign-in is not set up yet.")
        elif not may_try(uid):
            flash("Too many wrong codes. Wait 15 minutes.")
        elif not check(g.user, request.form.get("code", "")[:20]):
            flash("That code is not right.")
        else:
            h.limits.clear(("second step", uid))
            if action == "codes":
                codes = give_codes(uid)
                h.log(uid, "Made new two-factor recovery codes")
                return render_template("recovery_codes.html", codes=codes)
            if action == "move":
                reset(uid)
                h.log(uid, "Removed the authenticator to set up another one")
                session.clear()
                flash("Sign in again to set up your new phone.")
                return redirect(url_for("login"))
        return redirect(url_for("account"))

    @app.cli.command("reset-2fa")
    @click.option("--email", prompt=True)
    def reset_2fa(email):
        """For a clinic account that lost both the phone and the recovery codes."""
        g.user = None
        u = h.one("SELECT id FROM users WHERE email=?", email.strip().lower())
        if not u:
            raise click.ClickException("No account has that email.")
        reset(u["id"])
        h.log(u["id"], "Two-factor sign-in reset from the server")
        click.echo("Reset. At the next sign-in that person sets up an authenticator again.")

    h.second_step_required, h.start_second_step, h.reset_second_step = required, start, reset
