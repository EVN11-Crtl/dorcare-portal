"""In-app notifications and the "not opened yet" marks on submissions.

Each notification belongs to one recipient. read_at drives the number on the bell;
opened_at stays empty until that person opens the submission, which drives the numbered circles
in the navigation and lists, and the bold rows.
"""
from flask import abort, g, redirect, render_template, url_for

ENDPOINTS = {"prescription": "prescription", "lab": "lab", "certificate": "cert", "chat": "chat_view",
             "erx": "erx_view"}
NAMES = {"prescription": "Prescription Upload", "lab": "Laboratory Result", "certificate": "Medical Certificate"}
TABLES = {"prescription": "prescriptions", "lab": "labs", "certificate": "certs"}
STAFF = "SELECT id FROM users WHERE role IN ('admin','doctor','nurse') AND active=1"
COLUMNS = "INSERT INTO notifications(user_id,kind,rid,url,text,is_new,created,read_at,opened_at) VALUES"
ONE_ROW = "(?,?,?,?,?,?,?,?,?)"
INSERT = COLUMNS + ONE_ROW


def migrate(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='notifications'").fetchone():
        return
    conn.execute("""CREATE TABLE notifications(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 kind TEXT, rid INTEGER, url TEXT, text TEXT NOT NULL, is_new INTEGER DEFAULT 0, created TEXT,
 read_at TEXT, opened_at TEXT)""")
    conn.execute("CREATE INDEX notifications_for ON notifications(user_id, opened_at)")
    # upgrading: highlight work that is still waiting, without filling the bell with old items
    staff = [r[0] for r in conn.execute(STAFF)]
    for kind, table in TABLES.items():
        path = "certificates" if kind == "certificate" else table
        shared = " AND shared_at IS NOT NULL" if kind == "prescription" else ""
        waiting = conn.execute(f"SELECT id, created FROM {table} WHERE stage='pending'{shared}").fetchall()
        for rid, created in waiting:
            for uid in staff:
                conn.execute(INSERT, (uid, kind, rid, f"/{path}/{rid}",
                                      f"Waiting: {NAMES[kind]} #{rid}", 1, created, created, None))


def forget():
    """The counts kept for this page are out of date."""
    g.pop("marks", None)
    g.pop("unread", None)


def send(h, recipients, text, kind=None, rid=None, url=None, new=False):
    url = url or url_for(ENDPOINTS[kind], rid=rid)
    actor = g.user["id"] if g.get("user") else None
    forget()
    others = [uid for uid in recipients if uid != actor]  # nobody is told about their own action
    for at in range(0, len(others), 100):  # one save for the whole group, not one each
        group, stamp = others[at:at + 100], h.now()
        h.run(COLUMNS + ",".join([ONE_ROW] * len(group)),
              *[v for uid in group for v in (uid, kind, rid, url, text, int(new), stamp, None, None)])
    h.alert(others)  # email or text, for those who asked


def staff(h):
    return [r["id"] for r in h.q(STAFF)]


def admins(h):
    return [r["id"] for r in h.q("SELECT id FROM users WHERE role='admin' AND active=1")]


def submitted(h, kind, rid):
    send(h, staff(h), f"New {NAMES[kind]} #{rid} from {g.user['name']}", kind, rid, new=True)


def changed(h, kind, rid, patient_id, what, tell_patient=True):
    """what: the end of a sentence, e.g. 'completed'."""
    name = NAMES[kind]
    if tell_patient:
        send(h, [patient_id], f"Your {NAMES[kind]} #{rid} is {what}. Open it to see the details.", kind, rid)
    send(h, [u for u in staff(h) if u != patient_id],
         f"{name} #{rid} is now {what.removeprefix('marked ')} (by {g.user['name']})", kind, rid)


def opened(h, kind, rid):
    forget()
    h.run("UPDATE notifications SET opened_at=?, read_at=COALESCE(read_at,?) "
          "WHERE user_id=? AND kind=? AND rid=? AND opened_at IS NULL", h.now(), h.now(), g.user["id"], kind, rid)


def register(app, h):
    def unread():
        if "unread" not in g:  # the bell is drawn more than once on a page
            g.unread = h.one("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND read_at IS NULL",
                             g.user["id"])["n"]
        return g.unread

    def marks():
        """{(kind, id): number of updates} for submissions this person has not opened."""
        if not g.get("user"):
            return {}
        if "marks" in g:
            return g.marks
        rows = h.q("SELECT kind, rid, COUNT(*) n FROM notifications WHERE user_id=? AND opened_at IS NULL "
                   "AND kind IS NOT NULL GROUP BY kind, rid", g.user["id"])
        g.marks = {(r["kind"], r["rid"]): r["n"] for r in rows}
        return g.marks

    def waiting():
        """How many items of each kind this person has not opened."""
        count = dict.fromkeys(ENDPOINTS, 0)
        for kind, _ in marks():
            count[kind] = count.get(kind, 0) + 1
        return count

    @app.context_processor
    def inject():
        return {"marks": marks, "waiting_counts": waiting,
                "unread_count": lambda: unread() if g.get("user") else 0}

    @app.route("/notifications")
    @h.need()
    def notifications():
        return render_template("notifications.html", rows=h.q(
            "SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 100", g.user["id"]))

    @app.route("/notifications/count")
    @h.need()
    def notification_count():
        return {"unread": unread(), "waiting": waiting()}

    @app.post("/notifications/read")
    @h.need()
    def notifications_read():
        h.run("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", h.now(), g.user["id"])
        return redirect(url_for("notifications"))

    @app.route("/notifications/<int:nid>")
    @h.need()
    def notification_open(nid):
        row = h.one("SELECT * FROM notifications WHERE id=? AND user_id=?", nid, g.user["id"])
        if not row:
            abort(404)
        h.run("UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE id=?", h.now(), nid)
        return redirect(row["url"])
