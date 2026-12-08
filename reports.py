""""Report a problem": any signed-in person can send the administrators a short note about something that
does not work or is confusing. The note records which page they were on. Administrators are told on the bell,
read the notes on one page and mark each one as handled."""
from flask import abort, flash, g, redirect, render_template, request, url_for

import notify

LONGEST = 1000
SHOWN = 200


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS problem_reports(id INTEGER PRIMARY KEY, "
                 "user_id INTEGER NOT NULL REFERENCES users(id), page TEXT DEFAULT '', note TEXT NOT NULL, "
                 "created TEXT, handled_at TEXT, handled_by INTEGER REFERENCES users(id))")


def local_path(value):
    """The page the person came from, kept only if it is a path on this portal."""
    value = (value or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value or len(value) > 200:
        return ""
    return value.split("?", 1)[0]


def register(app, h):
    @app.route("/report-problem", methods=["GET", "POST"])
    @h.need()
    def report_problem():
        page = local_path(request.values.get("from"))
        if request.method == "POST":
            note = request.form.get("note", "").strip().replace("\r\n", "\n")
            if not note:
                flash("Tell us what went wrong.")
            elif len(note) > LONGEST:
                flash(f"Please keep it under {LONGEST} letters.")
            elif not h.limits.allow(("problem", g.user["id"]), 5, 3600):
                flash("You sent several notes already. Please try again in an hour.")
                return render_template("report_problem.html", page=page, note=note), 429
            else:
                rid = h.run("INSERT INTO problem_reports(user_id,page,note,created) VALUES(?,?,?,?)",
                            g.user["id"], page, note, h.now()).lastrowid
                h.log(g.user["id"], f"Reported a problem (#{rid})")
                notify.send(h, notify.admins(h), f"Problem reported by {g.user['name']}", url=url_for("problem_reports"))
                flash("Thank you. The administrator has your note.")
                return redirect(page or url_for("home"))
            return render_template("report_problem.html", page=page, note=note)
        return render_template("report_problem.html", page=page, note="")

    @app.route("/admin/problems")
    @h.need("admin")
    def problem_reports():
        rows = h.q("SELECT p.*, u.name, u.role FROM problem_reports p JOIN users u ON u.id=p.user_id "
                   f"ORDER BY (p.handled_at IS NOT NULL), p.id DESC LIMIT {SHOWN}")
        return render_template("problem_reports.html", rows=rows)

    @app.post("/admin/problems/<int:pid>")
    @h.need("admin")
    def problem_report_update(pid):
        row = h.one("SELECT id, handled_at FROM problem_reports WHERE id=?", pid)
        if not row:
            abort(404)
        if row["handled_at"]:
            h.run("UPDATE problem_reports SET handled_at=NULL, handled_by=NULL WHERE id=?", pid)
        else:
            h.run("UPDATE problem_reports SET handled_at=?, handled_by=? WHERE id=?", h.now(), g.user["id"], pid)
            h.log(g.user["id"], f"Marked problem report #{pid} as handled")
        return redirect(url_for("problem_reports"))

    h.open_problem_count = lambda: h.one("SELECT COUNT(*) n FROM problem_reports WHERE handled_at IS NULL")["n"]
