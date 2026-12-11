import json
import re
import threading
import time
from datetime import datetime, time as clock_time, timedelta

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

import clock
import notify
from settings import PATIENT_ROLES

STAMP = "%Y-%m-%d %H:%M:%S"
DAY = "%Y-%m-%d"
MISSED_AFTER = 60
LOOKBACK = 24
SNOOZES = (5, 10, 15, 30)
MOST_TIMES = 8
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MEALS = {"": "Any time", "before": "Before meals", "after": "After meals", "with": "With food"}
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ALARM_EVERY = 20

SCHEDULES = {1: ["08:00"], 2: ["08:00", "20:00"], 3: ["08:00", "14:00", "20:00"], 4: ["06:00", "12:00", "18:00", "22:00"],
             5: ["06:00", "10:00", "14:00", "18:00", "22:00"], 6: ["06:00", "10:00", "14:00", "18:00", "22:00", "02:00"]}
MEAL_TIMES = {1: ["07:00"], 2: ["07:00", "18:00"], 3: ["07:00", "12:00", "18:00"]}
COUNTS = (
    (r"\b(?:six times|6 times|6x)\b", 6), (r"\b(?:five times|5 times|5x)\b", 5),
    (r"\b(?:four times|4 times|4x|qid|q\.i\.d\.?|upat ka higayon)\b", 4),
    (r"\b(?:three times|3 times|3x|thrice|tid|t\.i\.d\.?|tulo ka higayon|tatlong beses)\b", 3),
    (r"\b(?:twice|two times|2 times|2x|bid|b\.i\.d\.?|duha ka higayon|dalawang beses)\b", 2),
    (r"\b(?:once|one time|1 time|1x|qd|q\.d\.?|od|daily|every day|each day|everyday|kada adlaw|araw-araw|isang beses)\b", 1))
MOMENTS = (
    ("08:00", r"\b(?:every morning|in the morning|morning|qam|q\.a\.m\.?|buntag|umaga)\b"),
    ("12:00", r"\b(?:noon|lunch|tanghali|udto)\b"),
    ("18:00", r"\b(?:evening|supper|dinner|hapon|hapunan)\b"),
    ("21:00", r"\b(?:at bedtime|bedtime|hs|h\.s\.?|qhs|at night|every night|nightly|before sleep|before sleeping|gabii|gabi)\b"))
AS_NEEDED = r"\b(?:prn|as needed|when needed|if needed|only when needed|when necessary|as required|kung kinahanglan)\b"
WEEKLY = r"\b(?:once a week|once weekly|weekly|every week|every 7 days)\b"
BEFORE = r"\b(?:before (?:meals?|eating|food)|empty stomach|a\.c\.?)\b"
AFTER = r"\b(?:after (?:meals?|eating|food)|p\.c\.?)\b"
WITH = r"\b(?:with (?:meals?|food|milk)|during meals?)\b"
UNITS = {"d": 1, "day": 1, "days": 1, "adlaw": 1, "araw": 1, "w": 7, "wk": 7, "wks": 7, "week": 7, "weeks": 7,
         "mo": 30, "mos": 30, "month": 30, "months": 30}


def migrate(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id), created_by INTEGER REFERENCES users(id),
 medicine TEXT NOT NULL, dosage TEXT DEFAULT '', amount TEXT DEFAULT '', instructions TEXT DEFAULT '',
 meal TEXT DEFAULT '', times TEXT NOT NULL, days TEXT DEFAULT 'daily', start_date TEXT NOT NULL,
 end_date TEXT DEFAULT '', source TEXT DEFAULT 'manual', prescription_id INTEGER REFERENCES prescriptions(id),
 active INTEGER DEFAULT 1, created TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS reminder_doses(id INTEGER PRIMARY KEY,
 reminder_id INTEGER NOT NULL REFERENCES reminders(id), user_id INTEGER NOT NULL REFERENCES users(id),
 due_at TEXT NOT NULL, status TEXT DEFAULT 'due', snooze_until TEXT DEFAULT '', answered_at TEXT,
 answered_by INTEGER REFERENCES users(id), asked_at TEXT, asked_by INTEGER REFERENCES users(id),
 ask_note TEXT DEFAULT '', ask_open INTEGER DEFAULT 0, created TEXT, UNIQUE(reminder_id, due_at))""")


def stamp(value):
    return value.strftime(STAMP)


def read_stamp(text):
    try:
        return datetime.strptime(str(text)[:19], STAMP)
    except ValueError:
        return None


def label(hhmm):
    hour, minute = int(hhmm[:2]), hhmm[3:5]
    return f"{hour % 12 or 12}:{minute} {'PM' if hour >= 12 else 'AM'}"


def shift(hhmm, minutes):
    total = (int(hhmm[:2]) * 60 + int(hhmm[3:5]) + minutes) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def day_text(day):
    return f"{day:%b} {day.day}, {day.year}"


def join_words(parts):
    parts = list(parts)
    if len(parts) <= 2:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def parse_schedule(text, today=None):
    text = re.sub(r"\s+", " ", (text or "").lower())
    today = today or clock.today()
    found = {"times": [], "meal": "", "days": "daily", "duration_days": None, "as_needed": False, "found": False}
    if re.search(AS_NEEDED, text):
        found["as_needed"] = True
    meal = ("before" if re.search(BEFORE, text) else "after" if re.search(AFTER, text)
            else "with" if re.search(WITH, text) else "")
    found["meal"] = meal
    count = 0
    interval = re.search(r"\bevery\s+(\d{1,2})\s*(?:hours?|hrs?|h)\b", text) or re.search(r"\bq\s*(\d{1,2})\s*h\b", text)
    if interval and 1 <= int(interval.group(1)) <= 24:
        count = max(1, min(6, 24 // int(interval.group(1))))
    else:
        for pattern, n in COUNTS:
            if re.search(pattern, text):
                count = n
                break
    moments = [at for at, pattern in MOMENTS if re.search(pattern, text)]
    times = []
    if count and moments and len(moments) == count:
        times = moments
    elif count == 1 and len(moments) == 1:
        times = moments
    elif count:
        times = list(SCHEDULES[count])
        if meal and count in MEAL_TIMES:
            times = [shift(t, {"before": -30, "after": 30}.get(meal, 0)) for t in MEAL_TIMES[count]]
    elif moments:
        times = moments
    if re.search(WEEKLY, text):
        found["days"] = str(today.weekday())
        times = times[:1] or ["08:00"]
    if found["as_needed"]:
        times = []
    found["times"] = sorted(set(times))
    found["found"] = bool(found["times"])
    span = re.search(r"(\d{1,3})\s*(?:-|to)\s*(\d{1,3})\s*(days?|weeks?|wks?|months?|mos?)\b", text)
    if span:
        found["duration_days"] = int(span.group(2)) * UNITS[span.group(3)]
    else:
        single = re.search(r"(?<!every )(?<!every  )\b(\d{1,3})\s*(days?|weeks?|wks?|wk|months?|mos?|d|adlaw|araw)\b", text)
        if single and not re.search(r"every\s+" + single.group(1) + r"\s*" + single.group(2), text):
            found["duration_days"] = int(single.group(1)) * UNITS[single.group(2)]
    if found["duration_days"] is not None and not 1 <= found["duration_days"] <= 365:
        found["duration_days"] = None
    return found


def from_item(item, today=None):
    today = today or clock.today()
    heard = " ".join(str(item.get(f) or "") for f in ("frequency", "timing", "duration", "instructions", "written"))
    plan = parse_schedule(heard, today)
    extras = []
    for field in ("timing", "instructions"):
        value = str(item.get(field) or "").strip()
        if field == "timing" and plan["meal"]:
            continue
        if value and value.lower() not in [e.lower() for e in extras]:
            extras.append(value)
    end = ""
    if plan["duration_days"]:
        end = (today + timedelta(days=plan["duration_days"] - 1)).strftime(DAY)
    return {"medicine": str(item.get("medicine") or "")[:100], "dosage": str(item.get("dosage") or "")[:60],
            "amount": str(item.get("amount") or "")[:60], "instructions": ". ".join(extras)[:300],
            "meal": plan["meal"], "times": plan["times"] or ["08:00"], "days": plan["days"], "start_date": today.strftime(DAY),
            "end_date": end, "found": plan["found"], "as_needed": plan["as_needed"],
            "unclear": bool(item.get("unclear")), "written": str(item.get("written") or "")[:300]}


def times_of(r):
    return [t for t in str(r["times"] or "").split(",") if TIME.match(t)]


def days_of(r):
    if (r["days"] or "daily") == "daily":
        return None
    return {int(x) for x in str(r["days"]).split(",") if x.isdigit() and 0 <= int(x) <= 6}


def due_on(r, day):
    if day.strftime(DAY) < str(r["start_date"]):
        return []
    if r["end_date"] and day.strftime(DAY) > str(r["end_date"]):
        return []
    days = days_of(r)
    if days is not None and day.weekday() not in days:
        return []
    return [datetime.combine(day, clock_time(int(t[:2]), int(t[3:5]))) for t in times_of(r)]


def describe(r):
    if isinstance(r, dict) and "times" in r and isinstance(r["times"], list):
        times, days = r["times"], r["days"]
    else:
        times, days = times_of(r), r["days"]
    amount = (r["amount"] or "").strip()
    name = " ".join(x for x in (r["medicine"], r["dosage"]) if x)
    what = f"{amount} of {name}" if amount and name else (amount or name or "your medicine")
    when = join_words(label(t) for t in times) if times else "the times you choose"
    if (days or "daily") == "daily":
        every = "every day"
    else:
        picked = [WEEKDAYS[int(x)] for x in str(days).split(",") if x.isdigit() and int(x) < 7]
        every = "on " + join_words(picked)
    meal = {"before": ", before meals", "after": ", after meals", "with": ", with food"}.get(r["meal"] or "", "")
    end = str(r["end_date"] or "")
    text = f"Take {what} at {when}, {every}{meal}."
    if end:
        try:
            text += f" Until {day_text(datetime.strptime(end, DAY).date())}."
        except ValueError:
            pass
    return text


def read_form(form, prefix="", today=None):
    today = today or clock.today()

    def field(name, limit):
        return form.get(prefix + name, "").strip()[:limit]

    medicine = field("medicine", 100)
    if not medicine:
        return None, "Type the name of the medicine."
    times = []
    for value in form.getlist(prefix + "time"):
        value = value.strip()
        if not value:
            continue
        if not TIME.match(value):
            return None, "Choose each time of day from the clock, for example 08:00."
        if value not in times:
            times.append(value)
    if not times:
        return None, "Add at least one time of day."
    if len(times) > MOST_TIMES:
        return None, f"Use at most {MOST_TIMES} times a day."
    if form.get(prefix + "every_day"):
        days = "daily"
    else:
        picked = sorted({int(x) for x in form.getlist(prefix + "day") if x.isdigit() and 0 <= int(x) <= 6})
        if not picked:
            return None, "Choose at least one day of the week, or choose every day."
        days = "daily" if len(picked) == 7 else ",".join(map(str, picked))
    meal = field("meal", 10)
    if meal not in MEALS:
        meal = ""
    try:
        start = datetime.strptime(field("start_date", 10) or today.strftime(DAY), DAY).date()
        end = datetime.strptime(field("end_date", 10), DAY).date() if field("end_date", 10) else None
    except ValueError:
        return None, "Choose the dates from the calendar."
    if end and end < start:
        return None, "The last day cannot be before the first day."
    if end and (end - start).days > 365:
        return None, "A reminder can run for at most one year."
    return {"medicine": medicine, "dosage": field("dosage", 60), "amount": field("amount", 60),
            "instructions": field("instructions", 300), "meal": meal, "times": sorted(times), "days": days,
            "start_date": start.strftime(DAY), "end_date": end.strftime(DAY) if end else ""}, ""


class Gate:
    def __init__(self):
        self.lock, self.at = threading.Lock(), 0.0

    def open(self, every):
        with self.lock:
            if time.monotonic() - self.at < every:
                return False
            self.at = time.monotonic()
            return True


def register(app, h):
    q, one, run = h.q, h.one, h.run
    gate = Gate()

    def what_of(r):
        return " ".join(x for x in (r["medicine"], r["dosage"]) if x)

    def admins_except(uid):
        return [a for a in notify.admins(h) if a != uid]

    def announce(r, due):
        at, what = label(due.strftime("%H:%M")), what_of(r)
        amount = f" ({r['amount']})" if r["amount"] else ""
        notify.send(h, [r["user_id"]], f"Time to take your medicine: {what}{amount} at {at}.", url="/reminders",
                    include_self=True)
        notify.send(h, admins_except(r["user_id"]), f"{r['patient']}: time to take {what} ({at}).",
                    url="/admin/reminders", include_self=True)

    def tick(force=False):
        if not force and not app.config.get("TESTING") and not gate.open(15):
            return
        now = clock.now()
        start = now - timedelta(hours=LOOKBACK)
        rows = q("SELECT r.*, u.name patient FROM reminders r JOIN users u ON u.id=r.user_id "
                 "WHERE r.active=1 AND u.active=1")
        for r in rows:
            created = read_stamp(r["created"]) or start
            for day in sorted({start.date(), now.date()}):
                for due in due_on(r, day):
                    if due > now or due < start or due < created.replace(second=0):
                        continue
                    fresh = run("INSERT OR IGNORE INTO reminder_doses(reminder_id,user_id,due_at,status,created) "
                                "VALUES(?,?,?,'due',?)", r["id"], r["user_id"], stamp(due), stamp(now))
                    if fresh.rowcount:
                        announce(r, due)
        cutoff = stamp(now - timedelta(minutes=MISSED_AFTER))
        late = q("SELECT d.id, d.user_id, d.due_at, r.medicine, r.dosage, u.name patient FROM reminder_doses d "
                 "JOIN reminders r ON r.id=d.reminder_id JOIN users u ON u.id=d.user_id WHERE d.status='due' "
                 "AND CASE WHEN d.snooze_until!='' THEN d.snooze_until ELSE d.due_at END<=?", cutoff)
        for d in late:
            done = run("UPDATE reminder_doses SET status='missed', answered_at=? WHERE id=? AND status='due'",
                       stamp(now), d["id"])
            if done.rowcount:
                at, what = label(d["due_at"][11:16]), what_of(d)
                notify.send(h, [d["user_id"]], f"You may have missed your medicine: {what} at {at}.",
                            url="/reminders", include_self=True)
                notify.send(h, admins_except(d["user_id"]), f"{d['patient']} may have missed {what} ({at}).",
                            url="/admin/reminders", include_self=True)

    def agenda(uid=None):
        now = clock.now()
        today = now.date()
        where, args = ("AND r.user_id=?", (uid,)) if uid else ("", ())
        rows = q("SELECT r.*, u.name patient FROM reminders r JOIN users u ON u.id=r.user_id "
                 f"WHERE r.active=1 AND u.active=1 {where}", *args)
        doses = {(d["reminder_id"], d["due_at"]): d for d in q(
            "SELECT * FROM reminder_doses WHERE substr(due_at,1,10)=?" + (" AND user_id=?" if uid else ""),
            today.strftime(DAY), *args)}
        items = []
        for r in rows:
            for due in due_on(r, today):
                dose = doses.get((r["id"], stamp(due)))
                if dose:
                    snoozed = dose["status"] == "due" and dose["snooze_until"] and dose["snooze_until"] > stamp(now)
                    state = "snoozed" if snoozed else dose["status"]
                elif due > now:
                    state = "upcoming"
                else:
                    continue
                items.append({"r": r, "due": due, "time": label(due.strftime("%H:%M")), "dose": dose, "state": state})
        items.sort(key=lambda i: (i["due"], i["r"]["id"]))
        return items

    def panel():
        if not g.get("user"):
            return None
        patient = g.user["role"] in PATIENT_ROLES
        if not patient and g.user["role"] != "admin":
            return None
        tick()
        items = agenda(g.user["id"] if patient else None)
        counts = {k: sum(1 for i in items if i["state"] == k)
                  for k in ("due", "snoozed", "missed", "taken", "skipped", "upcoming")}
        counts["ringing"] = counts["due"]
        up = [i for i in items if i["state"] in ("due", "snoozed", "missed", "upcoming")]
        return {"items": items, "up": up[:6], "counts": counts, "total": len(items)}

    @app.context_processor
    def inject():
        return {"reminder_panel": panel, "describe": describe, "meal_names": MEALS, "weekdays": WEEKDAYS,
                "snoozes": SNOOZES, "alarm_on": lambda: bool(g.get("user") and g.user["role"] in PATIENT_ROLES
                                                              and g.user["email_ok"])}

    app.jinja_env.filters["clock12"] = label

    def people():
        marks = ",".join("?" * len(PATIENT_ROLES))
        return q(f"SELECT id, name, member_no FROM users WHERE role IN ({marks}) AND active=1 "
                 "AND (erased_at IS NULL OR erased_at='') ORDER BY name LIMIT 500", *PATIENT_ROLES)

    def own_or_admin(rid):
        r = one("SELECT r.*, u.name patient FROM reminders r JOIN users u ON u.id=r.user_id WHERE r.id=?", rid)
        if not r or (r["user_id"] != g.user["id"] and g.user["role"] != "admin"):
            abort(404)
        if g.user["role"] not in PATIENT_ROLES and g.user["role"] != "admin":
            abort(403)
        return r

    def target_user():
        if g.user["role"] == "admin":
            uid = request.form.get("user_id", type=int) or request.args.get("for", type=int)
            if not uid:
                return None
            u = one("SELECT id, name, role, active FROM users WHERE id=? AND active=1", uid)
            if not u or u["role"] not in PATIENT_ROLES:
                abort(404)
            return u
        if g.user["role"] not in PATIENT_ROLES:
            abort(403)
        return one("SELECT id, name, role, active FROM users WHERE id=?", g.user["id"])

    def save(owner, data, source, prescription_id=None):
        rid = run("INSERT INTO reminders(user_id,created_by,medicine,dosage,amount,instructions,meal,times,days,"
                  "start_date,end_date,source,prescription_id,active,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                  owner["id"], g.user["id"], data["medicine"], data["dosage"], data["amount"], data["instructions"],
                  data["meal"], ",".join(data["times"]), data["days"], data["start_date"], data["end_date"], source,
                  prescription_id, h.now()).lastrowid
        h.log(owner["id"], f"Added a medicine reminder ({data['medicine'][:60]})")
        return rid

    def tell_owner(owner, text):
        if owner["id"] != g.user["id"]:
            notify.send(h, [owner["id"]], text, url="/reminders")

    def blank(owner_id=None):
        today = clock.today().strftime(DAY)
        return {"medicine": "", "dosage": "", "amount": "", "instructions": "", "meal": "", "times": ["08:00"],
                "days": "daily", "start_date": today, "end_date": "", "found": True, "as_needed": False,
                "unclear": False, "written": ""}

    def form_values(r):
        times = r["times"] if isinstance(r["times"], list) else times_of(r)
        return {**{k: r[k] for k in ("medicine", "dosage", "amount", "instructions", "meal", "days", "start_date",
                                     "end_date")}, "times": times}

    def echo(form, prefix=""):
        days = "daily" if form.get(prefix + "every_day") else ",".join(sorted(form.getlist(prefix + "day")))
        data = {k: form.get(prefix + k, "").strip() for k in ("medicine", "dosage", "amount", "instructions", "meal",
                                                              "start_date", "end_date")}
        times = [t for t in form.getlist(prefix + "time") if t] or ["08:00"]
        return {**blank(), **data, "times": times, "days": days, "use": bool(form.get(prefix + "use"))}

    @app.route("/reminders")
    @h.need()
    def reminders_page():
        if g.user["role"] == "admin":
            return redirect(url_for("reminders_admin"))
        if g.user["role"] not in PATIENT_ROLES:
            abort(403)
        tick()
        uid = g.user["id"]
        mine = q("SELECT * FROM reminders WHERE user_id=? ORDER BY active DESC, id DESC", uid)
        recent = q("SELECT d.*, r.medicine, r.dosage, r.amount FROM reminder_doses d JOIN reminders r ON r.id=d.reminder_id "
                   "WHERE d.user_id=? AND d.status!='due' ORDER BY d.due_at DESC LIMIT 12", uid)
        return render_template("reminders.html", mine=mine, items=agenda(uid), recent=recent, today=clock.today())

    @app.route("/admin/reminders")
    @h.need("admin")
    def reminders_admin():
        tick()
        term = request.args.get("q", "").strip()[:60]
        args, where = [], ""
        if term:
            where, args = " AND (u.name LIKE ? OR r.medicine LIKE ? OR u.member_no LIKE ?)", [f"%{term}%"] * 3
        items = agenda()
        if term:
            low = term.lower()
            items = [i for i in items if low in i["r"]["patient"].lower() or low in i["r"]["medicine"].lower()]
        rows = q("SELECT r.*, u.name patient, u.member_no FROM reminders r JOIN users u ON u.id=r.user_id "
                 f"WHERE u.active=1{where} ORDER BY r.active DESC, u.name, r.id DESC LIMIT 300", *args)
        counts = {k: sum(1 for i in items if i["state"] == k) for k in ("due", "missed", "taken", "upcoming", "skipped")}
        return render_template("reminders_admin.html", items=items, rows=rows, counts=counts, term=term)

    @app.route("/reminders/new", methods=["GET", "POST"])
    @h.need()
    def reminder_new():
        owner = target_user()
        if request.method == "POST":
            if not owner:
                flash("Choose the person this reminder is for.")
                return render_template("reminder_form.html", r=echo(request.form), owner=None, people=people(),
                                       mode="new"), 400
            else:
                data, error = read_form(request.form)
                if error:
                    flash(error)
                    return render_template("reminder_form.html", r=echo(request.form), owner=owner,
                                           people=people() if g.user["role"] == "admin" else [], mode="new"), 400
                save(owner, data, "admin" if g.user["role"] == "admin" else "manual")
                tell_owner(owner, f"{g.user['name']} set a medicine reminder for you: {describe({**data, 'times': data['times']})}")
                flash("Reminder saved. It will ring at the times you chose.")
                return redirect(url_for("reminders_page"))
        return render_template("reminder_form.html", r=blank(), owner=owner,
                               people=people() if g.user["role"] == "admin" else [], mode="new")

    @app.route("/reminders/<int:rid>/edit", methods=["GET", "POST"])
    @h.need()
    def reminder_edit(rid):
        r = own_or_admin(rid)
        owner = {"id": r["user_id"], "name": r["patient"]}
        if request.method == "POST":
            data, error = read_form(request.form)
            if error:
                flash(error)
                return render_template("reminder_form.html", r=echo(request.form), owner=owner, people=[],
                                       mode="edit", rid=rid), 400
            run("UPDATE reminders SET medicine=?,dosage=?,amount=?,instructions=?,meal=?,times=?,days=?,start_date=?,"
                "end_date=? WHERE id=?", data["medicine"], data["dosage"], data["amount"], data["instructions"],
                data["meal"], ",".join(data["times"]), data["days"], data["start_date"], data["end_date"], rid)
            h.log(r["user_id"], f"Changed a medicine reminder ({data['medicine'][:60]})")
            tell_owner(owner, f"{g.user['name']} changed your reminder: {describe(data)}")
            flash("Reminder updated.")
            return redirect(url_for("reminders_page" if g.user["role"] != "admin" else "reminders_admin"))
        return render_template("reminder_form.html", r=form_values(r), owner=owner, people=[], mode="edit", rid=rid)

    @app.post("/reminders/<int:rid>/<action>")
    @h.need()
    def reminder_change(rid, action):
        r = own_or_admin(rid)
        if action not in ("pause", "resume", "delete"):
            abort(404)
        if action == "delete":
            run("DELETE FROM reminder_doses WHERE reminder_id=?", rid)
            run("DELETE FROM reminders WHERE id=?", rid)
            h.log(r["user_id"], f"Deleted a medicine reminder ({r['medicine'][:60]})")
            flash("Reminder deleted.")
        else:
            run("UPDATE reminders SET active=? WHERE id=?", int(action == "resume"), rid)
            h.log(r["user_id"], f"{'Resumed' if action == 'resume' else 'Paused'} a medicine reminder ({r['medicine'][:60]})")
            flash("Reminder is on again." if action == "resume" else "Reminder paused. It will not ring until you turn it on.")
        return redirect(request.form.get("back") if request.form.get("back") in ("/reminders", "/admin/reminders")
                        else url_for("reminders_page"))

    @app.route("/reminders/from-scan/<int:pid>", methods=["GET", "POST"])
    @h.need()
    def reminder_from_scan(pid):
        if g.user["role"] not in PATIENT_ROLES and g.user["role"] != "admin":
            abort(403)
        row = h.owned("prescriptions", pid)
        if row["user_id"] != g.user["id"] and g.user["role"] != "admin":
            abort(404)
        import ai_reader
        draft = json.loads(row["draft"] or "[]")
        checked = bool(row["items"])
        items = json.loads(row["items"]) if checked else draft
        usable = [i for i in items if i.get("medicine") and (checked or not ai_reader.unreadable(i))]
        owner = {"id": row["user_id"], "name": row["patient"]}
        if request.method == "POST":
            count = min(request.form.get("count", type=int) or 0, 20)
            good = []
            for n in range(count):
                prefix = f"i{n}_"
                if not request.form.get(prefix + "use"):
                    continue
                data, error = read_form(request.form, prefix)
                if error:
                    flash(f"Medicine {n + 1}: {error}")
                    cards = [echo(request.form, f"i{k}_") for k in range(count)]
                    return render_template("reminder_scan.html", row=row, cards=cards, checked=checked, owner=owner), 400
                good.append(data)
            if not good:
                flash("Nothing was selected. Tick at least one medicine to add a reminder.")
                return redirect(url_for("reminder_from_scan", pid=pid))
            for data in good:
                save(owner, data, "scan", pid)
            plural = "s" if len(good) != 1 else ""
            tell_owner(owner, f"{g.user['name']} added {len(good)} medicine reminder{plural} from your prescription.")
            flash(f"{len(good)} reminder{plural} saved. Kalinga will ring at the times you set.")
            return redirect(url_for("reminders_page" if g.user["role"] != "admin" else "reminders_admin"))
        if not usable:
            flash("No medicine could be read clearly from this prescription, so there is nothing to add. You can add a reminder by hand.")
            return redirect(url_for("reminder_new", **({"for": row["user_id"]} if g.user["role"] == "admin" else {})))
        cards = []
        for i in usable:
            card = from_item(i)
            cards.append({**card, "use": not card["unclear"] and not card["as_needed"]})
        return render_template("reminder_scan.html", row=row, cards=cards, checked=checked, owner=owner)

    def present(uid):
        now = stamp(clock.now())
        rows = q("SELECT d.*, r.medicine, r.dosage, r.amount, r.instructions, r.meal, a.name asker FROM reminder_doses d "
                 "JOIN reminders r ON r.id=d.reminder_id LEFT JOIN users a ON a.id=d.asked_by "
                 "WHERE d.user_id=? AND ((d.status='due' AND (d.snooze_until='' OR d.snooze_until<=?)) OR d.ask_open=1) "
                 "ORDER BY d.due_at LIMIT 10", uid, now)
        return [{"id": d["id"], "medicine": d["medicine"], "dosage": d["dosage"], "amount": d["amount"],
                 "instructions": d["instructions"], "meal": MEALS.get(d["meal"] or "", "") if d["meal"] else "",
                 "time": label(d["due_at"][11:16]), "late": d["status"] == "missed",
                 "asked_by": d["asker"] if d["ask_open"] else "", "note": d["ask_note"] if d["ask_open"] else ""}
                for d in rows]

    @app.route("/reminders/alarms")
    @h.need()
    def reminder_alarms():
        if g.user["role"] not in PATIENT_ROLES:
            return jsonify({"alarms": [], "every": 60})
        tick()
        return jsonify({"alarms": present(g.user["id"]), "every": ALARM_EVERY * 2, "snoozes": list(SNOOZES)})

    @app.post("/reminders/doses/<int:did>/answer")
    @h.need()
    def dose_answer(did):
        d = one("SELECT d.*, r.medicine, r.dosage, u.name patient FROM reminder_doses d JOIN reminders r ON r.id=d.reminder_id "
                "JOIN users u ON u.id=d.user_id WHERE d.id=?", did)
        if not d or (d["user_id"] != g.user["id"] and g.user["role"] != "admin"):
            abort(404)
        action = request.form.get("action", "")
        now = clock.now()
        at, what = label(d["due_at"][11:16]), what_of(d)
        asked_by = d["asked_by"] if d["ask_open"] else None
        mine = d["user_id"] == g.user["id"]
        if action in ("taken", "skipped"):
            run("UPDATE reminder_doses SET status=?, answered_at=?, answered_by=?, snooze_until='', ask_open=0 WHERE id=?",
                action, stamp(now), g.user["id"], did)
            h.log(d["user_id"], f"Marked a medicine as {action} ({d['medicine'][:60]})")
            if action == "taken" and asked_by:
                notify.send(h, [asked_by], f"{d['patient']} says they took {what} ({at}).", url="/admin/reminders",
                            include_self=True)
            elif action == "skipped":
                notify.send(h, admins_except(d["user_id"]), f"{d['patient']} skipped {what} ({at}).", url="/admin/reminders")
            message = "Marked as taken. Well done." if action == "taken" else "Marked as skipped."
        elif action == "snooze" and mine:
            minutes = request.form.get("minutes", type=int)
            minutes = minutes if minutes in SNOOZES else 10
            run("UPDATE reminder_doses SET status='due', snooze_until=?, answered_at=NULL, ask_open=0 WHERE id=?",
                stamp(now + timedelta(minutes=minutes)), did)
            message = f"Okay. Kalinga will remind you again in {minutes} minutes."
        elif action == "notyet" and mine:
            run("UPDATE reminder_doses SET ask_open=0 WHERE id=?", did)
            if asked_by:
                notify.send(h, [asked_by], f"{d['patient']} has not taken {what} ({at}) yet.", url="/admin/reminders",
                            include_self=True)
            message = "Thank you for telling us. Please take it when you can."
        else:
            abort(400)
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify({"ok": True, "message": message})
        flash(message)
        return redirect(request.form.get("back") if request.form.get("back") in ("/reminders", "/admin/reminders", "/")
                        else url_for("reminders_page"))

    @app.post("/reminders/doses/<int:did>/ask")
    @h.need("admin")
    def dose_ask(did):
        d = one("SELECT d.*, r.medicine, r.dosage, u.name patient FROM reminder_doses d JOIN reminders r ON r.id=d.reminder_id "
                "JOIN users u ON u.id=d.user_id WHERE d.id=?", did)
        if not d:
            abort(404)
        if d["status"] in ("taken", "skipped"):
            flash(f"{d['patient']} already marked this as {d['status']}.")
            return redirect(url_for("reminders_admin"))
        note = request.form.get("note", "").strip()[:200]
        run("UPDATE reminder_doses SET asked_at=?, asked_by=?, ask_note=?, ask_open=1 WHERE id=?",
            h.now(), g.user["id"], note, did)
        at, what = label(d["due_at"][11:16]), what_of(d)
        text = f"{g.user['name']} is checking on you: did you take {what} at {at}? Open Reminders and tell us."
        notify.send(h, [d["user_id"]], text + (f" Message: {note}" if note else ""), url="/reminders")
        h.log(d["user_id"], f"Asked if a medicine was taken ({d['medicine'][:60]})")
        flash(f"Check-in sent to {d['patient']}.")
        return redirect(url_for("reminders_admin"))

    @app.post("/admin/reminders/ask-person/<int:uid>")
    @h.need("admin")
    def person_ask(uid):
        u = one("SELECT id, name FROM users WHERE id=? AND active=1", uid)
        if not u:
            abort(404)
        note = request.form.get("note", "").strip()[:200]
        notify.send(h, [uid], f"{g.user['name']} is checking on you: have you taken your medicine today?"
                    + (f" Message: {note}" if note else ""), url="/reminders")
        h.log(uid, "Sent a medicine check-in message")
        flash(f"Message sent to {u['name']}.")
        return redirect(request.form.get("back") if request.form.get("back", "").startswith("/") and not request.form.get("back", "").startswith("//") else url_for("reminders_admin"))

    h.reminder_tick, h.reminder_agenda = tick, agenda


class Ticker(threading.Thread):
    def __init__(self, app, tick):
        super().__init__(daemon=True, name="reminders")
        self.app, self.tick = app, tick

    def run(self):
        time.sleep(15)
        while True:
            try:
                with self.app.app_context():
                    self.tick(force=True)
            except Exception:
                self.app.logger.exception("The reminder check failed this round")
            time.sleep(30)
