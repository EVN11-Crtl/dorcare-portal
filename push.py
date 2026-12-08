"""Phone and computer notifications (Web Push). Free, and nothing to set up beyond HTTPS.

The message sent to the push service (Google, Apple, Mozilla or Microsoft) is EMPTY. The words shown on
the device are fixed in static/sw.js, so no name or health detail ever leaves the portal this way.
The signing key is worked out from secret.key, so there is no second key file to look after.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests
from flask import g, has_request_context, request

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
except ImportError:  # the rest of the portal works without it
    ec = None

log = logging.getLogger("portal.push")
COOKIE = "dorsu_push"  # remembers which subscription belongs to this browser
MOST_DEVICES = 10
# The server calls the address the browser gives it, so only real push services are accepted.
SERVICES = ("fcm.googleapis.com", ".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551  # of the P-256 curve


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS push_subs(digest TEXT PRIMARY KEY, endpoint TEXT NOT NULL, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), sid TEXT, created TEXT)")


def allowed(endpoint):
    found = re.fullmatch(r"https://([a-z0-9.-]+)(?::443)?/[!-\[\]-~]*", endpoint or "")  # no "\" or spaces
    if not found or len(endpoint) > 1000:
        return False
    host = found.group(1)
    return any(host.endswith(s) if s.startswith(".") else host == s for s in SERVICES)


def digest(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Signer:
    """The portal's VAPID identity (RFC 8292)."""

    def __init__(self, secret):
        seed = hmac.new(secret.encode(), b"web push signing key", hashlib.sha256).digest()
        self.key = ec.derive_private_key(int.from_bytes(seed, "big") % (ORDER - 1) + 1, ec.SECP256R1())
        self.public = b64(self.key.public_key().public_bytes(serialization.Encoding.X962,
                                                             serialization.PublicFormat.UncompressedPoint))

    def header(self, endpoint, contact):
        claims = {"aud": "https://" + urlsplit(endpoint).netloc, "exp": int(time.time()) + 12 * 3600,
                  "sub": contact}
        text = ".".join(b64(json.dumps(part, separators=(",", ":")).encode())
                        for part in ({"typ": "JWT", "alg": "ES256"}, claims))
        r, s = decode_dss_signature(self.key.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
        return f"vapid t={text}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={self.public}"


def signed_in(run, uid, session_digest):
    """Someone signed in on this browser: their own device stays, another person's stops being notified."""
    device = request.cookies.get(COOKIE)
    if device:
        run("DELETE FROM push_subs WHERE digest=? AND user_id!=?", device, uid)
        run("UPDATE push_subs SET sid=? WHERE digest=? AND user_id=?", session_digest, device, uid)


def signed_out(run, resp):
    device = request.cookies.get(COOKIE)
    if device:
        run("DELETE FROM push_subs WHERE digest=?", device)
        resp.delete_cookie(COOKIE)
    return resp


def register(app, h, store, session_digest):
    """session_digest(): the stored form of the current sign-in, so ending sessions also ends devices."""
    signer = Signer(app.config["SECRET_KEY"]) if ec else None
    pool = None if app.config.get("TESTING") else ThreadPoolExecutor(max_workers=4)

    def contact():
        """Push services ask who is sending: the portal's public address."""
        address = app.config["BASE_URL"]
        if not address.startswith("https://") and has_request_context() and request.is_secure:
            address = request.url_root.rstrip("/")
        return address if address.startswith("https://") else "https://localhost"

    def forget(device):
        con = store.connect()  # may run after the page has been answered
        try:
            with con:
                con.execute("DELETE FROM push_subs WHERE digest=?", (device,))
        finally:
            con.close()

    def deliver(device, endpoint, sender):
        """Returns the push service's status code, or 0 if it could not be reached."""
        try:
            status = requests.post(endpoint, data=b"", timeout=10, allow_redirects=False, headers={
                "Authorization": signer.header(endpoint, sender), "TTL": "86400", "Urgency": "normal",
                "Topic": "update"}).status_code
            if status in (404, 410):  # the browser dropped this subscription
                forget(device)
        except Exception as e:  # never let a notification problem break the website
            log.warning("Push not sent: %s", type(e).__name__)
            return 0
        if not 200 <= status < 300:
            log.warning("Push refused by %s: %s", urlsplit(endpoint).netloc, status)
        return status

    def notify_devices(ids):
        sender = contact()
        for at in range(0, len(ids), 500):
            group = ids[at:at + 500]
            marks = ",".join("?" * len(group))
            rows = h.q("SELECT p.digest, p.endpoint, p.user_id FROM push_subs p JOIN users u ON u.id=p.user_id "
                       f"WHERE u.active=1 AND p.user_id IN ({marks})", *group)
            # one a minute is plenty: the words are the same each time
            due = {uid for uid in {r["user_id"] for r in rows} if h.limits.allow(("push", uid), 1, 60)}
            for r in rows:
                if r["user_id"] in due:
                    if pool:
                        pool.submit(deliver, r["digest"], r["endpoint"], sender)
                    else:
                        deliver(r["digest"], r["endpoint"], sender)

    if signer:
        app.extensions["push"] = h
        earlier = h.alert

        def alert(ids):
            earlier(ids)  # email and text
            if ids:
                notify_devices(ids)

        h.alert = alert

    def this_device():
        """The signed-in person's subscription for this browser, if there is one."""
        device = request.cookies.get(COOKIE)
        return device and h.one("SELECT digest, endpoint FROM push_subs WHERE digest=? AND user_id=?",
                                device, g.user["id"])

    @app.context_processor
    def inject():
        return {"push_state": lambda: {"key": signer.public, "on": bool(this_device())} if signer else None}

    @app.post("/push/subscribe")
    @h.need()
    def push_subscribe():
        endpoint = request.form.get("endpoint", "")
        if not signer or not allowed(endpoint):
            return {"error": "This browser's notification service is not supported."}, 400
        if not h.limits.allow(("push subscribe", g.user["id"]), 20, 3600):
            return {"error": "Too many tries. Try again in an hour."}, 429
        device = digest(endpoint)
        h.run("DELETE FROM push_subs WHERE digest IN (?,?)", device, request.cookies.get(COOKIE, ""))
        h.run("INSERT INTO push_subs(digest,endpoint,user_id,sid,created) VALUES(?,?,?,?,?)",
              device, endpoint, g.user["id"], session_digest(), h.now())
        old = h.q("SELECT digest FROM push_subs WHERE user_id=? ORDER BY created DESC, digest", g.user["id"])
        for row in [r for r in old if r["digest"] != device][MOST_DEVICES - 1:]:
            h.run("DELETE FROM push_subs WHERE digest=?", row["digest"])
        h.log(g.user["id"], "Turned on device notifications")
        resp = app.json.response({"ok": True})
        resp.set_cookie(COOKIE, device, max_age=365 * 86400, httponly=True, samesite="Lax",
                        secure=app.config["SESSION_COOKIE_SECURE"])
        return resp

    @app.post("/push/unsubscribe")
    @h.need()
    def push_unsubscribe():
        h.log(g.user["id"], "Turned off device notifications")
        return signed_out(h.run, app.json.response({"ok": True}))

    @app.post("/push/test")
    @h.need()
    def push_test():
        row = signer and this_device()
        if not row:
            return {"message": "Notifications are not on for this device."}, 400
        if not h.limits.allow(("push test", g.user["id"]), 5, 600):
            return {"message": "Too many tests. Try again in 10 minutes."}, 429
        status = deliver(row["digest"], row["endpoint"], contact())
        if 200 <= status < 300:
            return {"message": "Sent. The notification should appear in a few seconds."}
        if status == 0:
            return {"message": "The server could not reach the notification service. Check its internet."}, 502
        return {"message": f"The notification service refused it (code {status}). "
                           "Turn notifications off, then on again."}, 502
