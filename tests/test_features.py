"""Two-factor sign-in, forgot password, alerts, university records, file checks and the phone app."""
import io, json, os, re, sqlite3, sys, time, unittest, zlib
from unittest import mock

from PIL import Image

from test_portal import COURSE, PW, PortalBase, png
import database
import outbox
import records
import twofactor
import virusscan

NEW = "mango river lantern 42"


class Base(PortalBase):
    def db(self, sql, *args):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        try:
            with con:
                return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def uid(self, mail):
        return self.db("SELECT id FROM users WHERE email=?", mail)[0][0]

    def inside(self, c):
        return c.get("/history").status_code == 200

    def flashed(self, c, url="/login"):
        return c.get(url, follow_redirects=True).get_data(as_text=True)


class TwoFactorTest(Base):
    def setUp(self):
        super().setUp()
        self.app.config["REQUIRE_2FA"] = True

    def password_step(self, mail="doc@t.test"):
        c = self.app.test_client()
        r = self.post(c, "/login", email=mail, password=PW)
        return c, r

    def code(self, mail, later=0):
        uid, nonce = self.db("SELECT id, totp_nonce FROM users WHERE email=?", mail)[0]
        secret = twofactor.secret_for(self.app.config["SECRET_KEY"], uid, nonce)
        return twofactor.code_at(secret, int(time.time() // 30) + later)

    def send_code(self, c, code):
        return c.post("/two-factor", data={"code": code, "csrf": self.token(c, "/two-factor")})

    def enrol(self, mail="doc@t.test"):
        c, r = self.password_step(mail)
        self.assertIn("/two-factor", r.headers["Location"])
        c.get("/two-factor")
        page = self.send_code(c, self.code(mail)).get_data(as_text=True)
        codes = re.findall(r"<code>([a-z0-9]{5}-[a-z0-9]{5})</code>", page)
        self.assertEqual(len(codes), 8, page[:2000])
        return c, codes

    def test_published_test_value(self):
        # RFC 6238 appendix B: SHA-1 secret "12345678901234567890" at time 59 gives ...287082
        self.assertEqual(twofactor.code_at("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1), "287082")
        self.assertIsNone(twofactor.matching_step("GEZDGNBVGY3TQOJQ", "１２３４５６"))

    def test_password_alone_opens_nothing_for_clinic_accounts(self):
        for mail in ("doc@t.test", "nurse@t.test", "admin@t.test"):
            c, r = self.password_step(mail)
            self.assertIn("/two-factor", r.headers["Location"], mail)
            for path in ("/history", "/account", "/admin", "/scan"):
                self.assertIn("/login", c.get(path).headers.get("Location", ""), path)
            self.assertIn("without the queue", c.get("/").get_data(as_text=True))  # only the public page
        self.assertEqual(self.db("SELECT COUNT(*) FROM logs WHERE action='Signed in' AND created>'9'")[0][0], 0)

    def test_patients_are_not_asked(self):
        c, r = self.password_step("a@t.test")
        self.assertNotIn("two-factor", r.headers["Location"])
        self.assertTrue(self.inside(c))
        self.assertTrue(self.inside(self.a))

    def test_sessions_from_before_the_second_step_are_ended(self):
        self.assertFalse(self.inside(self.doc))
        self.assertFalse(self.inside(self.admin))

    def test_set_up_then_sign_in_with_a_code_once(self):
        c, _ = self.enrol()
        self.assertTrue(self.inside(c))
        self.assertEqual(c.get("/two-factor/qr.png").status_code, 404)
        again, _ = self.password_step()
        page = again.get("/two-factor").get_data(as_text=True)
        self.assertNotIn("qr.png", page)  # the key is never shown again
        used = self.db("SELECT totp_last FROM users WHERE email='doc@t.test'")[0][0]
        self.send_code(again, self.code("doc@t.test"))  # same code as at set-up: refused
        if int(time.time() // 30) == used:
            self.assertFalse(self.inside(again))
        again, _ = self.password_step()
        self.send_code(again, self.code("doc@t.test", 1))
        self.assertTrue(self.inside(again))

    def test_qr_only_during_set_up(self):
        c, _ = self.password_step()
        c.get("/two-factor")
        r = c.get("/two-factor/qr.png")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertEqual(self.app.test_client().get("/two-factor/qr.png").status_code, 404)

    def test_database_alone_does_not_give_the_codes(self):
        self.enrol()
        uid, nonce = self.db("SELECT id, totp_nonce FROM users WHERE email='doc@t.test'")[0]
        secret = twofactor.secret_for(self.app.config["SECRET_KEY"], uid, nonce)
        self.assertNotEqual(secret, twofactor.secret_for("another key", uid, nonce))
        stored = str(self.db("SELECT * FROM users WHERE id=?", uid))
        self.assertNotIn(secret, stored)

    def test_recovery_code_works_once(self):
        _, codes = self.enrol()
        c, _ = self.password_step()
        self.send_code(c, codes[0].upper())
        self.assertTrue(self.inside(c))
        c, _ = self.password_step()
        self.send_code(c, codes[0])
        self.assertFalse(self.inside(c))
        self.assertNotIn(codes[1], str(self.db("SELECT recovery FROM users WHERE email='doc@t.test'")))

    def test_wrong_codes_are_limited(self):
        _, codes = self.enrol()
        c, _ = self.password_step()
        for _ in range(5):
            self.send_code(c, "abcdef")
        self.send_code(c, codes[0])  # even a right one now has to wait
        self.assertFalse(self.inside(c))
        c, _ = self.password_step()  # starting again does not reset the count
        self.send_code(c, codes[0])
        self.assertFalse(self.inside(c))

    def test_changing_the_password_cancels_a_half_finished_sign_in(self):
        _, codes = self.enrol()
        c, _ = self.password_step()
        self.db("UPDATE users SET password='changed' WHERE email='doc@t.test'")
        self.send_code(c, codes[0])
        self.assertFalse(self.inside(c))

    def test_admin_and_command_line_reset(self):
        doctor, codes = self.enrol()
        admin, _ = self.enrol("admin@t.test")
        uid = self.uid("doc@t.test")
        self.assertIn(b"Reset two-factor sign-in", admin.get(f"/admin/users/{uid}").data)
        self.post(admin, f"/admin/users/{uid}", action="reset2fa")
        self.assertFalse(self.inside(doctor))
        self.assertEqual(self.db("SELECT totp_on, recovery FROM users WHERE id=?", uid)[0], (0, ""))
        r = self.app.test_cli_runner().invoke(args=["reset-2fa", "--email", "admin@t.test"])
        self.assertEqual(r.exit_code, 0, r.output)
        self.assertFalse(self.inside(admin))
        c, _ = self.password_step("admin@t.test")
        self.assertIn(b"qr.png", c.get("/two-factor").data)

    def test_own_settings_need_password_and_code(self):
        c, codes = self.enrol()
        self.post(c, "/account/two-factor", action="move", current="wrong", code=codes[0])
        self.assertTrue(self.inside(c))
        self.post(c, "/account/two-factor", action="move", current=PW, code="000000x")
        self.assertTrue(self.inside(c))
        page = self.post(c, "/account/two-factor", action="codes", current=PW, code=codes[0]).get_data(as_text=True)
        fresh = re.findall(r"<code>([a-z0-9]{5}-[a-z0-9]{5})</code>", page)
        self.assertEqual(len(fresh), 8)
        self.assertNotIn(codes[1], fresh)
        self.post(c, "/account/two-factor", action="move", current=PW, code=fresh[0])
        self.assertFalse(self.inside(c))
        self.assertEqual(self.db("SELECT totp_on FROM users WHERE email='doc@t.test'")[0][0], 0)


class MailTest(Base):
    def setUp(self):
        super().setUp()
        self.box = self.app.extensions["outbox"]
        self.mails, self.texts = [], []
        self.box.send_mail = lambda to, subject, body: self.mails.append((to, subject, body))
        self.box.send_sms = lambda number, text: self.texts.append((number, text))

    def email_on(self):
        self.box.save("mail.env", {"PORTAL_SMTP_HOST": "mail.test", "PORTAL_SMTP_USER": "c@t.test",
                                   "PORTAL_SMTP_PASSWORD": "x"})

    def ask(self, email="a@t.test"):
        c = self.app.test_client()
        r = self.post(c, "/forgot", email=email)
        return c, r

    def link(self):
        return re.search(r"/reset/[\w-]+", self.mails[-1][2]).group()

    def test_without_email_set_up_it_says_who_to_ask(self):
        c = self.app.test_client()
        self.assertIn(b"Ask the clinic administrator", c.get("/forgot").data)
        self.post(c, "/forgot", email="a@t.test")
        self.assertEqual((self.mails, self.db("SELECT COUNT(*) FROM reset_tokens")[0][0]), ([], 0))

    def test_link_resets_the_password_once(self):
        self.email_on()
        self.ask()
        self.assertEqual(self.mails[0][0], "a@t.test")
        path = self.link()
        self.assertNotIn(path.split("/")[-1], str(self.db("SELECT * FROM reset_tokens")))
        c = self.app.test_client()
        self.assertEqual(c.get(path).status_code, 200)
        self.post(c, path, new="short", again="short")
        self.post(c, path, new=NEW, again=NEW + "x")
        self.assertTrue(self.inside(self.a))
        r = self.post(c, path, new=NEW, again=NEW)
        self.assertIn("/login", r.headers["Location"])
        self.assertFalse(self.inside(self.a))  # every device is signed out
        self.assertEqual(self.post(self.app.test_client(), "/login", email="a@t.test", password=NEW).status_code, 302)
        self.assertIn("/forgot", c.get(path).headers["Location"])  # used up
        self.assertIn("was changed", self.mails[-1][1])

    def test_unknown_and_known_addresses_get_the_same_answer(self):
        self.email_on()
        pages = [self.flashed(c, "/forgot") for c, _ in (self.ask("a@t.test"), self.ask("nobody@t.test"))]
        for page in pages:
            self.assertIn("If that email has an account", page)
        self.assertEqual(len(self.mails), 1)

    def test_links_expire_and_are_replaced(self):
        self.email_on()
        self.ask()
        first = self.link()
        self.ask()
        second = self.link()
        self.assertIn("/forgot", self.app.test_client().get(first).headers["Location"])
        self.db("UPDATE reset_tokens SET created='2000-01-01 00:00:00'")
        self.assertIn("/forgot", self.app.test_client().get(second).headers["Location"])

    def test_a_link_dies_when_the_account_changes(self):
        self.email_on()
        uid = self.uid("a@t.test")
        for change in ({"action": "password", "password": NEW}, {"action": "toggle"}):
            self.db("UPDATE users SET active=1 WHERE id=?", uid)
            self.db("DELETE FROM reset_tokens")
            self.db("INSERT INTO reset_tokens VALUES('h',?, '2999-01-01 00:00:00')", uid)
            self.post(self.admin, f"/admin/users/{uid}", **change)
            self.assertEqual(self.db("SELECT COUNT(*) FROM reset_tokens")[0][0], 0, change)

    def test_requests_are_limited(self):
        self.email_on()
        for _ in range(6):
            self.ask()
        self.assertEqual(len(self.mails), 3)

    def test_alerts_are_opt_in_and_say_nothing_private(self):
        self.email_on()
        self.box.save("sms.env", {"PORTAL_SMS_KEY": "k"})
        self.post(self.a, "/labs", test_type="Blood test", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.doc, "/records/lab/1/status", stage="completed", note="Positive for dengue")
        self.assertEqual((self.mails, self.texts), ([], []))
        self.post(self.a, "/account", action="alerts", sms_alerts="1")  # no number yet
        self.assertEqual(self.db("SELECT sms_alerts FROM users WHERE email='a@t.test'")[0][0], 0)
        self.db("UPDATE users SET phone='0917 123 4567' WHERE email='a@t.test'")
        self.post(self.a, "/account", action="alerts", sms_alerts="1", email_alerts="1")
        for note in ("Positive for dengue", "Again"):
            self.post(self.doc, "/records/lab/1/status", stage="wrong", note=note)
            self.post(self.doc, "/records/lab/1/status", stage="completed", note=note)
        self.assertEqual([m[0] for m in self.mails], ["a@t.test"])  # not one for every change
        self.assertEqual([t[0] for t in self.texts], ["09171234567"])
        sent = self.mails[0][1] + self.mails[0][2] + self.texts[0][1]
        for private in ("dengue", "Laboratory", "Blood", "a@t.test", "completed"):
            self.assertNotIn(private, sent)
        self.assertLessEqual(len(self.texts[0][1]), 160)

    def test_a_mail_failure_does_not_break_the_page(self):
        self.email_on()
        self.box.send_mail = mock.Mock(side_effect=OSError("no network"))
        self.assertEqual(self.ask()[1].status_code, 302)

    def test_mobile_numbers(self):
        for typed in ("09171234567", "+63 917 123 4567", "639171234567", "0917-123-4567"):
            self.assertEqual(outbox.mobile(typed), "09171234567", typed)
        for typed in ("", "12345", "0287123456", "0917123456789", "09171234567,09180000000"):
            self.assertEqual(outbox.mobile(typed), "", typed)

    def test_mail_password_is_never_sent_without_encryption(self):
        box = outbox.Outbox(self.tmp.name, testing=True)
        box.save("mail.env", {"PORTAL_SMTP_HOST": "mail.test", "PORTAL_SMTP_PORT": "587",
                              "PORTAL_SMTP_USER": "c@t.test", "PORTAL_SMTP_PASSWORD": "x"})
        with mock.patch("smtplib.SMTP") as smtp:
            server = smtp.return_value
            server.__enter__.return_value = server
            server.starttls.side_effect = RuntimeError("no TLS offered")
            with self.assertRaises(RuntimeError):
                box.send_mail("a@t.test", "s", "b")
            server.login.assert_not_called()


class RecordsTest(Base):
    CSV = "id_number,last_name,role,birthdate\n2026-100,Dela Cruz,student,2005-03-31\n2026-200,Peña,,\na,Santos,,\n"

    def load(self, text=None):
        return self.post(self.admin, "/admin/records", action="import",
                         file=(io.BytesIO((text or self.CSV).encode()), "list.csv"))

    def join(self, idno, name, birthdate="2005-03-31", email="n@t.test", role="student"):
        c = self.app.test_client()
        self.post(c, "/register", name=name, id_number=idno, email=email, role=role, course=COURSE,
                  password=NEW, consent="1", birthdate=birthdate)
        return bool(self.db("SELECT 1 FROM users WHERE email=?", email))

    def test_only_matching_people_can_register(self):
        self.load()
        self.assertIn(b"Birth date", self.app.test_client().get("/register").data)
        self.assertFalse(self.join("2026-999", "Maria Dela Cruz"))
        self.assertFalse(self.join("2026-100", "Maria Santos"))
        self.assertFalse(self.join("2026-100", "Maria Dela Cruz", birthdate="2005-04-01"))
        self.assertFalse(self.join("2026-100", "Maria Dela Cruz", birthdate=""))
        self.assertFalse(self.join("2026-100", "Maria Dela Cruz", role="instructor"))
        self.assertTrue(self.join("2026-100", "Maria Dela Cruz"))
        self.assertEqual(self.db("SELECT verified, birthdate FROM users WHERE email='n@t.test'")[0], (1, "2005-03-31"))
        self.assertTrue(self.join("2026-200", "Juan Pena Jr.", email="p@t.test"))

    def test_guessing_is_limited(self):
        self.load()
        for _ in range(10):
            self.join("2026-100", "Wrong Person")
        self.assertFalse(self.join("2026-100", "Maria Dela Cruz"))

    def test_without_a_list_registration_is_as_before(self):
        self.assertTrue(self.join("anything", "Any Name"))
        self.assertNotIn(b"Birth date", self.app.test_client().get("/register").data)

    def test_verified_name_is_locked_and_existing_accounts_are_marked(self):
        self.load()
        self.assertEqual(self.db("SELECT verified FROM users WHERE email='a@t.test'")[0][0], 0)  # name is just "a"
        self.assertTrue(self.join("2026-100", "Maria Dela Cruz"))
        c = self.app.test_client()
        self.post(c, "/login", email="n@t.test", password=NEW)
        self.post(c, "/account", action="profile", name="Dr. Someone Else", email="n@t.test")
        self.assertEqual(self.db("SELECT name FROM users WHERE email='n@t.test'")[0][0], "Maria Dela Cruz")
        page = self.admin.get("/admin/records").get_data(as_text=True)
        self.assertIn("3 records loaded", page)
        self.assertIn("ID not matched", self.admin.get(f"/admin/users/{self.uid('b@t.test')}").get_data(as_text=True))
        self.post(self.admin, "/admin/records", action="clear")  # no tick
        self.assertEqual(self.db("SELECT COUNT(*) FROM school_records")[0][0], 3)
        self.post(self.admin, "/admin/records", action="clear", sure="1")
        self.assertEqual(self.db("SELECT COUNT(*) FROM school_records")[0][0], 0)
        self.assertEqual(self.db("SELECT verified FROM users WHERE email='n@t.test'")[0][0], 0)

    def test_bad_files_keep_the_old_list(self):
        self.load()
        for bad in ("name\nx\n", "id_number,last_name\n", "id_number,last_name\n1,\n",
                    "id_number,last_name\n1,A\n1,B\n", "id_number,last_name,birthdate\n1,A,31/03/2005\n",
                    "id_number,last_name,role\n1,A,doctor\n"):
            self.load(bad)
            self.assertEqual(self.db("SELECT COUNT(*) FROM school_records")[0][0], 3, bad)

    def test_a_large_list(self):
        self.load("id_number,last_name\n" + "".join(f"{n},Name{n}\n" for n in range(1700)))
        self.assertEqual(self.db("SELECT COUNT(*) FROM school_records")[0][0], 1700)

    def test_only_the_admin(self):
        for who in (self.a, self.doc, self.nurse):
            self.assertEqual(who.get("/admin/records").status_code, 403)
            self.assertEqual(self.post(who, "/admin/records", action="clear", sure="1").status_code, 403)

    def test_name_matching(self):
        record = {"last_name": "Dela Cruz", "role": "", "birthdate": ""}
        for name in ("Maria Dela Cruz", "maria  DELA-CRUZ", "Dela Cruz, Maria", "Jose Dela Cruz III"):
            self.assertTrue(records.fits(record, name, "student"), name)
        for name in ("Dela Cruz", "Cruz Maria", "Maria Cruz", "Maria Dela Cruz Santos", ""):
            self.assertFalse(records.fits(record, name, "student"), name)


def pdf(extra=b""):
    return b"%PDF-1.7\n1 0 obj << /Type /Catalog " + extra + b" >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF"


class FileCheckTest(Base):
    def send(self, data, name="r.pdf"):
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(data), name))
        return len(self.db("SELECT 1 FROM labs"))

    def stored(self):
        return os.listdir(os.path.join(self.tmp.name, "uploads"))

    def test_pdfs_with_active_content_are_refused(self):
        packed = zlib.compress(b"<< /S /JavaScript /JS (app.alert(1)) >>")
        for bad in (pdf(b"/OpenAction << /S /JavaScript /JS (x) >>"), pdf(b"/S /J#61vaScript"),
                    pdf(b"/A << /S /Launch >>"), pdf(b"/Names << /EmbeddedFiles 2 0 R >>"), pdf(b"/Encrypt 9 0 R"),
                    pdf() + b"\n2 0 obj << /Type /ObjStm /Filter /FlateDecode >> stream\n" + packed + b"\nendstream"):
            self.assertEqual(self.send(bad), 0, bad[:80])
        self.assertEqual(self.stored(), [])

    def test_awkward_pdfs_are_checked_quickly(self):
        tiny = b"stream\n" + zlib.compress(b"a") + b"\n"
        started = time.time()
        self.assertIn("too large", virusscan.pdf_problem(b"%PDF-1.7\n" + tiny * 150_000))
        virusscan.pdf_problem(b"%PDF-1.7\n" + b"stream\n" * 400_000)
        self.assertLess(time.time() - started, 20)
        hidden = zlib.compress(os.urandom(50_000) + b" /JavaScript ")  # longer than one step of unpacking
        self.assertIn("script", virusscan.pdf_problem(b"%PDF-1.7\nstream\n" + hidden + b"\nendstream"))

    def test_ordinary_pdfs_are_accepted(self):
        from reportlab.pdfgen import canvas
        out = io.BytesIO()
        c = canvas.Canvas(out)
        c.drawString(72, 720, "Complete blood count. JavaScript is only a word here.")
        c.save()
        self.assertEqual(virusscan.pdf_problem(out.getvalue()), "")
        self.assertEqual(self.send(out.getvalue()), 1)

    def scanner(self, exit_code):
        return mock.patch.object(virusscan, "scanners", lambda: [
            ("TestScan", [sys.executable, "-c", f"import sys; sys.exit({exit_code})"], virusscan.clam_answer)])

    def test_antivirus_answers_are_obeyed(self):
        with self.scanner(1):
            self.assertEqual(self.send(png().read(), "p.png"), 0)
            self.assertEqual(self.stored(), [])
        with self.scanner(0):
            self.assertEqual(self.send(pdf()), 1)

    def test_a_missing_or_broken_antivirus(self):
        with self.scanner(2):  # could not scan
            self.assertEqual(self.send(pdf()), 1)
            with mock.patch.dict(os.environ, {"PORTAL_SCANNER": "require"}):
                self.assertEqual(self.send(pdf()), 1)

    def test_defender_answers(self):
        self.assertEqual(virusscan.defender_answer(0, "found no threats."), "clean")
        self.assertEqual(virusscan.defender_answer(2, "Scanning x found 1 threats."), "infected")
        self.assertEqual(virusscan.defender_answer(2, "CmdTool: Failed with hr = 0x80508023"), "failed")


class PhoneAppTest(Base):
    def test_manifest_and_icons(self):
        c = self.app.test_client()
        r = c.get("/manifest.webmanifest")
        self.assertEqual((r.status_code, r.mimetype), (200, "application/manifest+json"))
        m = json.loads(r.data)
        self.assertEqual((m["start_url"], m["display"]), ("/", "standalone"))
        for icon in m["icons"]:
            with Image.open(io.BytesIO(c.get(icon["src"]).data)) as im:
                self.assertEqual("%dx%d" % im.size, icon["sizes"])
        self.assertIn(b'rel="manifest"', c.get("/login").data)

    def test_the_phone_never_keeps_private_pages(self):
        c = self.app.test_client()
        r = c.get("/sw.js")
        self.assertEqual((r.status_code, r.mimetype), (200, "text/javascript"))
        script = r.get_data(as_text=True)
        self.assertEqual(re.findall(r'"(/[^"]*)"', script.split("const KEEP")[1].split("\n")[0]),
                         ["/static/offline.html", "/static/style.css", "/static/logo.png"])
        self.assertNotIn(".put(", script)
        for path in ("/static/offline.html", "/static/style.css", "/static/logo.png"):
            self.assertEqual(c.get(path).status_code, 200)


class ManyRowsTest(unittest.TestCase):
    def test_several_rows_at_once_for_postgresql(self):
        sql, new_id = database.translate("INSERT INTO school_records(a,b) VALUES (?,?),(?,?)")
        self.assertEqual((sql, new_id), ("INSERT INTO school_records(a,b) VALUES (%s,%s),(%s,%s)", False))


if __name__ == "__main__":
    unittest.main()


class PrivacyNotice(unittest.TestCase):
    def test_public_page_with_officer_details(self):
        import os
        from app import create_app
        import tempfile
        env = {"PORTAL_DPO_NAME": "Jane Cruz", "PORTAL_DPO_EMAIL": "dpo@example.test", "PORTAL_RETENTION": "Kept five years."}
        with mock.patch.dict(os.environ, env):
            app = create_app({"DATA_DIR": tempfile.mkdtemp(), "TESTING": True})
            page = app.test_client().get("/privacy")
        text = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        for word in ("Data Privacy Act", "Jane Cruz", "dpo@example.test", "Kept five years.", "National Privacy Commission"):
            self.assertIn(word, text)

    def test_linked_from_register_and_footer(self):
        import tempfile
        from app import create_app
        c = create_app({"DATA_DIR": tempfile.mkdtemp(), "TESTING": True}).test_client()
        self.assertIn("/privacy", c.get("/register").get_data(as_text=True))
        self.assertIn("/privacy", c.get("/").get_data(as_text=True))
