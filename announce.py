"""Announcements from the clinic: opening hours, a vaccination day, a health warning.

The administrator, doctors and nurses write them. Each one is for everyone, only for patients (students and
university staff) or only for the clinic team, may be pinned to the top, and may end on a date. Everyone it is
for sees it on their home page, and can be told once on the bell when it is posted.
"""
from datetime import timedelta

from flask import abort, flash, g, redirect, render_template, request, url_for

import clock
import notify

AUDIENCES = {"all": "Everyone", "patients": "Patients only (students, instructors, university staff)",
             "staff": "The clinic team only (doctors, nurses, administrators)"}
SHOWN_ON_HOME = 3


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS announcements(id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
                 "body TEXT NOT NULL, audience TEXT DEFAULT 'all', pinned INTEGER DEFAULT 0, "
                 "author_id INTEGER REFERENCES users(id), created TEXT, expires TEXT DEFAULT '')")


def audiences_for(role, desk):
    """Which announcements this person is meant to read."""
    return ("all", "staff") if role in desk else ("all", "patients")


def register(app, h):
    def stamp():
        return clock.now().strftime("%Y-%m-%d %H:%M:%S")

    def current(limit=None):
        """Announcements for the signed-in person that have not ended."""
        kinds = audiences_for(g.user["role"], h.desk_roles)
        rows = h.q("SELECT a.*, u.name author FROM announcements a LEFT JOIN users u ON u.id=a.author_id "
                   "WHERE a.audience IN (?,?) AND (a.expires='' OR a.expires IS NULL OR a.expires>=?) "
                   "ORDER BY a.pinned DESC, a.id DESC" + (f" LIMIT {int(limit)}" if limit else ""),
                   *kinds, clock.today().isoformat())
        return rows

    def can_manage():
        return g.get("user") and g.user["role"] in h.desk_roles

    def parse(form):
        title = " ".join(form.get("title", "").split())
        body = form.get("body", "").strip().replace("\r\n", "\n")
        audience = form.get("audience", "all")
        expires = form.get("expires", "").strip()
        if not title or not body:
            raise ValueError("Write a title and the message.")
        if len(title) > 120 or len(body) > 2000:
            raise ValueError("The title can have 120 letters and the message 2,000.")
        if audience not in AUDIENCES:
            raise ValueError("Choose who it is for.")
        if expires:
            try:
                ends = clock.today().fromisoformat(expires)
            except ValueError:
                raise ValueError("Choose a valid end date, or leave it empty.")
            if ends < clock.today():
                raise ValueError("The end date cannot be in the past.")
            expires = ends.isoformat()
        return title, body, audience, expires, 1 if form.get("pinned") else 0

    def recipients(audience):
        if audience == "patients":
            marks = ",".join("?" * len(h.patient_roles))
            rows = h.q(f"SELECT id FROM users WHERE active=1 AND role IN ({marks})", *h.patient_roles)
        elif audience == "staff":
            marks = ",".join("?" * len(h.desk_roles))
            rows = h.q(f"SELECT id FROM users WHERE active=1 AND role IN ({marks})", *h.desk_roles)
        else:
            rows = h.q("SELECT id FROM users WHERE active=1")
        return [r["id"] for r in rows]

    @app.route("/announcements")
    @h.need()
    def announcements():
        manage = can_manage()
        past = []
        if manage:  # the team also sees what has ended, and who it was for
            past = h.q("SELECT a.*, u.name author FROM announcements a LEFT JOIN users u ON u.id=a.author_id "
                       "WHERE a.expires!='' AND a.expires<? ORDER BY a.id DESC LIMIT 50", clock.today().isoformat())
            rows = h.q("SELECT a.*, u.name author FROM announcements a LEFT JOIN users u ON u.id=a.author_id "
                       "WHERE a.expires='' OR a.expires IS NULL OR a.expires>=? ORDER BY a.pinned DESC, a.id DESC LIMIT 100",
                       clock.today().isoformat())
        else:
            rows = current()
        return render_template("announcements.html", rows=rows, past=past, manage=manage, audiences=AUDIENCES)

    @app.route("/announcements/new", methods=["GET", "POST"])
    @h.need(*h.desk_roles)
    def announcement_new():
        if request.method == "POST":
            if not h.limits.allow(("announce", g.user["id"]), 10, 3600):
                flash("Too many announcements in one hour. Please try again later.")
                return render_template("announcement_form.html", a=None, form=request.form, audiences=AUDIENCES), 429
            try:
                title, body, audience, expires, pinned = parse(request.form)
            except ValueError as e:
                flash(str(e))
                return render_template("announcement_form.html", a=None, form=request.form, audiences=AUDIENCES)
            recent = h.one("SELECT id FROM announcements WHERE author_id=? AND title=? AND created>=?",
                           g.user["id"], title, (clock.now() - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S"))
            if recent:  # the button was pressed twice
                return redirect(url_for("announcements"))
            aid = h.run("INSERT INTO announcements(title,body,audience,pinned,author_id,created,expires) "
                        "VALUES(?,?,?,?,?,?,?)", title, body, audience, pinned, g.user["id"], stamp(), expires).lastrowid
            h.log(g.user["id"], f"Announcement #{aid} posted")
            told = 0
            if request.form.get("tell"):
                ids = recipients(audience)
                notify.send(h, ids, "New announcement: " + title[:100], url=url_for("announcements"))
                told = len([i for i in ids if i != g.user["id"]])
            flash("Posted." + (f" {told} people were told on the bell." if told else ""))
            return redirect(url_for("announcements"))
        return render_template("announcement_form.html", a=None, form={"tell": "1", "audience": "all"},
                               audiences=AUDIENCES)

    def mine_or_admin(aid):
        a = h.one("SELECT * FROM announcements WHERE id=?", aid)
        if not a:
            abort(404)
        if g.user["role"] != "admin" and a["author_id"] != g.user["id"]:
            abort(403)
        return a

    @app.route("/announcements/<int:aid>/edit", methods=["GET", "POST"])
    @h.need(*h.desk_roles)
    def announcement_edit(aid):
        a = mine_or_admin(aid)
        if request.method == "POST":
            try:
                title, body, audience, expires, pinned = parse(request.form)
            except ValueError as e:
                flash(str(e))
                return render_template("announcement_form.html", a=a, form=request.form, audiences=AUDIENCES)
            h.run("UPDATE announcements SET title=?,body=?,audience=?,pinned=?,expires=? WHERE id=?",
                  title, body, audience, pinned, expires, aid)
            h.log(g.user["id"], f"Announcement #{aid} changed")
            flash("Saved.")
            return redirect(url_for("announcements"))
        shown = {k: ("" if a[k] is None else a[k]) for k in a.keys()}
        return render_template("announcement_form.html", a=a, form=shown, audiences=AUDIENCES)

    @app.post("/announcements/<int:aid>/delete")
    @h.need(*h.desk_roles)
    def announcement_delete(aid):
        a = mine_or_admin(aid)
        h.run("DELETE FROM announcements WHERE id=?", aid)
        h.log(g.user["id"], f"Announcement #{aid} removed")
        flash(f"“{a['title']}” was removed.")
        return redirect(url_for("announcements"))

    h.announcements_for_home = lambda: current(SHOWN_ON_HOME) if g.get("user") else []

    @app.context_processor
    def inject():
        return {"home_announcements": h.announcements_for_home,
                "today_date": lambda: clock.today().isoformat()}
