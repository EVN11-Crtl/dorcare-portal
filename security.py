import hashlib
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

from PIL import Image, ImageOps

import clock

MIN_PASSWORD, MAX_PASSWORD = 12, 128
MAX_SIGNED_IN = timedelta(hours=12)
STAMP = "%Y-%m-%d %H:%M:%S"
MAX_PIXELS = 64_000_000

COMMON = {"password", "passwordpassword", "qwerty", "qwertyuiop", "qwertyqwerty", "asdfghjkl", "iloveyou",
          "iloveyouforever", "welcome", "welcometokalinga", "letmein", "admin", "adminadmin", "administrator",
          "changeme", "kalinga", "kalingacare", "elderlycare", "linkedbycare", "abcdefghijkl", "mahalkita",
          "mahalkoikaw"}


def password_problem(password, *about):
    if len(password) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Password must be at most {MAX_PASSWORD} characters."
    low = password.lower()
    letters = re.sub(r"[^a-z]", "", low)
    if len(set(low)) < 5 or password.isdigit() or letters in COMMON or low in COMMON:
        return "That password is too easy to guess. Try a few unrelated words."
    for value in about:
        value = (value or "").lower().split("@")[0]
        if any(len(part) >= 4 and part in low for part in [value, *value.split()]):
            return "Do not use your name or email in the password."
    return ""


class Limiter:
    def __init__(self):
        self.hits, self.lock = {}, threading.Lock()

    def _recent(self, key, window):
        now = time.time()
        recent = [t for t in self.hits.get(key, ()) if now - t < window]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return recent

    def full(self, key, limit, window):
        with self.lock:
            return len(self._recent(key, window)) >= limit

    def take(self, rules, window):
        with self.lock:
            if any(len(self._recent(key, window)) >= limit for key, limit in rules):
                return False
            if len(self.hits) > 20000:
                self.hits.clear()
            for key, _ in rules:
                self.hits[key] = self.hits.get(key, []) + [time.time()]
            return True

    def allow(self, key, limit, window):
        return self.take([(key, limit)], window)

    def undo(self, key):
        with self.lock:
            if self.hits.get(key):
                self.hits[key].pop()

    def clear(self, key):
        with self.lock:
            self.hits.pop(key, None)

    def left(self, key, limit, window):
        with self.lock:
            return max(0, limit - len(self._recent(key, window)))

    def forget(self, email):
        with self.lock:
            for key in [k for k in self.hits if isinstance(k, tuple) and k[0] in ("pair", "email") and k[1] == email]:
                del self.hits[key]


LOCK_SECONDS = 900


def block(run, key, email):
    now = clock.now()
    run("DELETE FROM login_blocks WHERE until<=?", now.strftime(STAMP))
    run("INSERT INTO login_blocks(rule_key,who,until) VALUES(?,?,?) ON CONFLICT(rule_key) DO NOTHING",
        key, digest(email), (now + timedelta(seconds=LOCK_SECONDS)).strftime(STAMP))


def blocked_for(one, key):
    row = one("SELECT until FROM login_blocks WHERE rule_key=?", key) if key else None
    if not row:
        return 0
    end = datetime.strptime(row["until"], STAMP)
    return max(0, int((end - clock.now().replace(microsecond=0)).total_seconds()))


def unblock(run, email):
    run("DELETE FROM login_blocks WHERE who=?", digest(email))


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS login_blocks(rule_key TEXT PRIMARY KEY, who TEXT, until TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS sessions(sid TEXT PRIMARY KEY, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), created TEXT)")


def digest(sid):
    return hashlib.sha256(str(sid).encode()).hexdigest()


def oldest_allowed():
    return (clock.now() - MAX_SIGNED_IN).strftime(STAMP)


def start_session(run, uid):
    sid = secrets.token_urlsafe(24)
    run("DELETE FROM sessions WHERE created<?", oldest_allowed())
    run("INSERT INTO sessions(sid,user_id,created) VALUES(?,?,?)", digest(sid), uid,
        clock.now().strftime(STAMP))
    return sid


ACCOUNT = ("id email password name member_no role license active consent_at created qr_token "
           "phone birthdate sex address blood_type allergies emergency_name emergency_phone "
           "totp_nonce totp_on totp_last recovery email_alerts sms_alerts erased_at email_ok").split()
SIGNED_IN = ("SELECT " + ", ".join("u." + c for c in ACCOUNT)
             + ", CASE WHEN u.photo IS NULL THEN 0 ELSE 1 END AS has_photo"
             + ", CASE WHEN u.signature IS NULL THEN 0 ELSE 1 END AS has_signature "
             "FROM users u JOIN sessions s ON s.user_id=u.id "
             "WHERE u.id=? AND u.active=1 AND s.sid=? AND s.created>=?")


def signed_in_user(one, uid, sid):
    return one(SIGNED_IN, uid, digest(sid), oldest_allowed())


def end_sessions(run, uid, keep=None):
    run("DELETE FROM sessions WHERE user_id=? AND sid!=?", uid, digest(keep) if keep else "")
    run("DELETE FROM reset_tokens WHERE user_id=?", uid)
    run("DELETE FROM push_subs WHERE user_id=? AND sid!=?", uid, digest(keep) if keep else "")


def clean_image(path, kind):
    with Image.open(path) as im:
        if im.width * im.height > MAX_PIXELS:
            raise ValueError("too large")
        picture = ImageOps.exif_transpose(im)
        if picture.mode.startswith("I"):
            picture = picture.convert("I").point(lambda v: v * (1 / 256)).convert("L")
        if kind == "jpg":
            picture = picture.convert("RGB")
        elif picture.mode not in ("1", "L", "RGB", "RGBA") or "transparency" in picture.info:
            picture = picture.convert("RGBA")
        else:
            picture = picture.copy()
    picture.info = {}
    if kind == "jpg":
        picture.save(path, "JPEG", quality=92)
    else:
        picture.save(path, "PNG")


def trusted_hosts(base_url, extra):
    names = ["localhost", "127.0.0.1", urlparse(base_url).hostname if base_url else None]
    return [n.strip() for n in names + extra.split(",") if n and n.strip()]


def add_headers(resp, https, indexable=False):
    page = resp.mimetype == "text/html"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com"
        + ("; object-src 'none'; base-uri 'none'; form-action 'self'" if page else ""))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=(), payment=(), usb=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resp.headers["X-Robots-Tag"] = "index, follow" if indexable else "noindex, nofollow"
    if https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
