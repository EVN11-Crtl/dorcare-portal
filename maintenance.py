"""Automatic backups, clearing out leftovers, and the System status page for the administrator.

Everything here is quiet by design: it never blocks a page, never touches a record that is still in use,
and a failure is logged and shown on the status page instead of breaking the website.
"""
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile

from datetime import timedelta

from flask import flash, g, redirect, render_template, request, send_file, url_for

import ai_reader
import clock
import virusscan

log = logging.getLogger("portal.maintenance")
EVERY = 20 * 60            # how often the scheduler looks around (seconds)
BACKUP_AFTER = 23 * 3600   # a new backup when the newest is older than this
CLEAN_AFTER = 30 * 86400   # a clean-up about once a month
GRACE = 7 * 86400          # a new upload is never removed in its first week
LOW_DISK, VERY_LOW_DISK = 1 << 30, 200 << 20


def folder_for(data_dir):
    return os.path.join(data_dir, "backups")


def backups(data_dir, folder=None):
    """[(path, modified time, size)], newest first."""
    folder, found = folder or folder_for(data_dir), []
    try:
        for name in os.listdir(folder):
            if name.endswith(".zip"):
                p = os.path.join(folder, name)
                found.append((p, os.path.getmtime(p), os.path.getsize(p)))
    except OSError:
        pass
    return sorted(found, key=lambda x: x[1], reverse=True)


def keep_count():
    try:
        return max(2, min(int(os.environ.get("PORTAL_BACKUP_KEEP", "14")), 365))
    except ValueError:
        return 14


def make_backup(data_dir, cloud=False, folder=None, keep=None):
    """One dated zip: the database and the uploaded files (cloud database: the files only, since the
    database is backed up from the Supabase dashboard). Old ones beyond `keep` are removed. Returns the path."""
    folder = folder or folder_for(data_dir)
    os.makedirs(folder, exist_ok=True)
    prefix = "uploads-backup" if cloud else "portal-backup"
    final = os.path.join(folder, f"{prefix}-{clock.now():%Y%m%d-%H%M%S}.zip")
    part = final + ".part"  # a half-written file must never look like a good backup
    try:
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            if not cloud:
                copy = os.path.join(tmp, "portal.db")
                source, target = sqlite3.connect(os.path.join(data_dir, "portal.db")), sqlite3.connect(copy)
                try:
                    source.backup(target)  # a safe copy even while people are using the portal
                finally:
                    target.close()
                    source.close()
                z.write(copy, "portal.db")
            uploads = os.path.join(data_dir, "uploads")
            for root, _, files in os.walk(uploads):
                for f in files:
                    path = os.path.join(root, f)
                    z.write(path, os.path.join("uploads", os.path.relpath(path, uploads)))
        os.replace(part, final)
    finally:
        if os.path.exists(part):
            os.remove(part)
    for old in backups(data_dir, folder)[keep or keep_count():]:
        try:
            os.remove(old[0])
        except OSError:
            pass
    return final


def referenced_files(connect):
    con = connect()
    try:
        names = set()
        for table in ("labs", "prescriptions"):
            names.update(r[0] for r in con.execute(f"SELECT file FROM {table} WHERE file IS NOT NULL").fetchall())
        return names
    finally:
        con.close()


def orphan_uploads(data_dir, connect, grace=GRACE):
    """Files in the uploads folder that no lab result or prescription points to and that are not brand new."""
    used = referenced_files(connect)
    uploads, found = os.path.join(data_dir, "uploads"), []
    for name in os.listdir(uploads):
        p = os.path.join(uploads, name)
        if name not in used and os.path.isfile(p) and time.time() - os.path.getmtime(p) > grace:
            found.append((p, os.path.getsize(p)))
    return found


def clean_uploads(data_dir, connect, dry_run=False):
    """Removes the leftovers. Returns (how many, bytes)."""
    count = size = 0
    for p, n in orphan_uploads(data_dir, connect):
        if not dry_run:
            try:
                os.remove(p)
            except OSError:
                continue
        count, size = count + 1, size + n
    return count, size


def clear_expired(connect):
    """Old one-time links, finished sign-in blocks and stale sessions."""
    stamp = "%Y-%m-%d %H:%M:%S"
    day = lambda d: (clock.now() - timedelta(days=d)).strftime(stamp)
    now = clock.now().strftime(stamp)
    con = connect()
    try:
        with con:
            con.execute("DELETE FROM reset_tokens WHERE created<?", (day(1),))
            con.execute("DELETE FROM email_tokens WHERE created<?", (day(2),))
            con.execute("DELETE FROM sessions WHERE created<?", (day(2),))
            con.execute("DELETE FROM login_blocks WHERE until<?", (now,))
    finally:
        con.close()


def size_text(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def age_text(seconds):
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} minutes"
    if seconds < 86400 * 2:
        return f"{int(seconds // 3600)} hours"
    return f"{int(seconds // 86400)} days"


class Scheduler:
    """One background thread. It runs the daily backup and the monthly clean-up without anyone asking."""

    def __init__(self, app, store):
        self.app, self.store = app, store
        self.data_dir = app.config["DATA_DIR"]
        self.state_file = os.path.join(self.data_dir, "maintenance.json")

    def state(self):
        try:
            with open(self.state_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def remember(self, **values):
        state = self.state()
        state.update(values)
        tmp = self.state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, self.state_file)

    def claim(self):
        """Only one process may work at a time (several may share this folder). Stale after an hour."""
        lock = os.path.join(self.data_dir, "maintenance.lock")
        try:
            if time.time() - os.path.getmtime(lock) > 3600:
                os.remove(lock)
        except OSError:
            pass
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return lock
        except OSError:
            return None

    def once(self):
        lock = self.claim()
        if not lock:
            return
        try:
            newest = backups(self.data_dir)
            if not newest or time.time() - newest[0][1] > BACKUP_AFTER:
                try:
                    path = make_backup(self.data_dir, self.store.cloud)
                    self.remember(backup_at=time.time(), backup_error="")
                    log.info("Backup saved: %s", os.path.basename(path))
                except Exception as e:  # shown on the status page
                    self.remember(backup_error=f"{type(e).__name__}: {str(e)[:120]}", backup_failed_at=time.time())
                    log.exception("The automatic backup failed")
            if time.time() - self.state().get("clean_at", 0) > CLEAN_AFTER:
                try:
                    count, size = clean_uploads(self.data_dir, self.store.connect)
                    clear_expired(self.store.connect)
                    self.remember(clean_at=time.time(), clean_count=count, clean_bytes=size)
                except Exception:
                    log.exception("The automatic clean-up failed")
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass

    def loop(self):
        time.sleep(30)  # let the site start first
        while True:
            try:
                self.once()
            except Exception:
                log.exception("Maintenance stopped for this round")
            time.sleep(EVERY)

    def start(self):
        threading.Thread(target=self.loop, name="maintenance", daemon=True).start()


def register(app, h, outbox, scheduler):
    admin = h.need("admin")

    def row(level, title, detail, fix=""):
        return {"level": level, "title": title, "detail": detail, "fix": fix}

    def checks():
        data_dir, store = app.config["DATA_DIR"], app.extensions["database"]
        state, rows = scheduler.state(), []
        # database
        began = time.perf_counter()
        try:
            h.one("SELECT COUNT(*) n FROM users")
            ms = (time.perf_counter() - began) * 1000
            kind = "Supabase cloud database" if store.cloud else "SQLite file"
            extra = ""
            if not store.cloud:
                con = sqlite3.connect(os.path.join(data_dir, "portal.db"))
                try:
                    verdict = con.execute("PRAGMA quick_check").fetchone()[0]
                finally:
                    con.close()
                extra = f" Integrity check: {verdict}. File size {size_text(os.path.getsize(os.path.join(data_dir, 'portal.db')))}."
                level = "ok" if verdict == "ok" else "bad"
            else:
                level = "ok"
            rows.append(row(level if ms < 1500 else "warn", "Database", f"{kind}, answered in {ms:.0f} ms.{extra}"))
        except Exception as e:
            rows.append(row("bad", "Database", f"Not answering ({type(e).__name__})."))
        # backups
        found = backups(data_dir)
        what = "Uploaded files only (the cloud database is backed up from the Supabase dashboard)" if store.cloud \
            else "Database and uploaded files"
        if not found:
            rows.append(row("bad", "Backups", "No backup yet. The automatic one runs within the hour, or press Back up now.",
                            "backup"))
        else:
            age = time.time() - found[0][1]
            level = "ok" if age < 36 * 3600 else ("warn" if age < 4 * 86400 else "bad")
            detail = f"{what}. Newest is {age_text(age)} old, {len(found)} kept, {size_text(found[0][2])}."
            if state.get("backup_error"):
                level, detail = "warn", detail + f" The last automatic attempt failed: {state['backup_error']}"
            rows.append(row(level, "Backups", detail + " Copy one to another computer or drive from time to time.", "backup"))
        # uploads and disk
        uploads = os.path.join(data_dir, "uploads")
        files = [os.path.join(uploads, n) for n in os.listdir(uploads)]
        total = sum(os.path.getsize(p) for p in files if os.path.isfile(p))
        try:
            leftovers = orphan_uploads(data_dir, store.connect)
        except Exception:
            leftovers = []
        rows.append(row("ok" if len(leftovers) < 50 else "warn", "Uploaded files",
                        f"{len(files)} files, {size_text(total)}. {len(leftovers)} not used by any record "
                        f"({size_text(sum(n for _, n in leftovers))}).", "clean"))
        free = shutil.disk_usage(data_dir).free
        rows.append(row("bad" if free < VERY_LOW_DISK else "warn" if free < LOW_DISK else "ok", "Disk space",
                        f"{size_text(free)} free."))
        # services
        ai = ai_reader.status()
        rows.append(row("ok" if ai["ok"] else "warn", "AI reader", ai["message"] or "Not set up.", "ai"))
        mail = outbox.mail_ready()
        rows.append(row("ok" if mail else "warn", "Email",
                        "Set up. Password reset and the email check at sign-up work." if mail else
                        "Not set up, so forgot-password and the email check at sign-up are off."))
        rows.append(row("ok" if outbox.sms_ready() else "info", "Text messages",
                        "Set up." if outbox.sms_ready() else "Not set up (optional)."))
        rows.append(row("ok" if virusscan.scanners() else "warn", "Virus scan of uploads",
                        "A scanner is installed." if virusscan.scanners() else
                        "No scanner found. Uploads are still checked as pictures or PDFs, but not scanned for viruses."))
        # people and privacy
        no2fa = h.one("SELECT COUNT(*) n FROM users WHERE role IN ('admin','doctor','nurse') AND active=1 "
                      "AND COALESCE(totp_on,0)=0")["n"]
        rows.append(row("ok" if not no2fa else "warn", "Two-factor sign-in",
                        "Every clinic account uses it." if not no2fa else
                        f"{no2fa} clinic or admin account{'s have' if no2fa != 1 else ' has'} not set it up yet."))
        rows.append(row("ok" if (os.environ.get("PORTAL_DPO_EMAIL") and os.environ.get("PORTAL_RETENTION")) else "warn",
                        "Privacy details",
                        "Data Protection Officer and keeping period are filled in." if
                        (os.environ.get("PORTAL_DPO_EMAIL") and os.environ.get("PORTAL_RETENTION")) else
                        "The Privacy Notice has no officer email or keeping period (PORTAL_DPO_EMAIL, PORTAL_RETENTION)."))
        secure = bool(app.config.get("SESSION_COOKIE_SECURE"))
        rows.append(row("ok" if secure else "info", "Secure connection (HTTPS)",
                        "On." if secure else "Off. Fine for a trial on one computer. Turn it on before real use."))
        loaded = h.one("SELECT COUNT(*) n FROM school_records")["n"]
        rows.append(row("ok" if loaded else "info", "University records",
                        f"{loaded} people loaded. Sign-up is checked against them." if loaded else
                        "Not loaded, so anyone can register with any ID number."))
        # automatic work
        if state.get("clean_at"):
            rows.append(row("ok", "Automatic clean-up",
                            f"Last run {age_text(time.time() - state['clean_at'])} ago: "
                            f"{state.get('clean_count', 0)} unused files removed."))
        else:
            rows.append(row("info", "Automatic clean-up", "Runs about once a month. It has not run yet."))
        return rows

    @app.route("/admin/status")
    @admin
    def system_status():
        rows = checks()
        worst = "bad" if any(r["level"] == "bad" for r in rows) else "warn" if any(r["level"] == "warn" for r in rows) else "ok"
        return render_template("system_status.html", rows=rows, worst=worst,
                               scheduled=bool(app.config.get("MAINTENANCE_ON")))

    @app.post("/admin/status/backup")
    @admin
    def status_backup():
        if not h.limits.allow(("backup now", g.user["id"]), 3, 600):
            flash("Wait a few minutes before backing up again.")
        else:
            try:
                path = make_backup(app.config["DATA_DIR"], app.extensions["database"].cloud)
                scheduler.remember(backup_at=time.time(), backup_error="")
                h.log(g.user["id"], "Made a backup")
                flash(f"Backup saved ({size_text(os.path.getsize(path))}).")
            except Exception as e:
                log.exception("Backup failed")
                flash(f"The backup failed: {type(e).__name__}. Check the disk space.")
        return redirect(url_for("system_status"))

    @app.post("/admin/status/clean")
    @admin
    def status_clean():
        count, size = clean_uploads(app.config["DATA_DIR"], app.extensions["database"].connect)
        clear_expired(app.extensions["database"].connect)
        scheduler.remember(clean_at=time.time(), clean_count=count, clean_bytes=size)
        h.log(g.user["id"], f"Cleaned up {count} unused uploaded files")
        flash(f"Removed {count} unused file{'s' if count != 1 else ''} ({size_text(size)})." if count
              else "Nothing to remove. Every uploaded file belongs to a record.")
        return redirect(url_for("system_status"))

    @app.post("/admin/status/download")
    @admin
    def status_download():
        found = backups(app.config["DATA_DIR"])
        refused = h.confirm_password(request.form.get("password", ""))
        if refused:
            flash("Wrong password." if refused == "wrong" else refused)
            return redirect(url_for("system_status"))
        if not found:
            flash("There is no backup to download yet.")
            return redirect(url_for("system_status"))
        h.log(g.user["id"], "Downloaded a backup")
        return send_file(found[0][0], as_attachment=True, download_name=os.path.basename(found[0][0]))
