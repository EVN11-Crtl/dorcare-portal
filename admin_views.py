"""Admin side: dashboard, submissions by category, activity log and user management."""
import csv
import io
import os
import time

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from werkzeug.security import generate_password_hash

import ai_check
import ai_reader
import clock
import notify
import security
from workflow import KINDS, NAMES, STAGES

PAGE = 25

ALL = """SELECT s.*, u.name, u.id_number, u.role, u.course FROM (
 SELECT 'prescription' kind, id, user_id, 'Prescription photo' title, status, stage, stage_note, edited_at,
  shared_at created, reviewed FROM prescriptions WHERE shared_at IS NOT NULL
 UNION ALL SELECT 'lab', id, user_id, test_type, status, stage, stage_note, NULL, created, reviewed FROM labs
 UNION ALL SELECT 'certificate', id, user_id, purpose, status, stage, stage_note, NULL, created, reviewed FROM certs
) s JOIN users u ON u.id=s.user_id"""


def csv_file(name, header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        cells = ["" if c is None else str(c) for c in row]
        # stop spreadsheet programs from running typed text as a formula
        writer.writerow(["'" + c if c and c[0] in "=+-@\t\r" else c for c in cells])
    return send_file(io.BytesIO(out.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name=name)


def where(filters):
    """filters: [(sql, value)] -> (clause, args), skipping empty values."""
    used = [(sql, value) for sql, value in filters if value]
    clause = " WHERE " + " AND ".join(sql for sql, _ in used) if used else ""
    return clause, [v for sql, value in used for v in [value] * sql.count("?")]


def like(text):
    return f"%{text.strip()}%" if text.strip() else ""


# staff history screens leave out entries about a prescription its owner has not shared (yet)
NOT_PRIVATE = ("NOT EXISTS(SELECT 1 FROM prescriptions p WHERE p.shared_at IS NULL AND p.user_id=l.user_id AND "
               "(l.action='Uploaded prescription photo #'||p.id OR l.action LIKE 'Prescription #'||p.id||' %'))")


def dashboard(h):
    today = clock.today().isoformat()
    counted = {kind: {s: 0 for s in STAGES} for kind in KINDS}
    for r in h.q(f"SELECT kind, stage, COUNT(*) n FROM ({ALL}) GROUP BY kind, stage"):
        counted[r["kind"]][r["stage"]] = r["n"]
    categories = [{"kind": kind, "stages": counted[kind],  # each category is listed on its own, never mixed
                   "queue": h.q(ALL + " WHERE s.kind=? AND s.stage='pending' ORDER BY s.created LIMIT 5", kind)}
                  for kind in KINDS]
    totals = h.one("SELECT (SELECT COUNT(*) FROM chats WHERE status='requested') AS requests, "
                   "(SELECT COUNT(*) FROM attendance WHERE substr(time_in,1,10)=?) AS today, "
                   "(SELECT COUNT(*) FROM attendance WHERE time_out IS NULL) AS inside, "
                   "(SELECT COUNT(*) FROM users WHERE role!='admin' AND active=1) AS people", today)
    return {
        "categories": categories,
        **{name: totals[name] for name in ("requests", "today", "inside", "people")},
        "alerts": h.alerts_for_dashboard(),
        "activity": h.q("SELECT l.*, a.name actor FROM logs l LEFT JOIN users a ON a.id=l.actor_id "
                        f"WHERE {NOT_PRIVATE} ORDER BY l.id DESC LIMIT 8"),
    }


def register(app, h):
    def page_number():
        return min(max(request.args.get("page", 1, type=int) or 1, 1), 1_000_000)

    @app.route("/admin/submissions")
    @h.need("admin", "doctor", "nurse")
    def submissions_home():
        return redirect(url_for("submissions", kind="prescription"))

    @app.route("/admin/submissions/<kind>")
    @h.need("admin", "doctor", "nurse")
    def submissions(kind):
        if kind not in KINDS:
            abort(404)
        a = request.args
        shared = [
            ("s.kind=?", kind),
            ("substr(s.created,1,10)>=?", a.get("start", "")),
            ("substr(s.created,1,10)<=?", a.get("end", "")),
            ("(u.name LIKE ? OR u.id_number LIKE ? OR u.course LIKE ? OR s.title LIKE ?)", like(a.get("q", "")))]
        base, base_args = where(shared)
        tabs = {s: 0 for s in STAGES}
        for r in h.q(f"SELECT stage, COUNT(*) n FROM ({ALL + base}) GROUP BY stage", *base_args):
            tabs[r["stage"]] = r["n"]
        unopened = ("EXISTS(SELECT 1 FROM notifications n WHERE n.kind=s.kind AND n.rid=s.id "
                    "AND n.opened_at IS NULL AND n.user_id=?)")
        unopened_total = h.one(f"SELECT COUNT(*) n FROM ({ALL}) s WHERE s.kind=? AND {unopened}",
                               kind, g.user["id"])["n"]
        clause, args = where(shared + [("s.stage=?", a.get("stage") if a.get("stage") in STAGES else ""),
                                       (unopened, g.user["id"] if a.get("unopened") else "")])
        sql = ALL + clause + " ORDER BY s.created DESC, s.id DESC"
        filters = {k: a[k] for k in ("q", "start", "end", "stage", "unopened") if k in a}
        if a.get("format") == "csv":
            h.log(g.user["id"], f"Exported the {NAMES[kind]} list")
            fields = ("id", "title", "name", "id_number", "role", "course", "stage", "stage_note", "created", "reviewed")
            return csv_file(NAMES[kind].lower().replace(" ", "-") + ".csv", fields,
                            [[r[f] for f in fields] for r in h.q(sql, *args)])
        total = h.one(f"SELECT COUNT(*) n FROM ({sql})", *args)["n"]
        page = page_number()
        return render_template("submissions.html", kind=kind,
                               rows=h.q(sql + f" LIMIT {PAGE} OFFSET ?", *args, (page - 1) * PAGE),
                               total=total, page=page, pages=max((total + PAGE - 1) // PAGE, 1),
                               tabs=tabs, unopened_total=unopened_total, filters=filters)

    @app.route("/admin/ai", methods=["GET", "POST"])
    @h.need("admin", "doctor", "nurse")
    def ai_test():
        outcome = None
        if request.method == "POST":
            path = ai_check.sample()  # made-up text, safe to send
            started = time.time()
            try:
                result = ai_reader.read_prescription(path)
                outcome = {"ok": True, "text": result["raw_text"], "items": result["items"]}
            except Exception as error:
                outcome = {"ok": False, "error": str(error)}
            finally:
                os.remove(path)
                os.rmdir(os.path.dirname(path))
            outcome["seconds"] = round(time.time() - started)
            h.log(g.user["id"], "Ran the AI reader test")
        return render_template("ai.html", state=ai_reader.status(fresh=True), outcome=outcome, why=ai_reader.fell_back["why"],
                               cfg=ai_reader.settings())

    @app.route("/admin/activity")
    @h.need("admin")
    def activity():
        a = request.args
        clause, args = where([
            ("(s.name LIKE ? OR s.id_number LIKE ? OR a.name LIKE ? OR l.action LIKE ?)", like(a.get("q", ""))),
            ("a.role=?", a.get("role", "")),
            ("substr(l.created,1,10)>=?", a.get("start", "")),
            ("substr(l.created,1,10)<=?", a.get("end", ""))])
        sql = ("SELECT l.*, a.name actor, a.role actor_role, s.name subject, s.id_number FROM logs l "
               "LEFT JOIN users a ON a.id=l.actor_id LEFT JOIN users s ON s.id=l.user_id" + clause +
               (" AND " if clause else " WHERE ") + NOT_PRIVATE +
               " ORDER BY l.id DESC")
        if a.get("format") == "csv":
            h.log(g.user["id"], "Exported the activity log")
            fields = ("created", "actor", "actor_role", "action", "subject", "id_number", "ip")
            return csv_file("activity.csv", fields, [[r[f] for f in fields] for r in h.q(sql, *args)])
        total = h.one(f"SELECT COUNT(*) n FROM ({sql})", *args)["n"]
        page = page_number()
        return render_template("activity.html", rows=h.q(sql + " LIMIT 50 OFFSET ?", *args, (page - 1) * 50),
                               total=total, page=page, pages=max((total + 49) // 50, 1),
                               filters={k: a[k] for k in ("q", "role", "start", "end") if k in a})

    @app.route("/admin", methods=["GET", "POST"])
    @h.need("admin")
    def admin():
        if request.method == "POST":
            role = request.form.get("role")
            try:
                if role not in h.clinic_roles + h.patient_roles:
                    raise ValueError("Choose a role.")
                uid = h.new_account(request.form, role)
                h.log(uid, f"Account created by administrator ({role})")
                flash("Account created.")
            except ValueError as e:
                flash(str(e))
            return redirect(url_for("admin"))
        a = request.args
        clause, args = where([
            ("(name LIKE ? OR id_number LIKE ? OR email LIKE ? OR course LIKE ?)", like(a.get("q", ""))),
            ("role=?", a.get("role", "")),
            ("(erased_at IS NULL OR erased_at='')", "x"),  # erased accounts keep no personal details to manage
            ("active=?", {"active": "1", "disabled": "0"}.get(a.get("state", ""), ""))])
        total = h.one("SELECT COUNT(*) n FROM users" + clause, *args)["n"]
        pages = max((total + 49) // 50, 1)
        page = min(page_number(), pages)
        users = h.q("SELECT id, name, id_number, role, course, email, active FROM users" + clause +
                    " ORDER BY role, name, id LIMIT 50 OFFSET ?", *args, (page - 1) * 50)
        return render_template("admin.html", users=users, roles=h.patient_roles + h.clinic_roles, filters=a,
                               paging={"total": total, "page": page, "pages": pages},
                               keep={k: a[k] for k in ("q", "role", "state") if k in a})

    @app.route("/admin/users/<int:uid>", methods=["GET", "POST"])
    @h.need("admin")
    def edit_user(uid):
        u = h.one("SELECT * FROM users WHERE id=?", uid)
        if not u or u["role"] == "admin" or u["erased_at"]:
            abort(404)
        if request.method == "POST":
            f, action = request.form, request.form.get("action")
            if action == "erase":
                if u["role"] not in h.patient_roles:
                    flash("Only patient accounts can be erased here.")
                elif f.get("phrase", "").strip().upper() != "ERASE" or not f.get("sure"):
                    flash("To erase it, type ERASE and tick the box.")
                else:
                    refused = h.confirm_password(f.get("password", ""))
                    if refused:
                        flash("Wrong password. Nothing was erased." if refused == "wrong" else refused)
                    else:
                        h.log(uid, "Account and personal data erased by administrator")
                        h.erase_account(uid)
                        flash("The account and personal data were erased.")
                        return redirect(url_for("admin"))
            elif action == "reset2fa":
                h.reset_second_step(uid)
                h.log(uid, "Two-factor sign-in reset by administrator")
                flash("Two-factor sign-in reset. They set up an authenticator at the next sign-in.")
            elif action == "confirmemail":
                h.mark_email_ok(uid)
                h.run("DELETE FROM email_tokens WHERE user_id=?", uid)
                h.log(uid, "Email marked as confirmed by administrator")
                flash("Email marked as confirmed. They can use the portal now.")
            elif action == "toggle":
                h.run("UPDATE users SET active=1-active WHERE id=?", uid)
                h.end_sessions(uid)  # a disabled account is signed out at once and stays out
                h.log(uid, "Account disabled by administrator" if u["active"] else "Account enabled by administrator")
                flash("Account updated.")
            elif action == "password":
                new = f.get("password", "")
                weak = security.password_problem(new, u["email"], u["name"], u["id_number"])
                if weak:
                    flash(weak)
                else:
                    h.run("UPDATE users SET password=? WHERE id=?", generate_password_hash(new), uid)
                    h.end_sessions(uid)
                    h.unlock(h.one("SELECT email FROM users WHERE id=?", uid)["email"])
                    h.log(uid, "Password reset by administrator")
                    notify.send(h, [uid], "The administrator reset your password.", url=url_for("account"))
                    flash("Password reset.")
            elif action == "save":
                name, email = f.get("name", "").strip()[:100], f.get("email", "").strip().lower()[:200]
                idno, role = f.get("id_number", "").strip()[:30], f.get("role")
                if not name or not idno or "@" not in email or role not in h.clinic_roles + h.patient_roles:
                    flash("Fill in name, ID number, email and role.")
                elif h.one("SELECT 1 FROM users WHERE id!=? AND (email=? OR (lower(id_number)=lower(?) AND role!='admin'))",
                           uid, email, idno):
                    flash("Another account already uses that email or ID number.")
                else:
                    course = f.get("course", "")
                    if role != "student":
                        course = ""
                    elif course not in h.courses:
                        course = u["course"]
                    h.run("UPDATE users SET name=?,email=?,id_number=?,role=?,license=?,course=? WHERE id=?",
                          name, email, idno, role, f.get("license", "").strip()[:40], course, uid)
                    h.log(uid, f"Account edited by administrator (role {u['role']} to {role})")
                    if email != u["email"]:
                        h.run("DELETE FROM reset_tokens WHERE user_id=?", uid)
                        h.run("DELETE FROM email_tokens WHERE user_id=?", uid)
                    if role in h.patient_roles:
                        h.mark_verified(uid)
                    else:
                        h.run("UPDATE users SET verified=0 WHERE id=?", uid)
                    notify.send(h, [uid], "The administrator updated your account details.", url=url_for("account"))
                    flash("Account saved.")
            return redirect(url_for("edit_user", uid=uid))
        return render_template("edit_user.html", u=u, roles=h.patient_roles + h.clinic_roles)
