"""Checking sign-ups against the university's own list of ID numbers.

There is no live link to a university system. The administrator imports a CSV file from the Registrar
(id_number, last_name, and optionally role and birthdate). While a list is loaded, people can only
register themselves with an ID number whose details match it.
"""
import csv
import io
import re
import unicodedata
from datetime import datetime

from flask import abort, flash, g, redirect, render_template, request, url_for

COLUMNS = ("id_number", "last_name", "role", "birthdate")
MOST = 100_000
NO_MATCH = ("We could not match these details with the university's records. "
            "Check your ID number and name, or ask the clinic.")


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS school_records(id_number TEXT PRIMARY KEY, last_name TEXT NOT NULL, "
                 "role TEXT DEFAULT '', birthdate TEXT DEFAULT '')")


def words(text):
    """'Dela Peña-Cruz' -> ['dela', 'pena', 'cruz'], so accents and punctuation do not matter."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", plain.casefold())


def fits(record, name, role, birthdate=None):
    """Is this person the one in the record? birthdate=None means it is not being asked for."""
    full, last = words(name), words(record["last_name"])
    if not last or len(full) <= len(last):  # a first name is needed as well
        return False
    # the surname ends the name, possibly before Jr. or III; or comes first as in "Cruz, Ana"
    while len(full) > len(last) and full[-1] in ("jr", "sr", "ii", "iii", "iv", "v"):
        full = full[:-1]
    if full[-len(last):] != last and not (name.strip().find(",") > 0 and full[:len(last)] == last):
        return False
    if record["role"] and record["role"] != role:
        return False
    return birthdate is None or not record["birthdate"] or record["birthdate"] == birthdate


def parse(data):
    """The rows of an uploaded list. Raises ValueError saying which line is wrong."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")  # Excel on Windows
    reader = csv.DictReader(io.StringIO(text, newline=""))
    try:
        heads = {(h or "").strip().lower(): h for h in reader.fieldnames or []}
        if "id_number" not in heads or "last_name" not in heads:
            raise ValueError("The first line must name the columns, including id_number and last_name.")
        rows, seen = [], set()
        for n, line in enumerate(reader, 2):
            row = {c: (line.get(heads.get(c, "")) or "").strip() for c in COLUMNS}
            if not any(row.values()):
                continue
            row["id_number"] = row["id_number"].lower()[:30]
            row["last_name"] = row["last_name"][:100]
            row["role"] = row["role"].lower()
            if not row["id_number"] or not words(row["last_name"]):
                raise ValueError(f"Line {n}: id_number and last_name are both needed.")
            if row["role"] not in ("", "student", "instructor", "staff"):
                raise ValueError(f"Line {n}: role must be student, instructor, staff or blank.")
            if row["birthdate"]:
                try:
                    row["birthdate"] = datetime.strptime(row["birthdate"], "%Y-%m-%d").strftime("%Y-%m-%d")
                except ValueError:
                    raise ValueError(f"Line {n}: write birthdate as YYYY-MM-DD, for example 2005-03-31.")
            if row["id_number"] in seen:
                raise ValueError(f"Line {n}: ID number {row['id_number']} appears twice.")
            seen.add(row["id_number"])
            rows.append(row)
            if len(rows) > MOST:
                raise ValueError(f"The list has more than {MOST:,} rows.")
    except csv.Error:
        raise ValueError("That is not a readable CSV file.")
    if not rows:
        raise ValueError("The file has no rows.")
    return rows


def register(app, h):
    def loaded():
        return bool(h.one("SELECT 1 FROM school_records LIMIT 1"))

    def asks_birthdate():
        return bool(h.one("SELECT 1 FROM school_records WHERE birthdate!='' LIMIT 1"))

    def matches(idno, name, role, birthdate=None):
        record = h.one("SELECT * FROM school_records WHERE id_number=?", (idno or "").strip().lower())
        return bool(record) and fits(record, name, role, birthdate)

    def mark(uid):
        """Note on the account whether it agrees with the list."""
        u = h.one("SELECT id_number, name, role FROM users WHERE id=?", uid)
        h.run("UPDATE users SET verified=? WHERE id=?", int(matches(u["id_number"], u["name"], u["role"])), uid)

    def mark_everyone():
        marks = ",".join("?" * len(h.patient_roles))
        rows = h.q("SELECT u.id, u.name, u.role AS user_role, u.verified, r.last_name, r.role, r.birthdate "
                   "FROM users u LEFT JOIN school_records r ON r.id_number=lower(u.id_number) "
                   f"WHERE u.role IN ({marks})", *h.patient_roles)
        for r in rows:
            now = int(r["last_name"] is not None and fits(r, r["name"], r["user_role"]))
            if now != (r["verified"] or 0):
                h.run("UPDATE users SET verified=? WHERE id=?", now, r["id"])

    def replace(rows):
        conn = h.db()
        with conn:  # all of the new list, or keep the old one
            conn.execute("DELETE FROM school_records")
            for at in range(0, len(rows), 500):  # several rows at a time: a far-away database is slow
                part = rows[at:at + 500]
                conn.execute("INSERT INTO school_records(id_number,last_name,role,birthdate) VALUES "
                             + ",".join(["(?,?,?,?)"] * len(part)), [row[c] for row in part for c in COLUMNS])

    @app.route("/admin/records", methods=["GET", "POST"])
    @h.need("admin")
    def school_records():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "import":
                f = request.files.get("file")
                try:
                    if not f or not f.filename:
                        raise ValueError("Choose the CSV file.")
                    rows = parse(f.read())
                    replace(rows)
                    mark_everyone()
                    h.log(g.user["id"], f"Imported {len(rows)} university records")
                    flash(f"Imported {len(rows)} record{'' if len(rows) == 1 else 's'}. "
                          "New sign-ups must now match the list.")
                except ValueError as e:
                    flash(str(e))
            elif action == "clear":
                if request.form.get("sure"):
                    h.run("DELETE FROM school_records")
                    h.run("UPDATE users SET verified=0")
                    h.log(g.user["id"], "Removed the university records")
                    flash("Records removed. Sign-ups are no longer checked.")
                else:
                    flash("Tick the box to confirm.")
            else:
                abort(400)
            return redirect(url_for("school_records"))
        marks = ",".join("?" * len(h.patient_roles))
        count = h.one("SELECT COUNT(*) n FROM school_records")["n"]
        people = h.q(f"SELECT id, name, id_number, role, verified FROM users WHERE role IN ({marks}) "
                     "AND COALESCE(verified,0)=0 ORDER BY name LIMIT 200", *h.patient_roles) if count else []
        verified = h.one("SELECT COUNT(*) n FROM users WHERE verified=1")["n"]
        return render_template("records.html", count=count, people=people, verified=verified)

    @app.context_processor
    def inject():
        return {"records_loaded": loaded, "records_ask_birthdate": asks_birthdate}

    h.records_loaded, h.records_ask_birthdate = loaded, asks_birthdate
    h.record_matches, h.mark_verified = matches, mark
