"""Automatic backups, clean-up and the System status page."""
import io
import os
import time
import zipfile
from unittest import mock

import maintenance
from test_features import Base
from test_portal import PW


class MaintenanceTest(Base):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp.name
        self.uploads = os.path.join(self.dir, "uploads")
        self.store = self.app.extensions["database"]

    def old_file(self, name, days=10, data=b"x"):
        p = os.path.join(self.uploads, name)
        with open(p, "wb") as f:
            f.write(data)
        t = time.time() - days * 86400
        os.utime(p, (t, t))
        return p

    def test_a_backup_holds_the_database_and_the_uploads(self):
        self.old_file("keep.png", 0, b"picture")
        path = maintenance.make_backup(self.dir)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(sorted(z.namelist()), ["portal.db", "uploads/keep.png"])
            self.assertIsNone(z.testzip())
        self.assertFalse(any(n.endswith(".part") for n in os.listdir(os.path.join(self.dir, "backups"))))

    def test_with_the_cloud_database_only_the_files_are_saved(self):
        self.old_file("a.png", 0)
        path = maintenance.make_backup(self.dir, cloud=True)
        self.assertIn("uploads-backup", os.path.basename(path))
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist(), ["uploads/a.png"])

    def test_old_backups_are_removed_but_the_newest_stay(self):
        folder = os.path.join(self.dir, "backups")
        os.makedirs(folder)
        for i in range(6):
            p = os.path.join(folder, f"portal-backup-2020010{i}-000000.zip")
            open(p, "wb").write(b"z")
            os.utime(p, (time.time() - (10 - i) * 86400,) * 2)
        maintenance.make_backup(self.dir, keep=3)
        names = sorted(os.listdir(folder))
        self.assertEqual(len(names), 3)
        self.assertIn("portal-backup-20200105-000000.zip", names)
        self.assertNotIn("portal-backup-20200100-000000.zip", names)

    def test_a_failed_backup_leaves_no_half_file(self):
        with mock.patch("maintenance.zipfile.ZipFile.write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                maintenance.make_backup(self.dir)
        folder = os.path.join(self.dir, "backups")
        self.assertEqual(os.listdir(folder), [])

    def test_cleanup_removes_only_old_unused_files(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        used = self.db("SELECT file FROM labs")[0][0]
        self.assertTrue(used)
        os.utime(os.path.join(self.uploads, used), (time.time() - 90 * 86400,) * 2)  # old, but a record uses it
        lonely = self.old_file("lonely.png", 30)
        fresh = self.old_file("fresh.png", 1)
        self.assertEqual(maintenance.clean_uploads(self.dir, self.store.connect, dry_run=True)[0], 1)
        self.assertTrue(os.path.exists(lonely))
        self.assertEqual(maintenance.clean_uploads(self.dir, self.store.connect)[0], 1)
        self.assertFalse(os.path.exists(lonely))
        self.assertTrue(os.path.exists(fresh))
        self.assertTrue(os.path.exists(os.path.join(self.uploads, used)))

    def test_old_links_and_blocks_are_cleared(self):
        uid = self.uid("a@t.test")
        self.db("INSERT INTO reset_tokens(token,user_id,created) VALUES('old',?,'2020-01-01 00:00:00')", uid)
        self.db("INSERT INTO email_tokens(token,user_id,created) VALUES('old',?,'2020-01-01 00:00:00')", uid)
        self.db("INSERT INTO login_blocks(rule_key,who,until) VALUES('k','w','2020-01-01 00:00:00')")
        maintenance.clear_expired(self.store.connect)
        for table in ("reset_tokens", "email_tokens", "login_blocks"):
            self.assertEqual(self.db(f"SELECT COUNT(*) FROM {table}")[0][0], 0, table)
        self.assertTrue(self.inside(self.a))  # a current session is kept

    def test_the_scheduler_backs_up_once_a_day_and_not_twice(self):
        s = maintenance.Scheduler(self.app, self.store)
        s.once()
        self.assertEqual(len(maintenance.backups(self.dir)), 1)
        self.assertGreater(s.state()["clean_at"], 0)
        s.once()
        self.assertEqual(len(maintenance.backups(self.dir)), 1)
        newest = maintenance.backups(self.dir)[0][0]
        os.utime(newest, (time.time() - 30 * 3600,) * 2)
        time.sleep(1.1)  # file names carry the second
        s.once()
        self.assertEqual(len(maintenance.backups(self.dir)), 2)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "maintenance.lock")))

    def test_another_running_copy_blocks_the_scheduler(self):
        s = maintenance.Scheduler(self.app, self.store)
        open(os.path.join(self.dir, "maintenance.lock"), "w").close()
        s.once()
        self.assertEqual(maintenance.backups(self.dir), [])

    def test_only_the_administrator_sees_the_status_page(self):
        r = self.admin.get("/admin/status")
        self.assertEqual(r.status_code, 200)
        page = r.get_data(as_text=True)
        for word in ("System status", "Database", "Backups", "Uploaded files", "Disk space", "Email", "AI reader"):
            self.assertIn(word, page)
        for c in (self.doc, self.nurse, self.a):
            self.assertEqual(c.get("/admin/status").status_code, 403)
            for path in ("backup", "clean", "download"):
                self.assertEqual(self.post(c, f"/admin/status/{path}").status_code, 403)

    def test_back_up_now_and_download_with_the_password(self):
        self.post(self.admin, "/admin/status/backup")
        self.assertEqual(len(maintenance.backups(self.dir)), 1)
        r = self.post(self.admin, "/admin/status/download", password="wrong password here")
        self.assertEqual(r.status_code, 302)
        r = self.post(self.admin, "/admin/status/download", password=PW)
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(r.data)))
        self.assertIn("Downloaded a backup", str(self.db("SELECT action FROM logs")))

    def test_the_clean_button_and_command(self):
        self.old_file("lonely.png", 30)
        r = self.post(self.admin, "/admin/status/clean")
        self.assertEqual(r.status_code, 302)
        self.assertFalse(os.path.exists(os.path.join(self.uploads, "lonely.png")))
        self.old_file("again.png", 30)
        out = self.app.test_cli_runner().invoke(args=["clean-uploads", "--dry-run"])
        self.assertIn("Would remove 1 file", out.output)
        self.assertTrue(os.path.exists(os.path.join(self.uploads, "again.png")))

    def test_the_backup_command_still_works(self):
        out = self.app.test_cli_runner().invoke(args=["backup"])
        self.assertEqual(out.exit_code, 0, out.output)
        self.assertEqual(len(maintenance.backups(self.dir)), 1)
