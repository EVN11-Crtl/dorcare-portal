"""Consultation records and the clinic's medicine stock.

A consultation is what the doctor or nurse writes down during a visit: the complaint, the vital signs, the
diagnosis, the treatment and the medicines handed out. Handing out a medicine takes it from the stock in the
same step, all or nothing, so the stock can never go below zero and never disagrees with the records.

Patients see their own consultations (read only). The administrator can read every consultation but only a
doctor or nurse writes one. A consultation may be corrected by the person who wrote it or by any doctor.
"""
import math
from datetime import date, timedelta

from flask import abort, flash, g, redirect, render_template, request, url_for

import admin_views
import clock
import notify

PAGE = 25
MOST_STOCK = 1_000_000
ROWS = 3  # medicines that can be handed out on the form that saves the consultation
# name: (label, lowest, highest, whole number)
VITALS = {"bp_sys": ("Blood pressure (top number)", 50, 300, True),
          "bp_dia": ("Blood pressure (bottom number)", 30, 200, True),
          "temp": ("Temperature (°C)", 30, 45, False), "pulse": ("Pulse (beats a minute)", 20, 300, True),
          "resp": ("Breathing (breaths a minute)", 4, 80, True), "spo2": ("Oxygen level (%)", 50, 100, True),
          "weight": ("Weight (kg)", 1, 500, False), "height": ("Height (cm)", 30, 260, False)}
TEXTS = {"complaint": ("What the patient came for", 500), "diagnosis": ("Diagnosis", 500),
         "treatment": ("Treatment given", 1000), "advice": ("Advice to the patient", 1000)}
STAMP = "%Y-%m-%d %H:%M:%S"


class OutOfStock(Exception):
    def __init__(self, medicine_id):
        super().__init__(medicine_id)
        self.medicine_id = medicine_id


def number(text, low, high, whole):
    """A typed measurement, or None when left empty. Raises ValueError when it cannot be right."""
    text = (text or "").strip().replace(",", ".")
    if not text:
        return None
    value = float(text)  # ValueError for words
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(text)
    if whole:
        if value != int(value):
            raise ValueError(text)
        return int(value)
    return round(value, 1)


def parse_visit(form, today):
    """The fields of one consultation. Returns (values, error); error is a sentence or ''."""
    values = {}
    for name, (label, longest) in TEXTS.items():
        values[name] = " ".join((form.get(name) or "").split()) if name == "complaint" else (form.get(name) or "").strip()
        if len(values[name]) > longest:
            return values, f"{label} is too long (the most is {longest} letters)."
    if not values["complaint"]:
        return values, "Write what the patient came for."
    for name, (label, low, high, whole) in VITALS.items():
        try:
            values[name] = number(form.get(name), low, high, whole)
        except ValueError:
            return values, f"{label} must be a {'whole ' if whole else ''}number from {low} to {high}."
    if (values["bp_sys"] is None) != (values["bp_dia"] is None):
        return values, "Give both blood pressure numbers, or leave both empty."
    if values["bp_sys"] is not None and values["bp_sys"] <= values["bp_dia"]:
        return values, "The top blood pressure number must be higher than the bottom one."
    values["followup"] = (form.get("followup") or "").strip()
    if values["followup"]:
        try:
            when = date.fromisoformat(values["followup"])
        except ValueError:
            return values, "Choose a valid follow-up date."
        if not today <= when <= today + timedelta(days=1095):
            return values, "The follow-up date must be from today up to three years ahead."
        values["followup"] = when.isoformat()
    return values, ""


def parse_picks(form, rows=ROWS):
    """Medicines typed on the form: [(medicine id, quantity)], the same medicine added together."""
    given = {}
    for n in range(1, rows + 1):
        medicine, qty = (form.get(f"med_{n}") or "").strip(), (form.get(f"qty_{n}") or "").strip()
        if not medicine and not qty:
            continue
        try:
            mid, amount = int(medicine), int(qty)
        except ValueError:
            raise ValueError(f"Medicine {n}: choose the medicine and a quantity of 1 or more.")
        if mid < 1 or mid > 2**31 - 1 or not 1 <= amount <= 10_000:
            raise ValueError(f"Medicine {n}: choose the medicine and a quantity from 1 to 10,000.")
        given[mid] = given.get(mid, 0) + amount
    return list(given.items())


def give(conn, visit_id, picks, by, stamp):
    """Take each medicine from the stock and write it down. Raises OutOfStock, and the caller rolls back."""
    for mid, qty in picks:
        done = conn.execute("UPDATE medicines SET stock=stock-? WHERE id=? AND active=1 AND stock>=?",
                            (qty, mid, qty))
        if done.rowcount != 1:
            raise OutOfStock(mid)
        conn.execute("INSERT INTO dispenses(visit_id,medicine_id,qty,by_id,created) VALUES(?,?,?,?,?)",
                     (visit_id, mid, qty, by, stamp))


def level(stock, low_at):
    """'out', 'low' or ''."""
    return "out" if stock <= 0 else "low" if stock <= (low_at or 0) else ""


def migrate(conn):
    conn.executescript("""
CREATE TABLE IF NOT EXISTS visits(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 staff_id INTEGER REFERENCES users(id), visited TEXT, complaint TEXT NOT NULL, bp_sys INTEGER, bp_dia INTEGER,
 temp REAL, pulse INTEGER, resp INTEGER, spo2 INTEGER, weight REAL, height REAL, diagnosis TEXT DEFAULT '',
 treatment TEXT DEFAULT '', advice TEXT DEFAULT '', followup TEXT DEFAULT '', updated TEXT,
 updated_by INTEGER REFERENCES users(id));
CREATE TABLE IF NOT EXISTS medicines(id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT DEFAULT 'tablet',
 stock INTEGER NOT NULL DEFAULT 0, low_at INTEGER DEFAULT 10, active INTEGER DEFAULT 1, created TEXT);
CREATE TABLE IF NOT EXISTS dispenses(id INTEGER PRIMARY KEY, visit_id INTEGER NOT NULL REFERENCES visits(id),
 medicine_id INTEGER NOT NULL REFERENCES medicines(id), qty INTEGER NOT NULL, by_id INTEGER REFERENCES users(id),
 created TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS medicines_name ON medicines(lower(name));
CREATE TABLE IF NOT EXISTS stock_log(id INTEGER PRIMARY KEY, medicine_id INTEGER NOT NULL REFERENCES medicines(id),
 delta INTEGER NOT NULL, reason TEXT DEFAULT '', by_id INTEGER REFERENCES users(id), created TEXT);
""")


def register(app, h):
    patient_marks = ",".join("?" * len(h.patient_roles))

    def stamp():
        return clock.now().strftime(STAMP)

    def page_number():
        return min(max(request.args.get("page", 1, type=int) or 1, 1), 1_000_000)

    def stocked():
        """Medicines that can be handed out now."""
        return h.q("SELECT id, name, unit, stock FROM medicines WHERE active=1 AND stock>0 ORDER BY lower(name)")

    def sentence_for_stock(mid):
        m = h.one("SELECT name, unit, stock FROM medicines WHERE id=?", mid)
        if not m:
            return "That medicine is no longer in the list."
        return f"Not enough {m['name']} in stock ({m['stock']} {m['unit']} left)."

    def may_edit(visit):
        return g.user["role"] == "doctor" or (g.user["role"] == "nurse" and visit["staff_id"] == g.user["id"])

    def one_visit(vid):
        v = h.one("SELECT v.*, p.name patient, p.id_number, p.course, p.role patient_role, p.allergies, "
                  "p.birthdate, p.sex, s.name staff, s.role staff_role, u.name changed_by FROM visits v "
                  "JOIN users p ON p.id=v.user_id LEFT JOIN users s ON s.id=v.staff_id "
                  "LEFT JOIN users u ON u.id=v.updated_by WHERE v.id=?", vid)
        if not v or (v["user_id"] != g.user["id"] and g.user["role"] not in h.desk_roles):
            abort(404)
        return v

    # ---------------------------------------------------------------- consultations
    @app.route("/consultations")
    @h.need()
    def consultations():
        a = request.args
        mine = g.user["role"] in h.patient_roles
        like = f"%{a.get('q', '').strip()[:100]}%" if a.get("q", "").strip() and not mine else ""
        start = a.get("start", "")[:10] if not mine else ""
        end = a.get("end", "")[:10] if not mine else ""
        parts, args = [], []
        if mine:
            parts.append("v.user_id=?")
            args.append(g.user["id"])
        if like:
            parts.append("(p.name LIKE ? OR p.id_number LIKE ? OR v.diagnosis LIKE ? OR v.complaint LIKE ?)")
            args += [like] * 4
        if start:
            parts.append("substr(v.visited,1,10)>=?")
            args.append(start)
        if end:
            parts.append("substr(v.visited,1,10)<=?")
            args.append(end)
        clause = (" WHERE " + " AND ".join(parts)) if parts else ""
        base = ("FROM visits v JOIN users p ON p.id=v.user_id LEFT JOIN users s ON s.id=v.staff_id" + clause)
        if a.get("format") == "csv" and g.user["role"] in ("admin", "doctor"):
            h.log(g.user["id"], "Exported the consultation list")
            fields = ("visited", "patient", "id_number", "course", "complaint", "bp_sys", "bp_dia", "temp", "pulse",
                      "resp", "spo2", "weight", "height", "diagnosis", "treatment", "advice", "followup", "staff")
            rows = h.q("SELECT v.*, p.name patient, p.id_number, p.course, s.name staff " + base + " ORDER BY v.id DESC", *args)
            return admin_views.csv_file("consultations.csv", fields, [[r[f] for f in fields] for r in rows])
        total = h.one("SELECT COUNT(*) n " + base, *args)["n"]
        pages = max((total + PAGE - 1) // PAGE, 1)
        page = min(page_number(), pages)
        rows = h.q("SELECT v.id, v.visited, v.complaint, v.diagnosis, v.followup, p.name patient, p.id_number, "
                   "s.name staff, (SELECT COUNT(*) FROM dispenses d WHERE d.visit_id=v.id) given " + base +
                   f" ORDER BY v.id DESC LIMIT {PAGE} OFFSET ?", *args, (page - 1) * PAGE)
        keep = {k: a[k] for k in ("q", "start", "end") if a.get(k) and not mine}
        return render_template("consultations.html", rows=rows, mine=mine, filters=a, keep=keep,
                               paging={"total": total, "page": page, "pages": pages})

    @app.route("/consultations/new")
    @h.need(*h.clinic_roles)
    def consultation_pick():
        search = request.args.get("q", "").strip()[:100]
        found = None
        if search:
            like = f"%{search}%"
            found = h.q("SELECT id, name, id_number, role, course FROM users WHERE active=1 AND role IN "
                        f"({patient_marks}) AND (name LIKE ? OR id_number LIKE ?) ORDER BY name LIMIT 20",
                        *h.patient_roles, like, like)
        return render_template("consultation_pick.html", search=search, found=found)

    def form_page(p, visit=None, error="", status=200):
        if error:
            flash(error)
        if request.method == "POST":
            shown = request.form  # what was typed comes back, so nothing has to be typed again
        else:
            shown = {k: "" if visit[k] is None else visit[k] for k in visit.keys()} if visit else {}
        return render_template("consultation_form.html", p=p, visit=visit, meds=stocked() if visit is None else [],
                               form=shown, rows=range(1, ROWS + 1), today=clock.today().isoformat(),
                               VITALS=VITALS), status

    @app.route("/consultations/new/<int:uid>", methods=["GET", "POST"])
    @h.need(*h.clinic_roles)
    def consultation_new(uid):
        p = h.one(f"SELECT * FROM users WHERE id=? AND active=1 AND role IN ({patient_marks})", uid, *h.patient_roles)
        if not p:
            abort(404)
        if request.method == "GET":
            return form_page(p)
        values, error = parse_visit(request.form, clock.today())
        try:
            picks = parse_picks(request.form)
        except ValueError as e:
            picks, error = [], error or str(e)
        if error:
            return form_page(p, error=error)
        when = stamp()
        recent = h.one("SELECT id FROM visits WHERE user_id=? AND staff_id=? AND complaint=? AND visited>=?",
                       uid, g.user["id"], values["complaint"],
                       (clock.now() - timedelta(minutes=2)).strftime(STAMP))
        if recent:  # the button was pressed twice
            return redirect(url_for("consultation", vid=recent["id"]))
        conn = h.db()
        try:
            with conn:
                vid = conn.execute(
                    "INSERT INTO visits(user_id,staff_id,visited,complaint,bp_sys,bp_dia,temp,pulse,resp,spo2,weight,"
                    "height,diagnosis,treatment,advice,followup) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (uid, g.user["id"], when, values["complaint"], values["bp_sys"], values["bp_dia"], values["temp"],
                     values["pulse"], values["resp"], values["spo2"], values["weight"], values["height"],
                     values["diagnosis"], values["treatment"], values["advice"], values["followup"])).lastrowid
                give(conn, vid, picks, g.user["id"], when)
        except OutOfStock as e:
            return form_page(p, error=sentence_for_stock(e.medicine_id))
        h.log(uid, f"Consultation #{vid} recorded" + (f", {len(picks)} medicine(s) given" if picks else ""))
        notify.send(h, [uid], "A consultation was added to your record.", url=url_for("consultation", vid=vid))
        flash("Consultation saved." + (" The medicines were taken from the stock." if picks else ""))
        return redirect(url_for("consultation", vid=vid))

    @app.route("/consultations/<int:vid>", methods=["GET", "POST"])
    @h.need()
    def consultation(vid):
        v = one_visit(vid)
        staff = g.user["role"] in h.clinic_roles
        if request.method == "POST":
            if not staff:
                abort(403)
            action = request.form.get("action")
            if action == "dispense":
                try:
                    picks = parse_picks(request.form, 1)
                    if not picks:
                        raise ValueError("Choose a medicine and a quantity.")
                    conn = h.db()
                    with conn:
                        give(conn, vid, picks, g.user["id"], stamp())
                    h.log(v["user_id"], f"Consultation #{vid}: medicine given")
                    flash("Medicine given. It was taken from the stock.")
                except ValueError as e:
                    flash(str(e))
                except OutOfStock as e:
                    flash(sentence_for_stock(e.medicine_id))
            elif action == "undo":
                did = request.form.get("dispense", type=int)
                d = h.one("SELECT * FROM dispenses WHERE id=? AND visit_id=?", did, vid)
                if not d:
                    flash("That entry is already gone.")
                else:
                    conn = h.db()
                    with conn:
                        if conn.execute("DELETE FROM dispenses WHERE id=?", (did,)).rowcount == 1:  # once only
                            conn.execute("UPDATE medicines SET stock=stock+? WHERE id=?", (d["qty"], d["medicine_id"]))
                            conn.execute("INSERT INTO stock_log(medicine_id,delta,reason,by_id,created) VALUES(?,?,?,?,?)",
                                         (d["medicine_id"], d["qty"], f"Taken back from consultation #{vid}",
                                          g.user["id"], stamp()))
                    h.log(v["user_id"], f"Consultation #{vid}: a medicine entry was undone")
                    flash("Entry removed and the medicine put back in the stock.")
            else:
                abort(400)
            return redirect(url_for("consultation", vid=vid))
        if v["user_id"] != g.user["id"]:
            h.log(v["user_id"], f"Consultation #{vid} viewed")
        bmi = round(v["weight"] / ((v["height"] / 100) ** 2), 1) if v["weight"] and v["height"] else None
        given = h.q("SELECT d.id, d.qty, d.created, m.name, m.unit, u.name by_name FROM dispenses d "
                    "JOIN medicines m ON m.id=d.medicine_id LEFT JOIN users u ON u.id=d.by_id "
                    "WHERE d.visit_id=? ORDER BY d.id", vid)
        return render_template("consultation.html", v=v, bmi=bmi, given=given, staff=staff, can_edit=staff and may_edit(v),
                               meds=stocked() if staff else [], VITALS=VITALS)

    @app.route("/consultations/<int:vid>/edit", methods=["GET", "POST"])
    @h.need(*h.clinic_roles)
    def consultation_edit(vid):
        v = one_visit(vid)
        if not may_edit(v):
            abort(403)
        p = h.one("SELECT * FROM users WHERE id=?", v["user_id"])
        if request.method == "GET":
            return form_page(p, visit=v)
        values, error = parse_visit(request.form, clock.today())
        if error:
            return form_page(p, visit=v, error=error)
        h.run("UPDATE visits SET complaint=?,bp_sys=?,bp_dia=?,temp=?,pulse=?,resp=?,spo2=?,weight=?,height=?,"
              "diagnosis=?,treatment=?,advice=?,followup=?,updated=?,updated_by=? WHERE id=?",
              values["complaint"], values["bp_sys"], values["bp_dia"], values["temp"], values["pulse"], values["resp"],
              values["spo2"], values["weight"], values["height"], values["diagnosis"], values["treatment"],
              values["advice"], values["followup"], stamp(), g.user["id"], vid)
        h.log(v["user_id"], f"Consultation #{vid} corrected")
        flash("Consultation corrected.")
        return redirect(url_for("consultation", vid=vid))

    # ---------------------------------------------------------------- medicine stock
    def whole(text, low, high, what):
        try:
            value = int(str(text).strip())
        except ValueError:
            raise ValueError(f"{what} must be a whole number.")
        if not low <= value <= high:
            raise ValueError(f"{what} must be from {low} to {high:,}.")
        return value

    def note_move(conn, mid, delta, reason):
        conn.execute("INSERT INTO stock_log(medicine_id,delta,reason,by_id,created) VALUES(?,?,?,?,?)",
                     (mid, delta, reason[:200], g.user["id"], stamp()))

    @app.route("/medicines", methods=["GET", "POST"])
    @h.need(*h.desk_roles)
    def medicines():
        if request.method == "POST":
            f, action = request.form, request.form.get("action")
            try:
                if action == "add":
                    name = " ".join(f.get("name", "").split())[:80]
                    unit = " ".join(f.get("unit", "").split())[:20] or "tablet"
                    if not name:
                        raise ValueError("Write the medicine's name.")
                    stock = whole(f.get("stock") or "0", 0, MOST_STOCK, "Starting stock")
                    low_at = whole(f.get("low_at") or "10", 0, MOST_STOCK, "Low-stock level")
                    if h.one("SELECT 1 FROM medicines WHERE lower(name)=lower(?)", name):
                        raise ValueError(f"{name} is already in the list. Use Add stock on its row.")
                    conn = h.db()
                    with conn:
                        mid = conn.execute("INSERT INTO medicines(name,unit,stock,low_at,active,created) "
                                           "VALUES(?,?,?,?,1,?)", (name, unit, stock, low_at, stamp())).lastrowid
                        if stock:
                            note_move(conn, mid, stock, "Starting stock")
                    h.log(g.user["id"], f"Medicine stock: {name} added")
                    flash(f"{name} added.")
                elif action in ("restock", "correct", "retire"):
                    m = h.one("SELECT * FROM medicines WHERE id=?", f.get("id", type=int))
                    if not m:
                        raise ValueError("That medicine is not in the list.")
                    conn = h.db()
                    if action == "restock":
                        qty = whole(f.get("qty", ""), 1, MOST_STOCK, "The quantity")
                        with conn:
                            conn.execute("UPDATE medicines SET stock=stock+? WHERE id=?", (qty, m["id"]))
                            note_move(conn, m["id"], qty, f.get("reason", "").strip() or "Stock added")
                        h.log(g.user["id"], f"Medicine stock: {qty} {m['name']} added")
                        flash(f"Added {qty} to {m['name']}.")
                    elif action == "correct":
                        count = whole(f.get("count", ""), 0, MOST_STOCK, "The counted number")
                        reason = f.get("reason", "").strip()
                        if not reason:
                            raise ValueError("Say why the count changes (for example: counted the shelf).")
                        with conn:
                            before = conn.execute("SELECT stock FROM medicines WHERE id=?", (m["id"],)).fetchone()["stock"]
                            conn.execute("UPDATE medicines SET stock=? WHERE id=?", (count, m["id"]))
                            note_move(conn, m["id"], count - before, "Count corrected: " + reason)
                        h.log(g.user["id"], f"Medicine stock: {m['name']} counted as {count}")
                        flash(f"{m['name']} is now {count}.")
                    else:
                        h.run("UPDATE medicines SET active=1-COALESCE(active,1) WHERE id=?", m["id"])
                        h.log(g.user["id"], f"Medicine stock: {m['name']} {'put back in use' if not m['active'] else 'retired'}")
                        flash(f"{m['name']} {'is in use again' if not m['active'] else 'was retired and can no longer be given'}.")
                else:
                    abort(400)
            except ValueError as e:
                flash(str(e))
            return redirect(url_for("medicines", **({"q": request.args["q"]} if request.args.get("q") else {})))
        a = request.args
        term, only = a.get("q", "").strip()[:80], a.get("show", "")
        parts, args = [], []
        if term:
            parts.append("name LIKE ?")
            args.append(f"%{term}%")
        if only == "low":
            parts.append("active=1 AND stock<=low_at")
        elif only != "all":
            parts.append("active=1")
        rows = h.q("SELECT * FROM medicines" + (" WHERE " + " AND ".join(parts) if parts else "") +
                   " ORDER BY (stock<=low_at) DESC, lower(name) LIMIT 500", *args)
        every = h.q("SELECT stock, low_at, active FROM medicines")
        low = sum(1 for r in every if r["active"] and 0 < r["stock"] <= (r["low_at"] or 0))
        out = sum(1 for r in every if r["active"] and r["stock"] <= 0)
        return render_template("medicines.html", rows=rows, term=term, show=only, low=low, out=out,
                               total=sum(1 for r in every if r["active"]), level=level)

    @app.route("/medicines/<int:mid>", methods=["GET", "POST"])
    @h.need(*h.desk_roles)
    def medicine(mid):
        m = h.one("SELECT * FROM medicines WHERE id=?", mid)
        if not m:
            abort(404)
        if request.method == "POST":
            f = request.form
            try:
                name = " ".join(f.get("name", "").split())[:80]
                unit = " ".join(f.get("unit", "").split())[:20] or "tablet"
                low_at = whole(f.get("low_at", ""), 0, MOST_STOCK, "Low-stock level")
                if not name:
                    raise ValueError("Write the medicine's name.")
                if h.one("SELECT 1 FROM medicines WHERE lower(name)=lower(?) AND id!=?", name, mid):
                    raise ValueError(f"{name} is already in the list.")
                h.run("UPDATE medicines SET name=?,unit=?,low_at=? WHERE id=?", name, unit, low_at, mid)
                h.log(g.user["id"], f"Medicine stock: {name} details changed")
                flash("Saved.")
            except ValueError as e:
                flash(str(e))
            return redirect(url_for("medicine", mid=mid))
        moves = h.q("SELECT s.*, u.name by_name FROM stock_log s LEFT JOIN users u ON u.id=s.by_id "
                    "WHERE s.medicine_id=? ORDER BY s.id DESC LIMIT 100", mid)
        gave = h.q("SELECT d.id, d.qty, d.created, d.visit_id, u.name by_name FROM dispenses d "
                   "LEFT JOIN users u ON u.id=d.by_id WHERE d.medicine_id=? ORDER BY d.id DESC LIMIT 100", mid)
        return render_template("medicine.html", m=m, moves=moves, gave=gave, state=level(m["stock"], m["low_at"]))

    @app.context_processor
    def inject():
        return {"vital_labels": VITALS, "stock_level": level}
