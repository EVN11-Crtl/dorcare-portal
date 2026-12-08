"""Attacks the portal should withstand."""
import io, os, sqlite3, threading, time, unittest
from unittest import mock

from PIL import Image, PngImagePlugin
from werkzeug.security import generate_password_hash

from test_portal import COURSE, PW, PortalBase, png
import app as app_module
import security
from app import create_app

GOOD = "mango river lantern 42"


class SecurityTest(PortalBase):
    # ---- helpers ----
    def db(self, sql, *args):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        try:
            with con:
                return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def uid(self, mail):
        return self.db("SELECT id FROM users WHERE email=?", mail)[0][0]

    def copy_of(self, c):
        """What a thief with the cookie would have."""
        thief = self.app.test_client()
        thief.set_cookie("dorsu_session", c.get_cookie("dorsu_session").value)
        return thief

    def inside(self, c):
        return c.get("/history").status_code == 200

    def attempt(self, mail, password, ip="127.0.0.1", c=None):
        c = c or self.app.test_client()
        return c.post("/login", data={"email": mail, "password": password, "csrf": self.token(c)},
                      environ_overrides={"REMOTE_ADDR": ip})

    # ---- sessions ----
    def test_copied_cookie_dies_at_sign_out(self):
        thief = self.copy_of(self.a)
        self.assertTrue(self.inside(thief))
        self.post(self.a, "/logout")
        self.assertFalse(self.inside(thief))

    def test_sign_out_leaves_other_devices_signed_in(self):
        phone = self.login("a@t.test")
        self.post(self.a, "/logout")
        self.assertTrue(self.inside(phone))

    def test_own_password_change_signs_out_other_devices(self):
        phone = self.login("a@t.test")
        self.post(self.a, "/account", action="password", current=PW, new=GOOD)
        self.assertTrue(self.inside(self.a))
        self.assertFalse(self.inside(phone))
        self.assertEqual(self.attempt("a@t.test", GOOD).status_code, 302)

    def test_admin_reset_and_disable_end_sessions_for_good(self):
        uid = self.uid("a@t.test")
        self.post(self.admin, f"/admin/users/{uid}", action="password", password=GOOD)
        self.assertFalse(self.inside(self.a))
        again = self.app.test_client()
        self.attempt("a@t.test", GOOD, c=again)
        self.assertTrue(self.inside(again))
        self.post(self.admin, f"/admin/users/{uid}", action="toggle")
        self.assertFalse(self.inside(again))
        self.post(self.admin, f"/admin/users/{uid}", action="toggle")  # enabling must not revive it
        self.assertFalse(self.inside(again))

    def test_sessions_expire_after_twelve_hours_even_if_busy(self):
        self.db("UPDATE sessions SET created='2000-01-01 00:00:00'")
        self.assertFalse(self.inside(self.a))

    def test_form_sent_after_session_ended_asks_to_sign_in(self):
        token = self.token(self.a, "/history")
        self.db("DELETE FROM sessions")
        r = self.a.post("/certificates", data={"purpose": "x", "csrf": token}, follow_redirects=True)
        self.assertIn(b"Please sign in again", r.data)
        self.assertEqual(self.db("SELECT COUNT(*) FROM certs")[0][0], 0)

    def test_database_does_not_hold_usable_session_ids(self):
        with self.a.session_transaction() as s:
            sid = s["sid"]
        stored = [r[0] for r in self.db("SELECT sid FROM sessions")]
        self.assertNotIn(sid, stored)
        self.assertIn(security.digest(sid), stored)

    def test_forged_cookie_is_ignored(self):
        c = self.app.test_client()
        c.set_cookie("dorsu_session", "eyJ1aWQiOjF9.forged.signature")
        self.assertFalse(self.inside(c))

    # ---- guessing passwords ----
    def test_guessing_one_account_from_many_addresses_is_stopped(self):
        codes = [self.attempt("a@t.test", "wrong guess", ip=f"10.0.0.{n}").status_code for n in range(17)]
        self.assertEqual(codes[:15], [200] * 15)
        self.assertEqual(codes[15:], [429, 429])
        self.assertEqual(self.attempt("a@t.test", PW, ip="10.9.9.9").status_code, 429)
        self.assertEqual(self.attempt("b@t.test", PW).status_code, 302)  # others unaffected
        self.assertTrue(self.db("SELECT 1 FROM logs WHERE action LIKE 'Sign-in paused%'"))

    def test_trying_many_accounts_from_one_address_is_stopped(self):
        codes = [self.attempt(f"x{n}@t.test", "wrong guess", ip="10.1.1.1").status_code for n in range(42)]
        self.assertEqual((codes[39], codes[40]), (200, 429))

    def test_right_password_clears_the_count(self):
        for _ in range(3):
            for _ in range(4):
                self.assertEqual(self.attempt("a@t.test", "wrong guess").status_code, 200)
            self.assertEqual(self.attempt("a@t.test", PW).status_code, 302)

    def test_unknown_email_is_refused_the_same_way(self):
        with mock.patch.object(app_module, "check_password_hash",
                               wraps=app_module.check_password_hash) as check:
            known = self.attempt("a@t.test", "wrong guess")
            unknown = self.attempt("nobody@t.test", "wrong guess")
        self.assertEqual(check.call_count, 2)  # same work, so timing does not reveal who has an account
        self.assertEqual(known.status_code, unknown.status_code)
        for r in (known, unknown):
            self.assertIn(b"Wrong email or password.", r.data)

    def test_password_confirmations_are_limited(self):
        for _ in range(5):
            self.post(self.a, "/account", action="password", current="wrong guess", new=GOOD)
        self.post(self.a, "/account", action="password", current=PW, new=GOOD)
        self.assertIn(b"Wait 15 minutes", self.a.get("/account").data)
        self.assertEqual(self.attempt("a@t.test", PW).status_code, 302)  # password unchanged

    def test_certificate_signing_password_is_limited(self):
        self.post(self.doc, "/signature", file=(png(), "s.png"))
        self.post(self.a, "/certificates", purpose="OJT")
        fields = dict(action="approve", remarks="Fit", valid_until="2999-01-01", sign="1")
        for _ in range(5):
            self.post(self.doc, "/certificates/1", password="wrong guess", **fields)
        r = self.post(self.doc, "/certificates/1", password=PW, **fields)
        self.assertIn(b"Wait 15 minutes", r.data)
        self.assertEqual(self.db("SELECT status FROM certs")[0][0], "pending")

    def test_guesses_sent_at_the_same_moment_are_limited_too(self):
        real, seen = app_module.check_password_hash, []

        def slow(*a):
            seen.append(1)
            time.sleep(0.3)
            return real(*a)

        clients = [self.app.test_client() for _ in range(30)]
        tokens = [self.token(c) for c in clients]
        with mock.patch.object(app_module, "check_password_hash", slow):
            threads = [threading.Thread(target=c.post, args=("/login",), kwargs={"data": {
                "email": "a@t.test", "password": "wrong guess", "csrf": t}}) for c, t in zip(clients, tokens)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(seen), 5)

    def test_limiter_holds_under_threads(self):
        limits, got = security.Limiter(), []
        threads = [threading.Thread(target=lambda: got.append(limits.allow("k", 7, 60))) for _ in range(200)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(got), 7)

    # ---- honest records ----
    def test_doctor_is_told_about_a_changed_name(self):
        self.post(self.a, "/certificates", purpose="OJT")
        self.assertNotIn(b"edited the name", self.doc.get("/certificates/1").data)
        self.post(self.a, "/account", action="profile", name="Someone Else", email="a@t.test")
        self.assertIn(b"Changed name from a to Someone Else", self.doc.get("/certificates/1").data)
        r = self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until="2999-01-01",
                      patient_shown="a")
        self.assertIn(b"name changed while this page was open", r.data)
        self.assertEqual(self.db("SELECT status FROM certs")[0][0], "pending")
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until="2999-01-01",
                  patient_shown="Someone Else")
        self.assertEqual(self.db("SELECT status FROM certs")[0][0], "approved")

    def test_nurse_cannot_take_over_the_doctors_feedback(self):
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.doc, "/records/lab/1/status", stage="completed", note="All normal")
        self.post(self.nurse, "/records/lab/1/status", stage="pending")
        self.post(self.nurse, "/records/lab/1/status", stage="completed", note="")
        self.assertEqual(self.db("SELECT reviewer_id FROM labs")[0][0], self.uid("doc@t.test"))

    def test_unshared_prescription_does_not_show_in_staff_history(self):
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        uid = self.uid("a@t.test")
        pages = ((self.nurse, f"/people/{uid}"), (self.nurse, "/"), (self.admin, "/admin/activity"),
                 (self.admin, "/admin/activity?q=prescription&format=csv"))
        for who, path in pages:
            self.assertNotIn(b"prescription photo #1", who.get(path).data, path)
        self.assertIn(b"prescription photo #1", self.a.get("/history").data)
        self.share(self.a)
        self.assertIn(b"prescription photo #1", self.admin.get("/admin/activity").data)

    # ---- choosing passwords ----
    def test_weak_passwords_are_refused_everywhere(self):
        weak = ("short1!", "123456789012", "aaaaaaaaaaaaaa", "Password1234!", "passwordpassword",
                "maria-santos-2026", "2026-77881-xx!", "x" * 129)
        for n, pw in enumerate(weak):
            c = self.app.test_client()
            self.post(c, "/register", role="student", email=f"maria{n}@t.test", name="Maria Santos",
                      id_number="2026-77881", password=pw, consent="1", course=COURSE)
            self.assertFalse(self.db("SELECT 1 FROM users WHERE email=?", f"maria{n}@t.test"), pw)
        self.post(self.a, "/account", action="password", current=PW, new="123456789012")
        uid = self.uid("b@t.test")
        self.post(self.admin, f"/admin/users/{uid}", action="password", password="qwertyuiop12")
        for mail in ("a@t.test", "b@t.test"):
            self.assertEqual(self.attempt(mail, PW).status_code, 302)
        r = self.app.test_cli_runner().invoke(args=["create-admin", "--email", "z@t.test", "--name", "Z",
                                                    "--password", "short"])
        self.assertNotEqual(r.exit_code, 0)

    def test_ordinary_passphrases_are_accepted(self):
        for pw in (GOOD, "correct horse battery", "Ang init karon sa Mati", "x7#kQ2!vLp9z"):
            self.assertEqual(security.password_problem(pw, "a@t.test", "Ana Cruz", "2026-1"), "", pw)

    def test_existing_short_passwords_keep_working(self):
        self.db("UPDATE users SET password=? WHERE email='a@t.test'", generate_password_hash("old-pass10"))
        self.assertEqual(self.attempt("a@t.test", "old-pass10").status_code, 302)

    def test_passwords_are_stored_hashed(self):
        for (stored,) in self.db("SELECT password FROM users"):
            self.assertTrue(stored.startswith("scrypt:"))
            self.assertNotIn(PW, stored)

    # ---- flooding ----
    def test_submissions_per_hour_are_limited(self):
        for n in range(22):
            self.post(self.a, "/certificates", purpose=f"p{n}")
        self.assertEqual(self.db("SELECT COUNT(*) FROM certs")[0][0], 20)
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.assertEqual(self.db("SELECT COUNT(*) FROM labs")[0][0], 0)
        self.assertEqual(self.db("SELECT COUNT(*) FROM prescriptions")[0][0], 0)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "uploads")), [])

    def test_new_accounts_per_address_are_limited(self):
        codes = []
        for n in range(32):
            c = self.app.test_client()
            codes.append(self.post(c, "/register", role="student", email=f"n{n}@t.test", name="New",
                                   id_number=f"N{n}", password=GOOD, consent="1", course=COURSE).status_code)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.db("SELECT COUNT(*) FROM users WHERE email LIKE 'n%@t.test' AND name='New'")[0][0], 30)

    def test_asking_for_a_doctor_over_and_over_is_limited(self):
        for n in range(8):
            self.post(self.a, "/chat/request")
            chat = self.db("SELECT MAX(id) FROM chats")[0][0]
            self.post(self.a, f"/chat/{chat}/new")
        self.assertEqual(self.db("SELECT COUNT(*) FROM chats WHERE requested_at IS NOT NULL")[0][0], 5)

    def test_saving_the_profile_over_and_over_does_not_flood_admin(self):
        for n in range(12):
            self.post(self.a, "/account", action="profile", name="a", email="a@t.test", phone=str(n))
        count = self.db("SELECT COUNT(*) FROM notifications WHERE user_id=1 AND text LIKE '%updated%'")[0][0]
        self.assertLessEqual(count, 5)

    # ---- uploads ----
    def stored(self):
        folder = os.path.join(self.tmp.name, "uploads")
        (name,) = os.listdir(folder)
        return os.path.join(folder, name)

    def test_photo_location_and_hidden_data_are_removed(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # taken sideways
        exif[0x010F] = "SecretCameraMaker"
        exif.get_ifd(0x8825)[1] = "N"  # GPS
        out = io.BytesIO()
        Image.new("RGB", (300, 200), "white").save(out, "JPEG", exif=exif, comment=b"SecretComment")
        body = out.getvalue() + b"<script>alert(1)</script>"
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(body), "me.jpg"))
        with open(self.stored(), "rb") as f:
            saved = f.read()
        for hidden in (b"SecretCameraMaker", b"SecretComment", b"<script>", b"Exif"):
            self.assertNotIn(hidden, saved)
        with Image.open(self.stored()) as im:
            self.assertEqual(im.size, (200, 300))  # still the right way up

    def test_png_text_is_removed(self):
        info = PngImagePlugin.PngInfo()
        info.add_text("Author", "SecretName")
        out = io.BytesIO()
        Image.new("RGBA", (50, 50)).save(out, "PNG", pnginfo=info)
        out.seek(0)
        self.post(self.a, "/labs", test_type="Other", file=(out, "me.png"))
        with open(self.stored(), "rb") as f:
            self.assertNotIn(b"SecretName", f.read())

    def test_sixteen_bit_grey_and_large_photos_survive(self):
        out = io.BytesIO()
        Image.new("I;16", (40, 40), 32768).save(out, "PNG")
        out.seek(0)
        self.post(self.a, "/labs", test_type="Other", file=(out, "xray.png"))
        with Image.open(self.stored()) as im:
            self.assertTrue(120 <= im.convert("L").getpixel((5, 5)) <= 135)
        out = io.BytesIO()
        Image.new("L", (8160, 6144), 90).save(out, "JPEG")
        out.seek(0)
        self.post(self.b, "/labs", test_type="Other", file=(out, "50mp.jpg"))
        self.assertEqual(self.db("SELECT COUNT(*) FROM labs")[0][0], 2)

    def test_broken_or_disguised_files_are_not_kept(self):
        for name, body in (("a.jpg", b"\xff\xd8\xff<html>"), ("b.png", b"\x89PNG\r\n\x1a\n<html>"),
                           ("c.pdf", b"<html><script>"), ("d.svg", b"<svg onload=alert(1)>")):
            self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(body), name))
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "uploads")), [])

    def test_too_large_upload_is_refused(self):
        r = self.post(self.a, "/labs", test_type="Other",
                      file=(io.BytesIO(b"%PDF-" + b"0" * (11 * 1024 * 1024)), "big.pdf"))
        self.assertEqual(r.status_code, 413)

    # ---- every door ----
    def routes(self, method):
        for rule in self.app.url_map.iter_rules():
            if method in rule.methods and rule.endpoint != "static":
                path = rule.rule
                for part in ("<int:rid>", "<int:uid>", "<int:nid>", "<int:vid>", "<int:mid>", "<int:aid>"):
                    path = path.replace(part, "1")
                yield rule.endpoint, path.replace("<token>", "nothing").replace("<kind>", "prescription")

    def test_every_form_needs_its_token(self):
        for endpoint, path in self.routes("POST"):
            for who in (self.admin, self.doc, self.a, self.app.test_client()):
                self.assertEqual(who.post(path, data={"action": "x"}).status_code, 400, path)
            self.assertEqual(self.a.post(path, data={"csrf": "0" * 32}).status_code, 400, path)

    def test_signed_out_visitors_see_nothing_private(self):
        public = {"home", "login", "register", "verify", "erx_verify", "forgot", "manifest", "service_worker", "privacy", "healthz"}
        visitor = self.app.test_client()
        for endpoint, path in self.routes("GET"):
            if endpoint not in public:
                r = visitor.get(path)
                if endpoint == "two_factor_qr":  # exists only half way through signing in
                    self.assertEqual(r.status_code, 404, path)
                    continue
                self.assertEqual(r.status_code, 302, path)
                self.assertIn("/forgot" if endpoint == "reset_password" else "/login", r.headers["Location"], path)
        # the landing page is public: it says the same thing whatever the portal holds
        front = visitor.get("/").get_data(as_text=True)
        for private in ("a@t.test", "doc@t.test", "TEST-0000", "<nav", "Sign out"):
            self.assertNotIn(private, front)

    def test_patients_cannot_open_staff_pages(self):
        for path in ("/admin", "/admin/users/2", "/admin/activity", "/admin/submissions/lab", "/admin/ai",
                     "/scan", "/attendance", "/attendance?format=csv", "/people/2", "/evaluation",
                     "/doctor-requests", "/signature"):
            self.assertIn(self.a.get(path).status_code, (403, 404), path)

    def test_silly_numbers_do_not_crash_anything(self):
        self.app.config["PROPAGATE_EXCEPTIONS"] = False
        huge = "9" * 40
        self.post(self.a, "/chat/send", body="hello")
        for who, path in ((self.admin, f"/admin/activity?page={huge}"),
                          (self.admin, f"/admin/submissions/lab?page={huge}"),
                          (self.admin, "/admin/submissions/lab?endpoint=x&_method=PUT"),
                          (self.admin, "/admin/activity?endpoint=x&_method=PUT"),
                          (self.a, f"/chat/1/updates?after={huge}"), (self.a, "/chat/1/updates?after=-5")):
            self.assertEqual(who.get(path).status_code, 200, path)

    def test_exported_lists(self):
        self.post(self.nurse, f"/people/{self.uid('a@t.test')}", action="in", purpose="=cmd()")
        text = self.nurse.get("/attendance?format=csv").data.decode("utf-8-sig")
        self.assertIn("'=cmd()", text)  # not run as a formula
        self.assertTrue(text.strip().splitlines()[1].endswith(","), text)  # empty cell stays empty
        self.assertTrue(self.db("SELECT 1 FROM logs WHERE action='Exported the attendance list'"))

    # ---- browser rules ----
    def test_security_headers(self):
        r = self.a.get("/history")
        csp = r.headers["Content-Security-Policy"]
        for rule in ("default-src 'self'", "frame-ancestors 'none'", "form-action 'self'",
                     "base-uri 'none'", "object-src 'none'"):
            self.assertIn(rule, csp)
        self.assertNotIn("unsafe", csp)
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertIn("camera=(self)", r.headers["Permissions-Policy"])
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertNotIn("Strict-Transport-Security", r.headers)
        cookie = self.attempt("a@t.test", PW).headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_https_mode(self):
        app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True, "SESSION_COOKIE_SECURE": True})
        r = app.test_client().get("/login", base_url="https://localhost")
        self.assertIn("max-age", r.headers["Strict-Transport-Security"])
        self.assertTrue(r.headers["Set-Cookie"].startswith("__Host-dorsu="))
        self.assertIn("Secure", r.headers["Set-Cookie"])

    def test_unknown_host_names_are_refused(self):
        c = self.app.test_client()
        for good in ("http://localhost:5000", "http://127.0.0.1:5000"):
            self.assertEqual(c.get("/login", base_url=good).status_code, 200, good)
        for path in ("/login", "/", "/static/style.css", "/no-such-page"):
            self.assertEqual(c.get(path, base_url="http://evil.example").status_code, 400, path)
        with mock.patch.dict(os.environ, {"PORTAL_HOSTS": "clinic.dorsu.test, 192.168.1.5",
                                          "PORTAL_BASE_URL": "https://health.dorsu.test"}):
            app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        for good in ("http://clinic.dorsu.test", "http://192.168.1.5:5000", "https://health.dorsu.test"):
            self.assertEqual(app.test_client().get("/login", base_url=good).status_code, 200, good)


if __name__ == "__main__":
    unittest.main()
