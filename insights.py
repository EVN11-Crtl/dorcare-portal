"""Clinic statistics, and the alerts that tell the team something needs attention.

Statistics only count: how many visits, which diagnoses, how much medicine. They show no names.
Alerts are worked out when the page is opened from the records the portal already keeps (the activity log,
the waiting lists, the medicine stock, the backups), so there is nothing to set up and nothing to forget.
"""
import os
import time
from datetime import date, timedelta

from flask import render_template, request, g

import admin_views
import clock

LEVELS = {"high": 0, "warn": 1, "info": 2}
SHOWN_ON_DASHBOARD = 4
MOST_DAYS = 366 * 5
KEEP = 60  # seconds an answer is reused, so a busy dashboard does not ask the database every time


def month_start(day, back):
    """The first day of the month `back` months before this one's."""
    index = day.year * 12 + day.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


def parse_range(args, today):
    """(start, end) as dates from ?start= and ?end=, the last 30 days when missing or wrong."""
    try:
        end = date.fromisoformat(args.get("end", "")[:10]) if args.get("end") else today
        start = date.fromisoformat(args.get("start", "")[:10]) if args.get("start") else end - timedelta(days=29)
    except ValueError:
        end, start = today, today - timedelta(days=29)
    if start > end:
        start, end = end, start
    if (end - start).days > MOST_DAYS:
        start = end - timedelta(days=MOST_DAYS)
    return start, end


def register(app, h):
    cache = {}

    def between(column):
        return f"substr({column},1,10) BETWEEN ? AND ?"

    # ------------------------------------------------------------ statistics
    def count(sql, *args):
        return h.one(sql, *args)["n"]

    def months(today):
        first = [month_start(today, back) for back in range(5, -1, -1)]
        keys = [d.strftime("%Y-%m") for d in first]
        low = first[0].isoformat()
        table = {k: {"visits": 0, "attendance": 0, "certs": 0, "labs": 0, "erx": 0, "units": 0} for k in keys}
        for name, sql in (
                ("visits", "SELECT substr(visited,1,7) m, COUNT(*) n FROM visits WHERE substr(visited,1,10)>=? GROUP BY 1"),
                ("attendance", "SELECT substr(time_in,1,7) m, COUNT(*) n FROM attendance WHERE substr(time_in,1,10)>=? GROUP BY 1"),
                ("certs", "SELECT substr(reviewed,1,7) m, COUNT(*) n FROM certs WHERE status='approved' AND substr(reviewed,1,10)>=? GROUP BY 1"),
                ("labs", "SELECT substr(created,1,7) m, COUNT(*) n FROM labs WHERE substr(created,1,10)>=? GROUP BY 1"),
                ("erx", "SELECT substr(created,1,7) m, COUNT(*) n FROM erx WHERE substr(created,1,10)>=? GROUP BY 1"),
                ("units", "SELECT substr(created,1,7) m, COALESCE(SUM(qty),0) n FROM dispenses WHERE substr(created,1,10)>=? GROUP BY 1")):
            for r in h.q(sql, low):
                if r["m"] in table:
                    table[r["m"]][name] = int(r["n"])
        return [{"month": date.fromisoformat(k + "-01"), **table[k]} for k in keys]

    @app.route("/statistics")
    @h.need(*h.desk_roles)
    def statistics():
        today = clock.today()
        start, end = parse_range(request.args, today)
        span = (start.isoformat(), end.isoformat())
        summary = {
            "visits": count(f"SELECT COUNT(*) n FROM visits WHERE {between('visited')}", *span),
            "patients": count(f"SELECT COUNT(DISTINCT user_id) n FROM visits WHERE {between('visited')}", *span),
            "attendance": count(f"SELECT COUNT(*) n FROM attendance WHERE {between('time_in')}", *span),
            "certs": count(f"SELECT COUNT(*) n FROM certs WHERE status='approved' AND {between('reviewed')}", *span),
            "labs": count(f"SELECT COUNT(*) n FROM labs WHERE {between('created')}", *span),
            "erx": count(f"SELECT COUNT(*) n FROM erx WHERE {between('created')}", *span),
            "units": count(f"SELECT COALESCE(SUM(qty),0) n FROM dispenses WHERE {between('created')}", *span)}
        diagnoses = h.q("SELECT lower(trim(diagnosis)) name, COUNT(*) n FROM visits WHERE diagnosis!='' AND "
                        f"{between('visited')} GROUP BY 1 ORDER BY n DESC, name LIMIT 10", *span)
        courses = h.q("SELECT CASE WHEN u.course='' OR u.course IS NULL THEN u.role ELSE u.course END name, COUNT(*) n "
                      f"FROM visits v JOIN users u ON u.id=v.user_id WHERE {between('v.visited')} "
                      "GROUP BY 1 ORDER BY n DESC, name LIMIT 8", *span)
        purposes = h.q("SELECT purpose name, COUNT(*) n FROM attendance WHERE purpose!='' AND "
                       f"{between('time_in')} GROUP BY 1 ORDER BY n DESC, name LIMIT 8", *span)
        medicines = h.q("SELECT m.name, m.unit, SUM(d.qty) n FROM dispenses d JOIN medicines m ON m.id=d.medicine_id "
                        f"WHERE {between('d.created')} GROUP BY m.id, m.name, m.unit ORDER BY n DESC, m.name LIMIT 10", *span)
        low = h.q("SELECT id, name, unit, stock, low_at FROM medicines WHERE active=1 AND stock<=low_at "
                  "ORDER BY stock, lower(name) LIMIT 20")
        monthly = months(today)
        top = max([m["visits"] for m in monthly] + [1])
        return render_template("statistics.html", start=start.isoformat(), end=end.isoformat(), summary=summary,
                               diagnoses=diagnoses, courses=courses, purposes=purposes, medicines=medicines,
                               low=low, monthly=monthly, top=top, today=today.isoformat())

    # ------------------------------------------------------------ alerts
    def alert(level, title, detail, endpoint="", **args):
        return {"level": level, "title": title, "detail": detail, "endpoint": endpoint, "args": args}

    def security_alerts(now):
        found = []
        last = h.one("SELECT COALESCE(MAX(id),0) n FROM logs")["n"]
        floor = max(last - 20000, 0)  # the recent end of the log only: it grows for years
        hour = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        day = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        week = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        failed = h.one("SELECT COUNT(*) n, COUNT(DISTINCT ip) places FROM logs WHERE id>? AND created>=? "
                       "AND action LIKE 'Failed sign-in%'", floor, hour)
        if failed["n"] >= 15:
            found.append(alert("high" if failed["n"] >= 50 else "warn", "Many failed sign-ins",
                               f"{failed['n']} failed sign-ins in the last hour from {failed['places']} "
                               f"address{'es' if failed['places'] != 1 else ''}. Someone may be guessing passwords.",
                               "activity", q="Failed sign-in"))
        paused = h.one("SELECT COUNT(*) n FROM logs WHERE id>? AND created>=? AND action LIKE 'Sign-in paused%'",
                       floor, day)["n"]
        if paused:
            found.append(alert("warn" if paused >= 5 else "info", "Sign-ins were paused",
                               f"{paused} time{'s' if paused != 1 else ''} in the last 24 hours someone was paused "
                               "for 15 minutes after too many wrong attempts.", "activity", q="Sign-in paused"))
        wrong = h.q("SELECT a.name, COUNT(*) n FROM logs l JOIN users a ON a.id=l.actor_id WHERE l.id>? AND "
                    "l.created>=? AND (l.action LIKE 'Typed a wrong%') GROUP BY a.id, a.name HAVING COUNT(*)>=5 "
                    "ORDER BY n DESC LIMIT 3", floor, day)
        for r in wrong:
            found.append(alert("warn", "Wrong passwords or codes typed repeatedly",
                               f"{r['name']} typed a wrong password or code {r['n']} times in the last 24 hours.",
                               "activity", q="Typed a wrong"))
        browsing = h.q("SELECT a.name, COUNT(*) n FROM logs l JOIN users a ON a.id=l.actor_id WHERE l.id>? AND "
                       "l.created>=? AND l.actor_id!=l.user_id AND (l.action LIKE 'Personal information viewed%' "
                       "OR (l.action LIKE 'Consultation #%' AND l.action LIKE '% viewed')) "
                       "GROUP BY a.id, a.name HAVING COUNT(*)>=40 ORDER BY n DESC LIMIT 3", floor, hour)
        for r in browsing:
            found.append(alert("warn", "Many patient records opened in one hour",
                               f"{r['name']} opened {r['n']} patient records in the last hour. Check that this was needed.",
                               "activity", q="viewed"))
        refused = h.one("SELECT COUNT(*) n FROM logs WHERE id>? AND created>=? AND action LIKE 'An upload was refused%'",
                        floor, day)["n"]
        if refused >= 3:
            found.append(alert("warn", "Files were refused",
                               f"{refused} uploads were refused by the file check in the last 24 hours.", "activity",
                               q="refused by the file check"))
        exports = h.q("SELECT a.name, COUNT(*) n FROM logs l JOIN users a ON a.id=l.actor_id WHERE l.id>? AND "
                      "l.created>=? AND l.action LIKE 'Exported%' GROUP BY a.id, a.name ORDER BY n DESC LIMIT 5",
                      floor, day)
        if exports:
            who = ", ".join(f"{r['name']} ({r['n']})" for r in exports)
            found.append(alert("info", "Lists were downloaded", f"In the last 24 hours: {who}.", "activity", q="Exported"))
        new = h.one("SELECT COUNT(*) n FROM logs WHERE id>? AND created>=? AND (action LIKE "
                    "'Account created by administrator (doctor)%' OR action LIKE 'Account created by administrator (nurse)%')",
                    floor, week)["n"]
        if new:
            found.append(alert("info", "New clinic accounts",
                               f"{new} doctor or nurse account{'s were' if new != 1 else ' was'} created this week.",
                               "activity", q="Account created"))
        resets = h.one("SELECT COUNT(*) n FROM logs WHERE id>? AND created>=? AND (action LIKE "
                       "'Two-factor sign-in reset%' OR action LIKE 'Password reset by administrator%')",
                       floor, day)["n"]
        if resets:
            found.append(alert("info", "Passwords or two-step sign-in were reset",
                               f"{resets} reset{'s' if resets != 1 else ''} by the administrator in the last 24 hours.",
                               "activity", q="reset"))
        return found

    def setup_alerts(now):
        found = []
        store = app.extensions["database"]
        if not store.cloud:
            folder = os.path.join(app.config["DATA_DIR"], "backups")
            newest = 0
            try:
                for name in os.listdir(folder):
                    if name.endswith(".zip"):
                        newest = max(newest, os.path.getmtime(os.path.join(folder, name)))
            except OSError:
                pass
            if not newest:
                found.append(alert("warn", "No backup yet",
                                   "No backup has been made. Run:  flask --app app backup  and copy the file to "
                                   "another computer or drive."))
            elif time.time() - newest > 7 * 86400:
                found.append(alert("warn", "The last backup is old",
                                   f"The newest backup is {int((time.time() - newest) // 86400)} days old. "
                                   "Run:  flask --app app backup"))
        if not (os.environ.get("PORTAL_DPO_EMAIL", "").strip() and os.environ.get("PORTAL_RETENTION", "").strip()):
            found.append(alert("info", "Privacy details are not filled in",
                               "The Privacy Notice has no Data Protection Officer email or retention period yet "
                               "(PORTAL_DPO_EMAIL and PORTAL_RETENTION).", "privacy"))
        return found

    def work_alerts(now):
        found = []
        old = (clock.today() - timedelta(days=3)).isoformat()
        late = h.one(f"SELECT COUNT(*) n FROM ({admin_views.ALL}) s WHERE s.stage='pending' AND "
                     "substr(s.created,1,10)<?", old)["n"]
        if late:
            found.append(alert("warn", "Requests waiting more than 3 days",
                               f"{late} request{'s are' if late != 1 else ' is'} still pending after 3 days.",
                               "submissions_home"))
        cutoff = (now - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
        asking = h.one("SELECT COUNT(*) n FROM chats WHERE status='requested' AND requested_at<?", cutoff)["n"]
        if asking:
            found.append(alert("high", "A patient has waited for a doctor",
                               f"{asking} doctor request{'s have' if asking != 1 else ' has'} waited more than 15 minutes.",
                               "doctor_requests"))
        rows = h.q("SELECT stock, low_at FROM medicines WHERE active=1")
        out = sum(1 for r in rows if r["stock"] <= 0)
        low = sum(1 for r in rows if 0 < r["stock"] <= (r["low_at"] or 0))
        if out:
            found.append(alert("high", "Medicine finished", f"{out} medicine{'s are' if out != 1 else ' is'} out of stock.",
                               "medicines", show="low"))
        if low:
            found.append(alert("warn", "Medicine running low", f"{low} medicine{'s are' if low != 1 else ' is'} running low.",
                               "medicines", show="low"))
        due = h.one("SELECT COUNT(*) n FROM visits WHERE followup=?", clock.today().isoformat())["n"]
        if due:
            found.append(alert("info", "Patients due back today",
                               f"{due} patient{'s are' if due != 1 else ' is'} due for a follow-up visit today.", "consultations"))
        return found

    def alerts(for_admin):
        key = "admin" if for_admin else "team"
        if not app.config.get("TESTING") and key in cache and time.time() - cache[key][0] < KEEP:
            return cache[key][1]
        now = clock.now()
        found = work_alerts(now) + (security_alerts(now) + setup_alerts(now) if for_admin else [])
        found.sort(key=lambda a: LEVELS[a["level"]])
        cache[key] = (time.time(), found)
        return found

    @app.route("/admin/alerts")
    @h.need("admin")
    def alerts_page():
        return render_template("alerts.html", items=alerts(True))

    def for_dashboard():
        found = alerts(g.user["role"] == "admin")
        return {"items": found[:SHOWN_ON_DASHBOARD], "more": max(len(found) - SHOWN_ON_DASHBOARD, 0),
                "serious": sum(1 for a in found if a["level"] != "info")}

    h.alerts_for_dashboard = for_dashboard
    h.alert_list = alerts
