import sys

if sys.version_info < (3, 10):
    raise SystemExit("DOrCare needs Python 3.10 or newer (3.12 is what it was tested with). "
                     "You have " + sys.version.split()[0] + ". Install a newer Python from python.org.")
from markupsafe import Markup, escape
import functools
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

from flask.sessions import SecureCookieSessionInterface
from flask import (Flask, abort, flash, g, has_request_context, redirect,
                   render_template, request, send_file, send_from_directory, session, url_for)
from werkzeug.exceptions import InternalServerError, SecurityError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import IntegerConverter
from werkzeug.security import check_password_hash, generate_password_hash

import admin_views
import ai_reader
import announce
import chat
import cli
import clinic
import clock
import eprescription
import emailcheck
import database
import explain
import insights
import jobs
import maintenance
import mydata
import notify
import outbox
import passwordreset
import push
import evaluation
import record
import reports
import records
import security
import people
import speed
import submissions
import twofactor
import virusscan
import workflow
from settings import CLINIC_ROLES, DESK_ROLES, LISTED, MAGIC, PATIENT_ROLES, PER_PAGE, PROFILE

BASE = os.path.dirname(os.path.abspath(__file__))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
 password TEXT NOT NULL, name TEXT NOT NULL, id_number TEXT NOT NULL, role TEXT NOT NULL,
 license TEXT DEFAULT '', signature BLOB, active INTEGER DEFAULT 1, consent_at TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS labs(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 test_type TEXT, note TEXT, file TEXT, original TEXT, status TEXT DEFAULT 'pending',
 feedback TEXT, reviewer_id INTEGER REFERENCES users(id), reviewed TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS prescriptions(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 file TEXT, raw_text TEXT, draft TEXT, items TEXT, truth TEXT, cer REAL, wer REAL,
 status TEXT DEFAULT 'pending', note TEXT, reviewer_id INTEGER REFERENCES users(id), reviewed TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS certs(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 purpose TEXT, details TEXT, status TEXT DEFAULT 'pending', remarks TEXT, data TEXT, signature BLOB,
 token TEXT UNIQUE, seal TEXT, reviewer_id INTEGER REFERENCES users(id), reviewed TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, user_id INTEGER, actor_id INTEGER, action TEXT, created TEXT);
"""


def load_courses():
    groups = []
    with open(os.path.join(BASE, "data", "courses.txt"), encoding="utf-8-sig") as f:
        for line in map(str.strip, f):
            if line.startswith("[") and line.endswith("]"):
                groups.append((line[1:-1], []))
            elif line and not line.startswith("#") and groups:
                groups[-1][1].append(line)
    return groups


COURSE_GROUPS = load_courses()
COURSES = {course for _, names in COURSE_GROUPS for course in names}


def migrate(conn):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA + """
CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 purpose TEXT, time_in TEXT, time_out TEXT, recorded_by INTEGER REFERENCES users(id));
CREATE UNIQUE INDEX IF NOT EXISTS one_open_visit ON attendance(user_id) WHERE time_out IS NULL;
""")
    wanted = {"users": [f"{c} TEXT DEFAULT ''" for c in PROFILE] + ["photo BLOB", "qr_token TEXT",
                                                                    "course TEXT DEFAULT ''",
                                                                    "totp_nonce TEXT DEFAULT ''",
                                                                    "totp_on INTEGER DEFAULT 0",
                                                                    "totp_last INTEGER DEFAULT 0",
                                                                    "recovery TEXT DEFAULT ''",
                                                                    "email_alerts INTEGER DEFAULT 0",
                                                                    "sms_alerts INTEGER DEFAULT 0",
                                                                    "verified INTEGER DEFAULT 0",
                                                                    "erased_at TEXT DEFAULT ''",
                                                                    "email_ok INTEGER DEFAULT 1"],
              "prescriptions": ["engine TEXT DEFAULT 'ocr'", "ai_note TEXT DEFAULT ''"],
              "labs": ["ai TEXT", "ai_note TEXT DEFAULT ''"]}
    wanted["prescriptions"].append("ai_state TEXT DEFAULT 'done'")
    wanted["labs"].append("ai_state TEXT DEFAULT 'done'")
    wanted["prescriptions"].append("ai_ok INTEGER DEFAULT 0")
    wanted["labs"].append("ai_ok INTEGER DEFAULT 0")
    wanted["logs"] = ["ip TEXT DEFAULT ''"]
    for table in ("labs", "prescriptions", "certs"):
        wanted.setdefault(table, []).extend(["intake TEXT DEFAULT 'new'", "intake_note TEXT DEFAULT ''",
                                             "intake_by INTEGER", "intake_at TEXT"])
    for table, columns in wanted.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for column in columns:
            if column.split()[0] not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
    conn.execute("""CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY,
 prescription_id INTEGER NOT NULL REFERENCES prescriptions(id), editor_id INTEGER REFERENCES users(id),
 action TEXT, changes TEXT, comment TEXT, items TEXT, created TEXT)""")
    have = {r[1] for r in conn.execute("PRAGMA table_info(prescriptions)")}
    if "shared_at" not in have:
        conn.execute("ALTER TABLE prescriptions ADD COLUMN shared_at TEXT")
        conn.execute("UPDATE prescriptions SET shared_at=created")
    for column in ("translation TEXT DEFAULT ''", "edited_by INTEGER", "edited_at TEXT"):
        if column.split()[0] not in have:
            conn.execute("ALTER TABLE prescriptions ADD COLUMN " + column)
    for table in ("labs", "prescriptions", "certs"):
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "stage" not in have:
            for column in ("stage TEXT DEFAULT 'pending'", "stage_note TEXT DEFAULT ''",
                           "stage_by INTEGER", "stage_at TEXT"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            conn.execute(f"UPDATE {table} SET stage='verified' WHERE status IN ('verified','reviewed','approved')")
            conn.execute(f"UPDATE {table} SET stage='returned', stage_note=intake_note "
                         "WHERE status IN ('rejected','revoked') OR (intake='returned' AND status='pending')")
    for table in ("labs", "prescriptions", "certs"):
        conn.execute(f"UPDATE {table} SET stage='completed' WHERE stage='verified'")
        conn.execute(f"UPDATE {table} SET stage='wrong' WHERE stage='returned'")
    for (uid,) in conn.execute("SELECT id FROM users WHERE qr_token IS NULL").fetchall():
        conn.execute("UPDATE users SET qr_token=? WHERE id=?", (secrets.token_urlsafe(18), uid))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_qr_per_user ON users(qr_token)")
    notify.migrate(conn)
    chat.migrate(conn)
    security.migrate(conn)
    passwordreset.migrate(conn)
    records.migrate(conn)
    push.migrate(conn)
    eprescription.migrate(conn)
    clinic.migrate(conn)
    announce.migrate(conn)
    reports.migrate(conn)
    emailcheck.migrate(conn)
    for name, what in database.INDEXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {what}")
    conn.commit()


def now():
    return clock.now().strftime("%Y-%m-%d %H:%M:%S")


class Sessions(SecureCookieSessionInterface):
    def should_set_cookie(self, app, session):
        if request.endpoint in ("notification_count", "chat_updates"):
            return False
        return super().should_set_cookie(app, session)


def when(value):
    try:
        d = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value
    return f"{d:%b} {d.day}, {d.year}, {d.hour % 12 or 12}:{d:%M} {'PM' if d.hour >= 12 else 'AM'}"


class RecordNumber(IntegerConverter):

    def __init__(self, url_map):
        super().__init__(url_map, max=2**31 - 1)


NEW_KEY = []


def load_secret(data_dir):
    env = os.environ.get("PORTAL_SECRET_KEY", "").strip()
    if len(env) >= 32:
        return env
    key_file = os.path.join(data_dir, "secret.key")
    for _ in range(3):
        try:
            with open(key_file, encoding="utf-8") as f:
                found = f.read().strip()
            if len(found) >= 32:
                return found
        except FileNotFoundError:
            pass
        NEW_KEY.append(key_file)
        temp = f"{key_file}.{uuid.uuid4().hex}.tmp"
        with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
        try:
            os.link(temp, key_file)
        except FileExistsError:
            pass
        except OSError:
            if not os.path.exists(key_file):
                os.replace(temp, key_file)
        finally:
            try:
                os.remove(temp)
            except OSError:
                pass
        try:
            with open(key_file, encoding="utf-8") as f:
                if len(f.read().strip()) < 32:
                    os.replace(key_file, key_file + ".damaged")
        except FileNotFoundError:
            pass
    raise RuntimeError("Cannot create secret.key in " + data_dir + ". Check that the folder can be written to.")


def whole_number(text, default, low=1, high=65535):
    try:
        return min(max(int(str(text).strip()), low), high)
    except (TypeError, ValueError):
        return default


def create_app(config=None):
    app = Flask(__name__)
    app.session_interface = Sessions()
    app.url_map.converters["int"] = RecordNumber
    data_dir = (config or {}).get("DATA_DIR") or os.environ.get("PORTAL_DATA") or os.path.join(BASE, "instance")
    os.makedirs(os.path.join(data_dir, "uploads"), exist_ok=True)
    secret = load_secret(data_dir)
    app.config.update(
        DATA_DIR=data_dir, SECRET_KEY=secret, MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("PORTAL_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        BASE_URL=(os.environ.get("PORTAL_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/"))
    app.config.update(config or {})
    app.config.setdefault("REQUIRE_2FA", not app.config.get("TESTING"))
    https = app.config["SESSION_COOKIE_SECURE"]
    app.config["SESSION_COOKIE_NAME"] = "__Host-dorsu" if https else "dorsu_session"
    app.config["TRUSTED_HOSTS"] = security.trusted_hosts(app.config["BASE_URL"], os.environ.get("PORTAL_HOSTS", ""))
    if os.environ.get("PORTAL_PROXY") in ("1", "any"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    speed.register(app)
    limits = security.Limiter()
    box = outbox.Outbox(data_dir, testing=bool(app.config.get("TESTING")))
    app.extensions["outbox"] = box
    no_such_user = generate_password_hash(secrets.token_hex(16))

    url = app.config.get("DATABASE_URL")
    if url is None:
        url = "" if app.config.get("TESTING") else database.saved_url(data_dir)
    store = database.Database(data_dir, url)
    app.extensions["database"] = store

    def db():
        if "db" not in g:
            g.db = store.connect()
        return g.db

    def q(sql, *args):
        return db().execute(sql, args).fetchall()

    def one(sql, *args):
        return db().execute(sql, args).fetchone()

    def run(sql, *args):
        cur = db().execute(sql, args)
        db().commit()
        return cur

    def log(user_id, action):
        run("INSERT INTO logs(user_id,actor_id,action,created,ip) VALUES(?,?,?,?,?)",
            user_id, g.user["id"] if g.get("user") else user_id, action, now(),
            (request.remote_addr or "") if has_request_context() else "")

    @app.teardown_appcontext
    def close(_):
        conn = g.pop("db", None)
        if conn:
            conn.close()

    ai_reader.ENV_FILE = os.path.join(data_dir, "ai.env")
    ai_reader.DOTENV = None if app.config.get("TESTING") else os.path.join(BASE, ".env")
    if store.cloud:
        try:
            store.create_cloud_tables()
        except Exception as e:
            raise RuntimeError("Cannot use the cloud database. Run: python database.py --check   "
                               "(or: python database.py --off  to use the file on this computer)") from e
    with app.app_context():
        if store.cloud:
            chat.recover(db())
        else:
            migrate(db())
        if NEW_KEY and one("SELECT COUNT(*) AS n FROM users")["n"]:
            app.logger.warning("A NEW secret.key was made but accounts already exist. Anyone using two-step "
                               "sign-in must be reset, and old certificate seals will not verify. If you "
                               "have the old secret.key, put it back in %s.", data_dir)
        NEW_KEY.clear()
        for table in ("labs", "prescriptions"):
            run(f"UPDATE {table} SET ai_state='done', ai_note='Automatic reading was interrupted.' "
                "WHERE ai_state='running'")

    reader = jobs.Reader(store.connect,
                         sync=app.config.get("AI_SYNC", app.config.get("TESTING", False)))
    app.extensions["reader"] = reader
    assistant = chat.Assistant(store.connect, sync=reader.sync)
    app.extensions["assistant"] = assistant

    @app.before_request
    def load_user():
        g.user = None
        if isinstance(request.routing_exception, SecurityError):
            return "This address is not allowed for this site. See PORTAL_HOSTS in README.md.", 400
        if request.endpoint in ("static", "manifest", "service_worker"):
            return
        uid = session.get("uid")
        fresh = False
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            fresh = bool(sent) and hmac.compare_digest(sent.encode(), session.get("csrf", "").encode())
        if uid:
            g.user = security.signed_in_user(one, uid, session.get("sid", ""))
            if g.user and not session.get("mfa") and helpers.second_step_required(g.user):
                g.user = None
            if not g.user:
                lock = session.get("lock")
                session.clear()
                if lock:
                    session["lock"] = lock
                if request.method == "POST" and request.endpoint != "login":
                    flash("Please sign in again.")
                    return redirect(url_for("login"))
        if request.method == "POST" and not fresh:
            if request.endpoint in ("login", "register") and not g.user:
                flash("That page was open for too long or in another tab. Please try again.")
                return render_template(request.endpoint + ".html", form=request.form if request.endpoint == "register" else {}), 400
            abort(400, "Your form expired. Go back, reload the page and try again.")

    @app.after_request
    def headers(resp):
        security.add_headers(resp, https)
        if request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def inject():
        def csrf():
            if "csrf" not in session:
                session["csrf"] = secrets.token_hex(16)
            return session["csrf"]
        return {"csrf_token": csrf, "user": g.get("user"), "CLINIC": CLINIC_ROLES,
                "COURSE_GROUPS": COURSE_GROUPS, "cloud": store.cloud, "STAGES": workflow.STAGES, "stage_choices": workflow.choices, "stage_label": workflow.label,
                "ai_status": ai_reader.status}

    @app.template_global()
    def progress(r):
        keys = r.keys()
        if "draft" in keys and r["ai_state"] == "running" and r["stage"] == "pending":
            return "reading", "reading"
        if r["status"] == "revoked":
            return "wrong", "revoked"
        if "draft" in keys and not r["shared_at"] and r["stage"] == "pending":
            return "private", "not shared"
        kind = "prescription" if "draft" in keys else "other"
        return r["stage"], workflow.label(kind, r["stage"])

    app.jinja_env.globals.update(how_to_take=explain.sentence, short_codes=explain.codes,
                                 kind_name=workflow.NAMES.get)
    app.jinja_env.filters["fullnames"] = workflow.full_names
    app.jinja_env.filters["when"] = when
    app.jinja_env.filters["softwrap"] = lambda text: Markup(str(escape(str(text or ""))).replace("@", "@<wbr>").replace(".", ".<wbr>"))
    app.jinja_env.filters["fromjson"] = lambda s: json.loads(s or "[]")

    def need(*roles):
        def wrap(view):
            @functools.wraps(view)
            def inner(*a, **kw):
                if not g.user:
                    return redirect(url_for("login", next=request.full_path.rstrip("?")) if request.method == "GET" else url_for("login"))
                if roles and g.user["role"] not in roles:
                    abort(403)
                return view(*a, **kw)
            return inner
        return wrap

    def owned(table, rid):
        row = one(f"SELECT t.*, u.name patient, u.id_number, u.course, r.name reviewer FROM {table} t "
                  "JOIN users u ON u.id=t.user_id LEFT JOIN users r ON r.id=t.reviewer_id WHERE t.id=?", rid)
        private = table == "prescriptions" and row and not row["shared_at"]
        if not row or (row["user_id"] != g.user["id"] and (g.user["role"] not in DESK_ROLES or private)):
            abort(404)
        return row

    def listing(table):
        if g.user["role"] in CLINIC_ROLES:
            where, args = ("t.shared_at IS NOT NULL" if table == "prescriptions" else "1=1"), ()
            order = "(t.stage='pending') DESC, t.id DESC"
        else:
            where, args, order = "t.user_id=?", (g.user["id"],), "t.id DESC"
        total = one(f"SELECT COUNT(*) n FROM {table} t WHERE {where}", *args)["n"]
        pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
        page = min(max(request.args.get("page", 1, type=int) or 1, 1), pages)
        rows = q(f"SELECT {LISTED[table]}, u.name patient FROM {table} t JOIN users u ON u.id=t.user_id "
                 f"WHERE {where} ORDER BY {order} LIMIT {PER_PAGE} OFFSET ?", *args, (page - 1) * PER_PAGE)
        return {"rows": rows, "paging": {"total": total, "page": page, "pages": pages}}

    def save_upload(field, kinds):
        f = request.files.get(field)
        if not f or not f.filename:
            raise ValueError("Choose a file to upload.")
        head = f.stream.read(8)
        f.stream.seek(0)
        ext = next((k for k in kinds if head.startswith(MAGIC[k])), None)
        if not ext:
            raise ValueError("Unsupported file. Allowed: " + ", ".join(kinds).upper())
        name = f"{uuid.uuid4().hex}.{ext}"
        path = os.path.join(data_dir, "uploads", name)
        try:
            f.save(path)
        except OSError:
            app.logger.exception("Could not save an upload (disk full or folder not writable)")
            try:
                os.remove(path)
            except OSError:
                pass
            raise ValueError("The file could not be saved on the server. Please tell the clinic.")
        try:
            if not virusscan.check_upload(path, ext):
                app.logger.warning("An upload was accepted without a virus scan. Run: python virusscan.py")
        except ValueError:
            try:
                os.remove(path)
            except OSError:
                pass
            log(g.user["id"], "An upload was refused by the file check")
            raise
        if ext != "pdf":
            try:
                security.clean_image(path, ext)
            except Exception:
                try:
                    os.remove(path)
                except OSError:
                    pass
                raise ValueError("That image is damaged or too large.")
        return name, f.filename[:120]

    def serve(name):
        path = os.path.join(data_dir, "uploads", os.path.basename(name or ""))
        if not os.path.isfile(path):
            abort(404)
        return send_file(path)

    def may_submit():
        if limits.allow(("submit", g.user["id"]), 20, 3600):
            return True
        flash("Too many submissions in one hour. Please try again later.")
        return False

    def confirm_password(typed):
        key = ("confirm", g.user["id"])
        if not limits.allow(key, 5, 900):
            return "Too many wrong passwords. Wait 15 minutes."
        if len(typed) <= 1000 and check_password_hash(g.user["password"], typed):
            limits.clear(key)
            return ""
        log(g.user["id"], "Typed a wrong password to confirm a change")
        return "wrong"

    def seal(data, signature, token):
        msg = data.encode() + hashlib.sha256(signature).digest() + token.encode()
        return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()

    def verify_url(token):
        return public_url("verify", token)

    def public_url(endpoint, token):
        if app.config["BASE_URL"]:
            return app.config["BASE_URL"] + url_for(endpoint, token=token)
        return url_for(endpoint, token=token, _external=True)

    def new_account(form, role):
        email = form.get("email", "").strip().lower()
        name = form.get("name", "").strip()[:100]
        idno = form.get("id_number", "").strip()[:30]
        pw = form.get("password", "")
        if "@" not in email or not name or not idno:
            raise ValueError("Fill in your name, ID number and a valid email.")
        course = form.get("course", "").strip() if role == "student" else ""
        if role == "student" and course not in COURSES:
            raise ValueError("Choose your course.")
        weak = security.password_problem(pw, email, name, idno)
        if weak:
            raise ValueError(weak)
        if one("SELECT 1 FROM users WHERE email=?", email):
            raise ValueError("That email already has an account.")
        if one("SELECT 1 FROM users WHERE lower(id_number)=lower(?) AND role!='admin'", idno) and role != "admin":
            raise ValueError("That ID number already has an account. Ask the clinic for help.")
        uid = run("INSERT INTO users(email,password,name,id_number,role,license,consent_at,created,qr_token,course) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", email, generate_password_hash(pw), name, idno, role,
                   form.get("license", "").strip()[:40], now() if form.get("consent") else None, now(),
                   secrets.token_urlsafe(18), course).lastrowid
        if role in PATIENT_ROLES:
            helpers.mark_verified(uid)
        return uid

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            if not limits.allow(("register", request.remote_addr), 30, 3600):
                flash("Too many new accounts from this connection. Try again in an hour.")
                return render_template("register.html", form=request.form), 429
            role = request.form.get("role")
            try:
                if role not in PATIENT_ROLES:
                    raise ValueError("Choose student, instructor or staff.")
                if not request.form.get("consent"):
                    raise ValueError("Consent is required under the Data Privacy Act of 2012.")
                birthdate = None
                if helpers.records_loaded():
                    guess = ("id match", request.remote_addr)
                    if limits.full(guess, 10, 3600):
                        raise ValueError("Too many details that did not match. Try again in an hour, or ask the clinic.")
                    if helpers.records_ask_birthdate():
                        birthdate = request.form.get("birthdate", "")[:10]
                    if not helpers.record_matches(request.form.get("id_number", "")[:30],
                                                  request.form.get("name", "").strip()[:100], role, birthdate):
                        limits.allow(guess, 10, 3600)
                        raise ValueError(records.NO_MATCH)
                uid = new_account(request.form, role)
                if birthdate:
                    run("UPDATE users SET birthdate=? WHERE id=?", birthdate, uid)
                log(uid, "Created an account and gave data privacy consent")
                if helpers.start_email_check(uid, request.form.get("email", "").strip().lower()):
                    flash("Account created. We sent a link to your email. Open it to confirm, then sign in.")
                else:
                    flash("Account created. You can sign in now.")
                return redirect(url_for("login"))
            except ValueError as e:
                flash(str(e))
            return render_template("register.html", form=request.form)
        return render_template("register.html", form={})

    def sign_in(u, second_step=False):
        old = session.get("sid")
        if old:
            run("DELETE FROM sessions WHERE sid=?", security.digest(old))
        session.clear()
        session.permanent = True
        session["uid"], session["sid"] = u["id"], security.start_session(run, u["id"])
        if second_step:
            session["mfa"] = True
        g.user = security.signed_in_user(one, u["id"], session["sid"])
        push.signed_in(run, u["id"], security.digest(session["sid"]))
        log(u["id"], "Signed in")

    def paused_page(key, wait, status=200):
        session["lock"], session.permanent = key, True
        return render_template("login.html", wait=wait), status

    def return_to(value):
        value = value or ""
        if (value.startswith("/") and not value.startswith("//") and "\\" not in value and len(value) < 300
                and value.isprintable() and not value.startswith(("/login", "/logout", "/keepalive", "/healthz"))):
            return value
        return None

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()[:200]
            password, ip = request.form.get("password", ""), request.remote_addr
            watched = ((("pair", email, ip), 5), (("email", email), 15), (("ip", ip), 40))
            pair = security.digest(f"{email}|{ip}")
            for key in (session.get("lock"), pair):
                wait = security.blocked_for(one, key)
                if wait:
                    return paused_page(key, wait, 429)
            if not limits.take(watched, 900):
                security.block(run, pair, email)
                return paused_page(pair, security.blocked_for(one, pair), 429)
            u = one("SELECT * FROM users WHERE email=? AND active=1", email)
            right = len(password) <= 1000 and check_password_hash(u["password"] if u else no_such_user, password)
            if u and right:
                for key, _ in watched[:2]:
                    limits.clear(key)
                limits.undo(("ip", ip))
                if helpers.second_step_required(u):
                    if session.get("sid"):
                        run("DELETE FROM sessions WHERE sid=?", security.digest(session["sid"]))
                    return helpers.start_second_step(u)
                sign_in(u)
                return redirect(return_to(request.form.get("next")) or url_for("home"))
            paused = any(limits.full(key, most, 900) for key, most in watched)
            known = one("SELECT id FROM users WHERE email=?", email)
            g.user = None
            who = known["id"] if known else None
            log(who, "Failed sign-in" if known else f"Failed sign-in, unknown email {email[:80]}")
            if paused:
                log(who, "Sign-in paused for 15 minutes after too many wrong attempts")
                security.block(run, pair, email)
                return paused_page(pair, security.blocked_for(one, pair))
            tries = limits.left(watched[0][0], watched[0][1], 900)
            flash("Wrong email or password. Press Show to check what was filled in."
                  + (f" {tries} {'try' if tries == 1 else 'tries'} left before a 15-minute pause." if tries <= 2 else ""))
            return render_template("login.html")
        wait = security.blocked_for(one, session.get("lock"))
        if not wait:
            session.pop("lock", None)
        return render_template("login.html", wait=wait)

    @app.post("/logout")
    def logout():
        if g.user:
            run("DELETE FROM sessions WHERE sid=?", security.digest(session.get("sid", "")))
            log(g.user["id"], "Signed out")
        lock = session.get("lock")
        session.clear()
        if lock:
            session["lock"], session.permanent = lock, True
        return push.signed_out(run, redirect(url_for("login")))

    def whole_user():
        return one("SELECT * FROM users WHERE id=?", g.user["id"])


    helpers = SimpleNamespace(q=q, one=one, run=run, log=log, need=need, now=now, new_account=new_account,
                              clinic_roles=CLINIC_ROLES, patient_roles=PATIENT_ROLES,
                              limits=limits, courses=COURSES, end_sessions=lambda uid: security.end_sessions(run, uid),
                              unlock=lambda email: (security.unblock(run, email), limits.forget(email)),
                              db=db, desk_roles=DESK_ROLES, sign_in=sign_in, confirm_password=confirm_password,
                              owned=owned, listing=listing, save_upload=save_upload, serve=serve, may_submit=may_submit,
                              verify_url=verify_url, seal=seal, whole_user=whole_user, reader=reader, data_dir=data_dir,
                              box=box, store=store)
    submissions.register(app, helpers)
    people.register(app, helpers)
    cli.register(app, helpers)
    outbox.register(app, helpers, box)
    push.register(app, helpers, store, lambda: security.digest(session.get("sid", "")))
    twofactor.register(app, helpers)
    passwordreset.register(app, helpers, box)
    emailcheck.register(app, helpers, box)
    records.register(app, helpers)
    admin_views.register(app, helpers)
    workflow.register(app, helpers)
    eprescription.register(app, helpers, seal, public_url)
    notify.register(app, helpers)
    chat.register(app, helpers, assistant)
    clinic.register(app, helpers)
    announce.register(app, helpers)
    insights.register(app, helpers)
    mydata.register(app, helpers)
    reports.register(app, helpers)
    evaluation.register(app, helpers)
    record.register(app, helpers)
    scheduler = maintenance.Scheduler(app, store)
    maintenance.register(app, helpers, box, scheduler)
    app.config["MAINTENANCE_ON"] = not (app.config.get("TESTING") or os.environ.get("PORTAL_NO_SCHEDULER"))
    if app.config["MAINTENANCE_ON"]:
        scheduler.start()

    @app.route("/manifest.webmanifest")
    def manifest():
        return send_from_directory(app.static_folder, "manifest.webmanifest", mimetype="application/manifest+json")

    @app.route("/sw.js")
    def service_worker():
        return send_from_directory(app.static_folder, "sw.js", mimetype="text/javascript")

    if store.cloud:
        import psycopg

        @app.errorhandler(psycopg.OperationalError)
        def unreachable(e):
            app.logger.warning("Database not reachable: %s", e)
            return ("The database cannot be reached right now. Check the internet connection, then reload. "
                    "A free Supabase project pauses after a week without use: restore it in the dashboard.",
                    503, {"Content-Type": "text/plain; charset=utf-8"})

    @app.errorhandler(sqlite3.OperationalError)
    def busy(e):
        if not any(word in str(e).lower() for word in ("locked", "busy")):
            app.logger.exception("Database error")
            return error(InternalServerError())
        app.logger.warning("Database busy: %s", e)
        return ("The system is busy for a moment. Please wait a few seconds and try again.",
                503, {"Content-Type": "text/plain; charset=utf-8", "Retry-After": "5"})

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(429)
    @app.errorhandler(500)
    def error(e):
        return render_template("error.html", e=e), e.code

    return app


def bootstrap_admin(app):
    email, password = os.environ.get("PORTAL_ADMIN_EMAIL", "").strip(), os.environ.get("PORTAL_ADMIN_PASSWORD", "")
    if not (email and password):
        return
    done = app.test_cli_runner().invoke(args=["create-admin", "--email", email, "--name",
                                              os.environ.get("PORTAL_ADMIN_NAME", "Administrator"),
                                              "--password", password])
    print("Administrator ready." if done.exit_code == 0 else "Administrator not created (already there, or: "
          + done.output.strip()[:120] + ")", flush=True)


def main():
    app = create_app()
    port = whole_number(os.environ.get("PORT"), 5000)
    host = os.environ.get("PORTAL_HOST", "127.0.0.1")
    bootstrap_admin(app)
    try:
        from waitress import serve
    except ImportError:
        print("For a faster, sturdier server run:  python -m pip install -r requirements.txt")
        return app.run(host=host, port=port)
    proxy = {}
    if os.environ.get("PORTAL_PROXY") == "1":
        proxy = {"trusted_proxy": "127.0.0.1", "trusted_proxy_count": 1,
                 "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"}}
    elif os.environ.get("PORTAL_PROXY") == "any":
        proxy = {"trusted_proxy": "*", "trusted_proxy_count": 1,
                 "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"}}
    print(f"DOrCare (DOrSU Health and Wellness) is running at http://{host}:{port}   (Ctrl+C stops it)", flush=True)
    serve(app, host=host, port=port, threads=8, ident=None, **proxy)


if __name__ == "__main__":
    main()
