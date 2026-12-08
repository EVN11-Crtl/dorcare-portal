"""Things that go wrong on a real server: a damaged key file, a full disk, a busy database, a lost upload,
a typo in a setting, the AI service being down, a restart, and strange input."""
import io
import logging
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

import ai_reader
import app as portal
import jobs
from app import create_app, load_secret, whole_number
from tests import test_portal
from tests.test_portal import PW, png


class SecretKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "secret.key")

    def test_first_start_makes_a_long_private_key(self):
        key = load_secret(self.tmp.name)
        self.assertGreaterEqual(len(key), 64)
        self.assertEqual(load_secret(self.tmp.name), key)  # the same on every later start
        self.assertEqual(os.listdir(self.tmp.name), ["secret.key"])  # no temporary files left behind

    def test_an_empty_or_cut_key_file_is_replaced_not_trusted(self):
        for damaged in ("", "abc", "   \n"):
            with open(self.file, "w") as f:
                f.write(damaged)
            key = load_secret(self.tmp.name)
            self.assertGreaterEqual(len(key), 64, repr(damaged))
            with open(self.file) as f:
                self.assertEqual(f.read().strip(), key)

    def test_servers_starting_together_agree_on_one_key(self):
        found = []
        gate = threading.Barrier(8)

        def start():
            gate.wait()
            found.append(load_secret(self.tmp.name))
        threads = [threading.Thread(target=start) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(set(found)), 1, "two servers made different keys")

    def test_a_key_in_the_environment_wins_for_hosts_that_wipe_the_disk(self):
        with mock.patch.dict(os.environ, {"PORTAL_SECRET_KEY": "k" * 40}):
            self.assertEqual(load_secret(self.tmp.name), "k" * 40)
        self.assertFalse(os.path.exists(self.file))
        with mock.patch.dict(os.environ, {"PORTAL_SECRET_KEY": "short"}):  # too weak to use
            self.assertNotEqual(load_secret(self.tmp.name), "short")

    def test_losing_the_key_with_accounts_in_place_is_announced(self):
        app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        app.test_cli_runner().invoke(args=["create-admin", "--email", "a@t.test", "--name", "A", "--password", PW])
        os.remove(self.file)
        with self.assertLogs(level="WARNING") as seen:
            create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        self.assertIn("NEW secret.key", "\n".join(seen.output))


class SettingsTest(unittest.TestCase):
    def test_a_typo_in_a_number_never_stops_the_server(self):
        self.assertEqual(whole_number("abc", 5000), 5000)
        self.assertEqual(whole_number("", 5000), 5000)
        self.assertEqual(whole_number(None, 5000), 5000)
        self.assertEqual(whole_number(" 8080 ", 5000), 8080)
        self.assertEqual(whole_number("99999999", 5000), 65535)
        self.assertEqual(whole_number("-3", 5000), 1)

    def test_a_bad_ai_timeout_falls_back(self):
        for bad in ("abc", "", "1e3", "-5", "99999"):
            with mock.patch.dict(os.environ, {"AI_API_KEY": "k", "AI_TIMEOUT": bad}):
                timeout = ai_reader.settings()["timeout"]
                self.assertTrue(5 <= timeout <= 300, (bad, timeout))

    def test_old_python_gets_a_clear_message(self):
        with open(portal.__file__, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("needs Python 3.10 or newer", source.split("from markupsafe")[0])


class Failures(test_portal.PortalBase):
    def test_a_full_disk_gives_a_message_not_a_crash_and_leaves_no_file(self):
        with mock.patch("werkzeug.datastructures.FileStorage.save", side_effect=OSError(28, "No space left")):
            r = self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(b"could not be saved", self.a.get("/labs").data)
        self.assertEqual(self.a.get("/labs/1").status_code, 404)  # no half-made record

    def test_a_lost_upload_file_is_not_found_not_a_crash(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.assertEqual(self.a.get("/labs/1/file").status_code, 200)
        uploads = os.path.join(self.tmp.name, "uploads")
        for name in os.listdir(uploads):
            os.remove(os.path.join(uploads, name))
        for who in (self.a, self.admin):
            self.assertEqual(who.get("/labs/1/file").status_code, 404)
            self.assertEqual(who.get("/labs/1").status_code, 200)  # the record itself still opens

    def test_a_busy_database_asks_to_retry(self):
        def locked():
            raise sqlite3.OperationalError("database is locked")
        self.app.view_functions["history"] = locked
        r = self.a.get("/history")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.headers["Retry-After"], "5")
        self.assertIn(b"try again", r.data)

    def test_another_database_error_is_a_normal_error_page(self):
        def broken():
            raise sqlite3.OperationalError("no such column: x")
        self.app.view_functions["history"] = broken
        self.app.config["PROPAGATE_EXCEPTIONS"] = False
        r = self.a.get("/history")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn(b"no such column", r.data)  # never shows the technical reason
        self.assertIn(b"Back to home", r.data)

    def test_the_ai_being_down_never_loses_a_prescription(self):
        original = ai_reader.ask
        self.addCleanup(setattr, ai_reader, "ask", original)
        for failure in (ai_reader.AIError("service down"), RuntimeError("boom"), TimeoutError("slow")):
            def down(*args, _f=failure):
                raise _f
            ai_reader.ask = down
            before = self.a.get("/prescriptions").data.count(b"/prescriptions/")
            r = self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg"]), "p.png"))
            self.assertEqual(r.status_code, 302, failure)
            self.assertEqual(self.a.get(r.headers["Location"]).status_code, 200, failure)
            self.assertGreaterEqual(self.a.get("/prescriptions").data.count(b"/prescriptions/"), before)
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        stuck = con.execute("SELECT COUNT(*) FROM prescriptions WHERE ai_state NOT IN ('done')").fetchone()[0]
        con.close()
        self.assertEqual(stuck, 0, "a reading was left on 'running'")

    def test_a_restart_keeps_everyone_signed_in_and_all_records(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        again = create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        self.assertEqual(again.config["SECRET_KEY"], self.app.config["SECRET_KEY"])
        fresh = again.test_client()
        self.a.application = again  # the same browser cookie now meets the restarted server
        self.assertEqual(self.a.get("/labs/1").status_code, 200)
        self.assertEqual(fresh.get("/login").status_code, 200)

    def test_an_interrupted_reading_is_released_at_start(self):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        con.execute("UPDATE labs SET ai_state='running' WHERE id=1")
        con.commit()
        con.close()
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        self.assertEqual(con.execute("SELECT ai_state FROM labs WHERE id=1").fetchone()[0], "done")
        con.close()


class BackgroundJobs(unittest.TestCase):
    def test_a_job_that_fails_is_logged_and_does_not_kill_the_worker(self):
        reader = jobs.Reader(lambda: None, sync=False)
        ran = []
        with self.assertLogs("jobs", level="ERROR"):
            reader.submit(lambda: 1 / 0)
            reader.submit(ran.append, "next")
            reader.pool.shutdown(wait=True)
        self.assertEqual(ran, ["next"])

    def test_saving_a_reading_tries_again_when_the_database_is_busy(self):
        calls = []

        class Con:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def close(self): pass

            def execute(self, sql, args):
                calls.append(1)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("database is locked")

        reader = jobs.Reader(Con, sync=True)
        with mock.patch("jobs.time.sleep"), self.assertLogs("jobs", level="WARNING"):
            reader.save("UPDATE x SET y=?", (1,))
        self.assertEqual(len(calls), 2)


class StrangeInput(test_portal.PortalBase):
    """Every form of the portal, given awkward values by every kind of user. A 500 means a bug."""
    WEIRD = ["", " ", "0", "-1", "9" * 400, "x" * 5000, "\x00", "a\x00b", "<script>alert(1)</script>",
             "' OR 1=1 --", "%s%s%n", "{{7*7}}", "‮\u0000�", "😀" * 200, "../../etc/passwd",
             "2026-13-45", "NaN", "1e999", "\n\r\n", "true", "[]", "{}"]
    FIELDS = ("email", "password", "name", "id_number", "role", "course", "license", "purpose", "note",
              "test_type", "stage", "action", "q", "page", "body", "message", "code", "token", "phone",
              "year", "date", "from", "to", "dosage", "medicine", "quantity", "title", "comment", "status")

    def rules(self):
        skip = {"static", "logout", "keepalive"}
        for rule in self.app.url_map.iter_rules():
            if "POST" in rule.methods and rule.endpoint not in skip:
                yield rule

    def url(self, rule, number):
        path = rule.rule
        for arg in rule.arguments:
            path = path.replace(f"<int:{arg}>", str(number)).replace(f"<{arg}>", "x")
        return path.replace("<path:", "").replace("<string:", "")

    def test_no_form_crashes_whatever_is_typed(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg"]), "p.png"))
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.a, "/chat/request")
        bad, tried = [], 0
        for who, name in ((self.a, "student"), (self.doc, "doctor"), (self.admin, "admin"),
                          (self.app.test_client(), "visitor")):
            for rule in self.rules():
                for number in (1, 999999999999):
                    url = self.url(rule, number)
                    for weird in self.WEIRD[::3] + [self.WEIRD[(number + len(url)) % len(self.WEIRD)]]:
                        data = {field: weird for field in self.FIELDS}
                        data["csrf"] = self.token(who, "/history" if self.signed_in(who) else "/login")
                        r = who.post(url, data=data, content_type="multipart/form-data")
                        tried += 1
                        if r.status_code >= 500:
                            bad.append((name, url, repr(weird)[:30], r.status_code))
                    if not self.signed_in(who) and name != "visitor":
                        who = self.login({"student": "a@t.test", "doctor": "doc@t.test",
                                          "admin": "admin@t.test"}[name])
        self.assertGreater(tried, 500)
        self.assertEqual(bad, [], f"{len(bad)} crashes, e.g. {bad[:5]}")

    def test_no_page_crashes_on_odd_addresses_and_queries(self):
        odd = ["?page=abc", "?page=-5", "?page=99999999999999999999", "?q=" + "%00" * 5, "?q=%ff%fe",
               "?sort=;drop table users", "?from=2026-99-99&to=nope", "?" + "a=1&" * 300]
        pages = ["/history", "/labs", "/prescriptions", "/certificates", "/notifications", "/people",
                 "/admin", "/admin/activity", "/attendance", "/erx", "/chat", "/doctor-requests",
                 "/admin/submissions", "/admin/records"]
        bad = []
        for who in (self.a, self.doc, self.admin):
            for page in pages:
                for query in odd:
                    r = who.get(page + query)
                    if r.status_code >= 500:
                        bad.append((page + query[:20], r.status_code))
        self.assertEqual(bad, [])
        self.assertEqual(self.a.get("/labs/99999999999999999999").status_code, 404)
        self.assertEqual(self.a.get("/labs/-1").status_code, 404)
        self.assertEqual(self.a.get("/labs/%00").status_code, 404)


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
