"""Email and text messages. Both stay off until the clinic sets them up.

Messages never contain names, ID numbers or health information: they only ask the person to sign in
(or, for a password reset, carry the one-time link).
"""
import logging
import os
import re
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

import click
import requests

import mailhtml

SMS_URL = "https://api.semaphore.co/api/v4/messages"
MAIL = ("PORTAL_SMTP_HOST", "PORTAL_SMTP_PORT", "PORTAL_SMTP_USER", "PORTAL_SMTP_PASSWORD", "PORTAL_MAIL_FROM",
        "PORTAL_BREVO_KEY")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"  # sends over HTTPS, for hosts that block the mail ports
SMS = ("PORTAL_SMS_KEY", "PORTAL_SMS_SENDER")
log = logging.getLogger("portal.outbox")


def mobile(number):
    """A Philippine mobile number as 09XXXXXXXXX, or ""."""
    digits = re.sub(r"[\s()-]", "", number or "")
    found = re.fullmatch(r"(?:\+?63|0)(9\d{9})", digits)
    return "0" + found.group(1) if found else ""


class Outbox:
    def __init__(self, data_dir, testing=False):
        self.data_dir, self.testing = data_dir, testing
        self.pool = None if testing else ThreadPoolExecutor(max_workers=2)

    def settings(self, filename, names):
        """From the file written by the setup command; environment variables win."""
        found = {}
        try:
            with open(os.path.join(self.data_dir, filename), encoding="utf-8-sig") as f:
                for line in f:
                    name, _, value = line.rstrip("\r\n").partition("=")
                    found[name.strip()] = value.strip()
        except FileNotFoundError:
            pass
        if not self.testing:  # a test must never send through this computer's real accounts
            found.update({n: os.environ[n] for n in names if os.environ.get(n)})
        return found

    def save(self, filename, values):
        path = os.path.join(self.data_dir, filename)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write("".join(f"{k}={str(v).strip()}\n" for k, v in values.items()))

    def mail_ready(self):
        s = self.settings("mail.env", MAIL)
        if s.get("PORTAL_BREVO_KEY") and s.get("PORTAL_MAIL_FROM"):
            return True
        return all(s.get(n) for n in ("PORTAL_SMTP_HOST", "PORTAL_SMTP_USER", "PORTAL_SMTP_PASSWORD"))

    def send_by_api(self, s, to, subject, body):
        """Brevo's web API: free hosts such as Render block the ordinary mail ports, but allow HTTPS."""
        base = (os.environ.get("PORTAL_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/")
        sender = s["PORTAL_MAIL_FROM"]
        answer = requests.post(BREVO_URL, timeout=20, headers={"api-key": s["PORTAL_BREVO_KEY"]},
                               json={"sender": {"name": "DOrCare", "email": sender}, "to": [{"email": to}],
                                     "subject": subject, "textContent": body,
                                     "htmlContent": mailhtml.render(subject, body, src=f"{base}/static/logo.png")})
        answer.raise_for_status()

    def sms_ready(self):
        return bool(self.settings("sms.env", SMS).get("PORTAL_SMS_KEY"))

    def send_mail(self, to, subject, body):
        s = self.settings("mail.env", MAIL)
        if s.get("PORTAL_BREVO_KEY") and s.get("PORTAL_MAIL_FROM"):
            return self.send_by_api(s, to, subject, body)
        message = EmailMessage()
        message["From"] = s.get("PORTAL_MAIL_FROM") or s["PORTAL_SMTP_USER"]
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        message.add_alternative(mailhtml.render(subject, body), subtype="html")  # the same words, nicely laid out
        message.get_payload()[1].add_related(mailhtml.logo_png(), "image", "png", cid="<logo>")
        host = s["PORTAL_SMTP_HOST"]
        try:
            port = int(s.get("PORTAL_SMTP_PORT") or 587)
        except ValueError:
            port = 587
        context = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
        with server:
            if port != 465:
                server.starttls(context=context)  # never send the password unencrypted
            server.login(s["PORTAL_SMTP_USER"], s["PORTAL_SMTP_PASSWORD"])
            server.send_message(message)

    def send_sms(self, number, text):
        s = self.settings("sms.env", SMS)
        data = {"apikey": s["PORTAL_SMS_KEY"], "number": number, "message": text}
        if s.get("PORTAL_SMS_SENDER"):
            data["sendername"] = s["PORTAL_SMS_SENDER"]
        answer = requests.post(SMS_URL, data=data, timeout=20)
        answer.raise_for_status()
        sent = answer.json()
        if not isinstance(sent, list) or not sent or sent[0].get("status") == "Failed":
            raise RuntimeError("The SMS service did not accept the message.")

    def later(self, send, *args):
        """Send without making the page wait; a failure is only logged."""
        def work():
            try:
                send(*args)
            except Exception as e:  # never let a mail problem break the website
                log.warning("Message not sent: %s", type(e).__name__)
        if self.pool:
            self.pool.submit(work)
        else:
            work()


def register(app, h, outbox):
    portal = "DOrCare"

    def alert(ids):
        """Tell people who asked for it that something is waiting. No details are included."""
        email_on, sms_on = outbox.mail_ready(), outbox.sms_ready()
        if not (email_on or sms_on):
            return
        address = app.config["BASE_URL"]
        text = f"{portal}: you have a new update. Sign in to see it." + (f" {address}" if address else "")
        for uid in ids:
            u = h.one("SELECT email, phone, email_alerts, sms_alerts FROM users WHERE id=? AND active=1", uid)
            if not u:
                continue
            if email_on and u["email_alerts"] and h.limits.allow(("mail alert", uid), 1, 600):
                outbox.later(outbox.send_mail, u["email"], f"New update in the {portal}",
                             text + "\n\nYou can turn these emails off under Account.\n")
            number = mobile(u["phone"])
            if (sms_on and u["sms_alerts"] and number and not h.limits.full(("sms day", uid), 5, 86400)
                    and h.limits.allow(("sms alert", uid), 1, 3600)):  # texts cost money
                h.limits.allow(("sms day", uid), 5, 86400)
                outbox.later(outbox.send_sms, number, text)

    h.alert = alert

    @app.cli.command("set-email")
    @click.option("--host", prompt="Mail server", default="smtp.gmail.com", show_default=True)
    @click.option("--port", prompt="Port", default=587, show_default=True, type=int)
    @click.option("--user", prompt="Email address that sends")
    @click.option("--password", prompt="App password (it stays hidden)", hide_input=True)
    def set_email(host, port, user, password):
        if host == "smtp.gmail.com":
            password = password.replace(" ", "")  # Google shows it in four groups
        outbox.save("mail.env", {"PORTAL_SMTP_HOST": host, "PORTAL_SMTP_PORT": port, "PORTAL_SMTP_USER": user,
                                 "PORTAL_SMTP_PASSWORD": password, "PORTAL_MAIL_FROM": user})
        click.echo("Saved. Now run:  flask --app app test-email --to your-own-address")

    @app.cli.command("test-email")
    @click.option("--to", prompt="Send a test to")
    def test_email(to):
        if not outbox.mail_ready():
            raise click.ClickException("Email is not set up. Run:  flask --app app set-email")
        try:
            outbox.send_mail(to, f"{portal} test", "Email from the portal is working.\n")
        except Exception as e:
            raise click.ClickException(f"Not sent: {type(e).__name__}: {e}")
        click.echo("Sent. Check the inbox and the spam folder.")

    @app.cli.command("set-sms")
    @click.option("--key", prompt="Semaphore API key (it stays hidden)", hide_input=True)
    @click.option("--sender", prompt="Approved sender name (blank for your default)", default="", show_default=False)
    def set_sms(key, sender):
        outbox.save("sms.env", {"PORTAL_SMS_KEY": key, "PORTAL_SMS_SENDER": sender})
        click.echo("Saved. Now run:  flask --app app test-sms --to 09XXXXXXXXX   (this costs one credit)")

    @app.cli.command("test-sms")
    @click.option("--to", prompt="Mobile number")
    def test_sms(to):
        number = mobile(to)
        if not outbox.sms_ready() or not number:
            raise click.ClickException("Run set-sms first, and give a number like 09XXXXXXXXX.")
        try:
            outbox.send_sms(number, f"{portal}: text messages are working.")
        except Exception as e:
            raise click.ClickException(f"Not sent: {type(e).__name__}")  # the details could include the key
        click.echo("Accepted by Semaphore. Check the phone.")
