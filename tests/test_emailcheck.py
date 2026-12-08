"""Email check at sign-up."""
import re

from test_features import Base
from test_portal import COURSE, PW

MAIL = {"PORTAL_SMTP_HOST": "mail.test", "PORTAL_SMTP_USER": "c@t.test", "PORTAL_SMTP_PASSWORD": "x"}
NEWPW = "mango river lantern 42"


class EmailCheckTest(Base):
    def setUp(self):
        super().setUp()
        self.box = self.app.extensions["outbox"]
        self.mails = []
        self.box.send_mail = lambda to, subject, body: self.mails.append((to, subject, body))

    def signup(self, email="new@t.test", **extra):
        c = self.app.test_client()
        data = dict(role="student", email=email, name="New Person", id_number="2026-0001", password=PW,
                    course=COURSE, consent="1")
        data.update(extra)
        r = self.post(c, "/register", **data)
        return c, r

    def sign_in_held(self, c, email="new@t.test"):
        self.post(c, "/login", email=email, password=PW)
        c.get("/verify-email")  # the page every held account lands on carries the form token

    def link(self):
        return re.search(r"/verify-email/[\w-]+", self.mails[-1][2]).group()

    def test_without_email_set_up_nobody_is_held_back(self):
        c, r = self.signup()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.mails, [])
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='new@t.test'")[0][0], 1)
        self.post(c, "/login", email="new@t.test", password=PW)
        self.assertEqual(c.get("/").status_code, 200)

    def test_a_new_account_must_open_the_link_first(self):
        self.box.save("mail.env", MAIL)
        c, r = self.signup()
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='new@t.test'")[0][0], 0)
        self.assertEqual(self.mails[0][0], "new@t.test")
        self.assertNotIn(self.link().split("/")[-1], str(self.db("SELECT * FROM email_tokens")))  # only a hash is kept
        self.post(c, "/login", email="new@t.test", password=PW)
        for path in ("/", "/labs", "/prescriptions", "/certificates", "/chat", "/consultations", "/account"):
            r = c.get(path)
            self.assertEqual((r.status_code, r.headers.get("Location", "").endswith("/verify-email")), (302, True), path)
        page = c.get("/verify-email").get_data(as_text=True)
        self.assertIn("Check your email", page)
        self.assertNotIn("Laboratory", page)  # no menu to wander into
        self.assertIn("Send a new link", page)

    def test_the_link_works_once_and_opens_the_portal(self):
        self.box.save("mail.env", MAIL)
        c, _ = self.signup()
        self.post(c, "/login", email="new@t.test", password=PW)
        path = self.link()
        r = c.get(path)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='new@t.test'")[0][0], 1)
        self.assertEqual(c.get("/").status_code, 200)
        r = self.app.test_client().get(path)  # used up
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.db("SELECT COUNT(*) FROM email_tokens")[0][0], 0)

    def test_a_wrong_or_old_link_does_nothing(self):
        self.box.save("mail.env", MAIL)
        self.signup()
        r = self.app.test_client().get("/verify-email/not-a-real-token")
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='new@t.test'")[0][0], 0)
        self.db("UPDATE email_tokens SET created='2020-01-01 00:00:00'")
        self.assertIn("/login", self.app.test_client().get(self.link()).headers["Location"])
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='new@t.test'")[0][0], 0)

    def test_resend_replaces_the_old_link_and_is_limited(self):
        self.box.save("mail.env", MAIL)
        c, _ = self.signup()
        self.sign_in_held(c)
        first = self.link()
        for _ in range(2):
            self.post(c, "/verify-email/resend")
        self.assertEqual(len(self.mails), 3)
        self.assertNotEqual(self.link(), first)
        self.assertIn("/login", self.app.test_client().get(first).headers["Location"])
        self.post(c, "/verify-email/resend")  # the third resend is the last one in an hour
        self.assertEqual(len(self.mails), 4)
        self.post(c, "/verify-email/resend")
        self.assertEqual(len(self.mails), 4)

    def test_a_typo_can_be_corrected(self):
        self.box.save("mail.env", MAIL)
        c, _ = self.signup("typo@t.tset")
        self.sign_in_held(c, "typo@t.tset")
        self.post(c, "/verify-email/change", email="not an email")
        self.post(c, "/verify-email/change", email="a@t.test")  # somebody else's
        self.assertEqual(self.db("SELECT COUNT(*) FROM users WHERE email='typo@t.tset'")[0][0], 1)
        self.post(c, "/verify-email/change", email="right@t.test")
        self.assertEqual(self.mails[-1][0], "right@t.test")
        self.assertEqual(self.db("SELECT COUNT(*) FROM users WHERE email='right@t.test'")[0][0], 1)
        c.get(self.link())
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE email='right@t.test'")[0][0], 1)

    def test_clinic_staff_and_old_accounts_are_never_held(self):
        self.box.save("mail.env", MAIL)
        self.assertEqual(self.db("SELECT MIN(email_ok) FROM users")[0][0], 1)  # made by the administrator
        self.assertEqual(self.a.get("/").status_code, 200)
        self.assertEqual(self.doc.get("/").status_code, 200)

    def test_the_administrator_can_confirm_for_someone(self):
        self.box.save("mail.env", MAIL)
        c, _ = self.signup()
        uid = self.uid("new@t.test")
        self.assertIn("Email not confirmed", self.admin.get(f"/admin/users/{uid}").get_data(as_text=True))
        self.post(self.admin, f"/admin/users/{uid}", action="confirmemail")
        self.assertEqual(self.db("SELECT email_ok FROM users WHERE id=?", uid)[0][0], 1)
        self.post(c, "/login", email="new@t.test", password=PW)
        self.assertEqual(c.get("/").status_code, 200)

    def test_other_signed_in_pages_do_not_leak_to_a_held_account(self):
        self.box.save("mail.env", MAIL)
        c, _ = self.signup()
        self.sign_in_held(c)
        r = self.post(c, "/certificates", purpose="Trip")
        self.assertTrue(r.headers["Location"].endswith("/verify-email"))
        self.assertEqual(self.db("SELECT COUNT(*) FROM certs")[0][0], 0)
        self.assertEqual(c.get("/privacy").status_code, 200)
