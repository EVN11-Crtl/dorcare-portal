"""Where the portal keeps its records: a SQLite file on this computer (the default), or a
Supabase PostgreSQL database.

    python database.py            connect a Supabase database
    python database.py --check    test the saved connection
    python database.py --off      go back to the file on this computer

The rest of the portal writes its queries once, in SQLite's style; `translate` adapts them
for PostgreSQL. Uploaded files and secret.key stay on this computer either way.
"""
import getpass
import os
import re
import sqlite3
import sys
import threading
import time
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_FILE = os.path.join(HERE, "supabase", "schema.sql")
SETTING = "PORTAL_DATABASE_URL"
# tables whose new row number the portal wants back
NUMBERED = {"users", "labs", "prescriptions", "certs", "logs", "attendance", "revisions",
            "notifications", "chats", "chat_messages", "erx", "visits", "medicines", "dispenses",
            "announcements", "problem_reports"}


# what the pages search by. Without these, long lists are read from end to end for every row shown.
INDEXES = (
    ("labs_for", "labs(user_id)"),
    ("prescriptions_shared", "prescriptions(user_id, shared_at)"),
    ("certs_for", "certs(user_id)"),
    ("erx_for", "erx(user_id)"),
    ("logs_for", "logs(user_id, id)"),
    ("notifications_unread", "notifications(user_id) WHERE read_at IS NULL"),
    ("notifications_unopened", "notifications(user_id, kind, rid) WHERE opened_at IS NULL"),
    ("notifications_list", "notifications(user_id, id)"),
    ("chats_for", "chats(user_id)"),
    ("chat_messages_from", "chat_messages(user_id, created)"),
    ("sessions_for", "sessions(user_id)"),
    ("attendance_for", "attendance(user_id)"),
    ("attendance_day", "attendance((substr(time_in,1,10)))"),
    ("users_idno", "users((lower(id_number)))"),
    ("revisions_for", "revisions(prescription_id)"),
    ("push_subs_for", "push_subs(user_id)"),
    ("erx_doctor", "erx(doctor_id)"),
    ("chats_doctor", "chats(doctor_id)"),
    ("visits_for", "visits(user_id, id)"),
    ("visits_day", "visits((substr(visited,1,10)))"),
    ("dispenses_visit", "dispenses(visit_id)"),
    ("dispenses_medicine", "dispenses(medicine_id, id)"),
    ("stock_log_medicine", "stock_log(medicine_id, id)"),
    ("announcements_list", "announcements(audience, id)"),
    ("reset_tokens_for", "reset_tokens(user_id)"),
    ("email_tokens_for", "email_tokens(user_id)"),
    ("reports_open", "problem_reports(handled_at, id)"),
    ("reports_user", "problem_reports(user_id)"),
    ("reports_handler", "problem_reports(handled_by)"),
    ("certs_reviewer", "certs(reviewer_id)"),
    ("labs_reviewer", "labs(reviewer_id)"),
    ("prescriptions_reviewer", "prescriptions(reviewer_id)"),
    ("attendance_recorder", "attendance(recorded_by)"),
    ("revisions_editor", "revisions(editor_id)"),
    ("visits_staff", "visits(staff_id)"),
    ("visits_updater", "visits(updated_by)"),
    ("dispenses_by", "dispenses(by_id)"),
    ("stock_log_by", "stock_log(by_id)"),
    ("announcements_author", "announcements(author_id)"),
)


def saved_url(data_dir):
    """The environment variable first, then the db.env file written by this script."""
    if os.environ.get(SETTING):
        return os.environ[SETTING].strip()
    try:
        with open(os.path.join(data_dir, "db.env"), encoding="utf-8-sig") as f:
            for line in f:
                name, _, value = line.partition("=")
                if name.strip() == SETTING:
                    return value.strip()
    except FileNotFoundError:
        pass
    return ""


def translate(sql):
    """SQLite-style SQL to PostgreSQL. Returns (sql, whether a new id comes back)."""
    insert = re.match(r"\s*INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+(\w+)", sql, re.IGNORECASE)
    ignore = re.match(r"\s*INSERT\s+OR\s+IGNORE\s", sql, re.IGNORECASE)
    parts = re.split(r"('(?:[^']|'')*')", sql)  # odd positions are quoted text: leave their words alone
    for n, part in enumerate(parts):
        part = part.replace("%", "%%")
        if n % 2 == 0:
            # SQLite's LIKE ignores capitals and has no escape character
            part = re.sub(r"\bLIKE\s+\?", "ILIKE ? ESCAPE ''", part)
            part = re.sub(r"\bLIKE\b", "ILIKE", part).replace("?", "%s")
            part = re.sub(r"\bINSERT\s+OR\s+IGNORE\b", "INSERT", part)
        parts[n] = part
    sql = "".join(parts)
    if ignore:
        sql += " ON CONFLICT DO NOTHING"
    returning = bool(insert) and insert.group(1).lower() in NUMBERED
    if returning:
        sql += " RETURNING id"
    return sql, returning


class Row:
    """A result row readable by position or column name, like sqlite3.Row."""
    __slots__ = ("_names", "_values")

    def __init__(self, names, values):
        self._names, self._values = names, values

    def __getitem__(self, key):
        if isinstance(key, str):
            if key not in self._names:
                raise IndexError("No item with that key")
            key = self._names.index(key)
        return self._values[key]

    def keys(self):
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)


class Result:
    def __init__(self, rows, rowcount, lastrowid):
        self.rows, self.rowcount, self.lastrowid = rows, rowcount, lastrowid

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def __iter__(self):
        return iter(self.fetchall())


class Postgres:
    """One borrowed PostgreSQL connection that behaves like the sqlite3 one the portal uses.
    Every statement is saved at once, except inside `with connection:`."""

    def __init__(self, pool):
        self.pool, self.raw = pool, pool.take()
        self.block = None

    def execute(self, sql, args=()):
        sql, returning = translate(sql)
        # PostgreSQL text cannot hold the NUL character
        args = tuple(a.replace("\x00", "") if isinstance(a, str) else a for a in args)
        cursor = self.raw.cursor()
        cursor.execute(sql, args)
        rows = []
        if cursor.description:
            names = [column.name for column in cursor.description]
            rows = [Row(names, values) for values in cursor.fetchall()]
        new_id = None
        if returning:
            new_id, rows = (rows[0][0] if rows else None), []
        return Result(rows, cursor.rowcount, new_id)

    def commit(self):
        pass

    def __enter__(self):
        self.block = self.raw.transaction()
        self.block.__enter__()
        return self

    def __exit__(self, *error):
        return self.block.__exit__(*error)

    def close(self):
        if self.raw is not None:
            self.pool.give_back(self.raw)
            self.raw = None


class Pool:
    """Reuses a few connections, because opening one to a far-away server is slow."""
    MOST, KEEP = 10, 5  # Supabase's free plan allows only a small number at once

    def __init__(self, url):
        self.url, self.idle = url, []
        self.lock, self.room = threading.Lock(), threading.BoundedSemaphore(self.MOST)

    def open(self):
        import psycopg  # only needed for a cloud database
        # values are placed into the query on this side, so no prepared statements are left on the pooler
        raw = psycopg.connect(self.url, autocommit=True, cursor_factory=psycopg.ClientCursor, connect_timeout=10)
        raw.cursor().execute("SET search_path TO portal")
        return raw

    def take(self):
        import psycopg
        if not self.room.acquire(timeout=20):
            raise psycopg.OperationalError("All database connections are busy.")
        try:
            while True:
                with self.lock:
                    if not self.idle:
                        break
                    raw, since = self.idle.pop()
                try:
                    if raw.closed or raw.broken:
                        raise psycopg.OperationalError("closed")
                    if time.time() - since > 30:  # the server may have dropped it while it waited
                        raw.cursor().execute("SELECT 1")
                    return raw
                except psycopg.Error:
                    raw.close()
            return self.open()
        except BaseException:
            self.room.release()
            raise

    def give_back(self, raw):
        with self.lock:
            if not (raw.closed or raw.broken) and len(self.idle) < self.KEEP:
                self.idle.append((raw, time.time()))
            else:
                raw.close()
        self.room.release()


class Database:
    def __init__(self, data_dir, url=""):
        self.url, self.path = url, os.path.join(data_dir, "portal.db")
        self.pool = Pool(url) if url else None

    @property
    def cloud(self):
        return bool(self.url)

    def connect(self):
        if self.cloud:
            return Postgres(self.pool)
        con = sqlite3.connect(self.path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA synchronous=NORMAL")  # safe with the write-ahead log, and much quicker to save
        return con

    def create_cloud_tables(self):
        with open(SCHEMA_FILE, encoding="utf-8") as f:
            script = f.read()
        con = self.connect()
        try:
            with con:  # all of it or none of it
                con.raw.cursor().execute(script)  # no values, so several statements may go together
        finally:
            con.close()

    def self_test(self):
        """Write, read and undo a made-up row. Raises if something does not work."""
        import psycopg
        con = self.connect()
        try:
            with con.raw.transaction():
                new = con.execute("INSERT INTO users(email,password,name,id_number,role,photo) VALUES(?,?,?,?,?,?)",
                                  ("check@example.invalid", "x", "O'Brien 100% \\ test", "CHECK", "check",
                                   b"\x00\x01\xff")).lastrowid
                row = con.execute("SELECT * FROM users WHERE id=? AND name LIKE ? AND julianday(?)>0",
                                  (new, "%o'brien%", "2026-01-01 00:00:00")).fetchone()
                if not row or row["name"] != "O'Brien 100% \\ test" or bytes(row["photo"]) != b"\x00\x01\xff":
                    raise RuntimeError("The database did not return what was written.")
                raise psycopg.Rollback()  # leave nothing behind
        finally:
            con.close()


# ---- setting up, from the command line ----
def build_url(pasted, password):
    """Put the password into the connection string Supabase shows."""
    found = re.match(r"^\s*postgres(?:ql)?://([^:@/\s]+)(?::.*)?@([^@/:\s]+):(\d+)/([^?\s]+)", pasted)
    if not found:
        raise ValueError("That does not look like a connection string. It starts with postgresql://")
    user, host, port, name = found.groups()
    if port == "6543":
        raise ValueError("That is the Transaction pooler. Copy the Session pooler string (port 5432).")
    return f"postgresql://{quote(user, safe='.')}:{quote(password, safe='')}@{host}:{port}/{name}?sslmode=require"


def main(args):
    data_dir = os.environ.get("PORTAL_DATA") or os.path.join(HERE, "instance")
    env_file = os.path.join(data_dir, "db.env")
    if "--off" in args:
        if os.path.exists(env_file):
            os.remove(env_file)
        print("The portal will use the database file on this computer again.")
        if os.environ.get(SETTING):
            print(f"Also remove the {SETTING} environment variable.")
        return 0
    try:
        import psycopg  # noqa: F401
    except ImportError:
        print("The PostgreSQL driver is missing. Run:  python -m pip install -r requirements.txt")
        return 1
    if "--check" in args:
        url = saved_url(data_dir)
        if not url:
            print("No cloud database is set up. The portal uses the file on this computer.")
            return 0
    else:
        print("In the Supabase dashboard open your project, press Connect, and copy the\n"
              "SESSION POOLER connection string. Leave [YOUR-PASSWORD] in it as it is.\n")
        try:
            pasted = input("Connection string: ")
            password = getpass.getpass("Database password (stays hidden; right-click to paste): ")
            url = build_url(pasted, password)
        except ValueError as e:
            print(e)
            return 1
    try:
        database = Database(data_dir, url)
        database.create_cloud_tables()
        database.self_test()
    except Exception as e:
        print(f"Could not use the database: {type(e).__name__}: {e}")
        return 1
    if "--check" not in args:
        os.makedirs(data_dir, exist_ok=True)
        with open(os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(f"{SETTING}={url}\n")
    print("Connected. Tables are ready and a write/read test passed.")
    if "--check" not in args:
        print("The cloud database starts empty. Next:  flask --app app create-admin")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
