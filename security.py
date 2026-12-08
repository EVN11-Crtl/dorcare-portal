"""Protections shared by the whole portal: passwords, attempt limits, sign-in sessions,
safe uploads and the browser security headers."""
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
MAX_SIGNED_IN = timedelta(hours=12)  # even a busy session has to sign in again
STAMP = "%Y-%m-%d %H:%M:%S"
MAX_PIXELS = 64_000_000  # room for 50-megapixel phone photos

# ---- passwords ----
COMMON = {"password", "passwordpassword", "qwerty", "qwertyuiop", "qwertyqwerty", "asdfghjkl", "iloveyou",
          "iloveyouforever", "welcome", "welcometodorsu", "letmein", "admin", "adminadmin", "administrator",
          "changeme", "dorsu", "dorsuhealth", "dorsuclinic", "davaooriental", "abcdefghijkl", "mahalkita",
          "mahalkoikaw"}


def password_problem(password, *about):
    """Why a new password is not acceptable, or "". `about` is the person's name, email and ID number.
    Length and "not guessable" matter; there are no rules about symbols or capitals."""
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
            return "Do not use your name, email or ID number in the password."
    return ""


# ---- attempt limits (kept in memory: they reset when the server restarts) ----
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
        """Count one try against every (key, limit). False, counting nothing, if one is already full.
        Checking and counting happen together, so tries sent at the same moment cannot all slip through."""
        with self.lock:
            if any(len(self._recent(key, window)) >= limit for key, limit in rules):
                return False
            if len(self.hits) > 20000:  # someone is inventing keys: start over rather than grow for ever
                self.hits.clear()
            for key, _ in rules:
                self.hits[key] = self.hits.get(key, []) + [time.time()]
            return True

    def allow(self, key, limit, window):
        return self.take([(key, limit)], window)

    def undo(self, key):
        """Give back one counted try."""
        with self.lock:
            if self.hits.get(key):
                self.hits[key].pop()

    def clear(self, key):
        with self.lock:
            self.hits.pop(key, None)

    def left(self, key, limit, window):
        """How many tries remain under this key."""
        with self.lock:
            return max(0, limit - len(self._recent(key, window)))

    def forget(self, email):
        """Drop the sign-in counters of one person, after their password was reset."""
        with self.lock:
            for key in [k for k in self.hits if isinstance(k, tuple) and k[0] in ("pair", "email") and k[1] == email]:
                del self.hits[key]


# ---- the sign-in pause, saved in the database so that nothing a visitor does can reset it ----
LOCK_SECONDS = 900


def block(run, key, email):
    """Pause sign-in under `key` for 15 minutes. A pause already running keeps its own end."""
    now = clock.now()
    run("DELETE FROM login_blocks WHERE until<=?", now.strftime(STAMP))
    run("INSERT INTO login_blocks(rule_key,who,until) VALUES(?,?,?) ON CONFLICT(rule_key) DO NOTHING",
        key, digest(email), (now + timedelta(seconds=LOCK_SECONDS)).strftime(STAMP))


def blocked_for(one, key):
    """Seconds still to wait under `key`, or 0."""
    row = one("SELECT until FROM login_blocks WHERE rule_key=?", key) if key else None
    if not row:
        return 0
    end = datetime.strptime(row["until"], STAMP)
    return max(0, int((end - clock.now().replace(microsecond=0)).total_seconds()))


def unblock(run, email):
    run("DELETE FROM login_blocks WHERE who=?", digest(email))


# ---- sign-in sessions, remembered on the server so that they can be ended ----
def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS login_blocks(rule_key TEXT PRIMARY KEY, who TEXT, until TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS sessions(sid TEXT PRIMARY KEY, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), created TEXT)")


def digest(sid):
    return hashlib.sha256(str(sid).encode()).hexdigest()  # the database never holds a usable cookie value


def oldest_allowed():
    return (clock.now() - MAX_SIGNED_IN).strftime(STAMP)


def start_session(run, uid):
    sid = secrets.token_urlsafe(24)
    run("DELETE FROM sessions WHERE created<?", oldest_allowed())
    run("INSERT INTO sessions(sid,user_id,created) VALUES(?,?,?)", digest(sid), uid,
        clock.now().strftime(STAMP))
    return sid


# every column of users except the two pictures, which only a few pages need
ACCOUNT = ("id email password name id_number role license active consent_at created qr_token course "
           "phone birthdate sex address department blood_type allergies emergency_name emergency_phone "
           "totp_nonce totp_on totp_last recovery email_alerts sms_alerts verified erased_at email_ok").split()
SIGNED_IN = ("SELECT " + ", ".join("u." + c for c in ACCOUNT)
             + ", CASE WHEN u.photo IS NULL THEN 0 ELSE 1 END AS has_photo"
             + ", CASE WHEN u.signature IS NULL THEN 0 ELSE 1 END AS has_signature "
             "FROM users u JOIN sessions s ON s.user_id=u.id "
             "WHERE u.id=? AND u.active=1 AND s.sid=? AND s.created>=?")


def signed_in_user(one, uid, sid):
    return one(SIGNED_IN, uid, digest(sid), oldest_allowed())


def end_sessions(run, uid, keep=None):
    """Sign a person out everywhere, except the session `keep` if given."""
    run("DELETE FROM sessions WHERE user_id=? AND sid!=?", uid, digest(keep) if keep else "")
    run("DELETE FROM reset_tokens WHERE user_id=?", uid)  # an emailed link must not outlive this
    # other devices stop being notified too
    run("DELETE FROM push_subs WHERE user_id=? AND sid!=?", uid, digest(keep) if keep else "")


# ---- uploads ----
def clean_image(path, kind):
    """Rewrite an uploaded picture from its pixels, so camera location and other hidden data,
    or anything appended to the file, is not kept. Raises if it is not a sound picture."""
    with Image.open(path) as im:
        if im.width * im.height > MAX_PIXELS:
            raise ValueError("too large")
        picture = ImageOps.exif_transpose(im)  # keep it the right way up
        if picture.mode.startswith("I"):  # 16-bit grey: scale to 8-bit, or it would turn white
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


# ---- web server ----
def trusted_hosts(base_url, extra):
    """Names this site answers to. Anything else is refused (stops DNS rebinding and
    forged links built from the Host header)."""
    names = ["localhost", "127.0.0.1", urlparse(base_url).hostname if base_url else None]
    return [n.strip() for n in names + extra.split(",") if n and n.strip()]


def add_headers(resp, https):
    page = resp.mimetype == "text/html"
    # the extra rules are for pages only: they would stop some browsers' own PDF viewer
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'"
        + ("; object-src 'none'; base-uri 'none'; form-action 'self'" if page else ""))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=(), payment=(), usb=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    if https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
