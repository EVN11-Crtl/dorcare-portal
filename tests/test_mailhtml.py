import tempfile
import unittest
from unittest import mock

import mailhtml
import outbox


class Look(unittest.TestCase):
    BODY = ("Someone asked to reset the password of your account.\n\nOpen this link within 30 minutes:\n"
            "https://x.test/reset/abc\n\nIf it was not you, do nothing.\n")

    def test_button_and_text(self):
        html = mailhtml.render("Reset your password", self.BODY)
        self.assertIn('href="https://x.test/reset/abc"', html)
        self.assertIn("Reset password</a>", html)
        self.assertIn("within 30 minutes.", html)
        self.assertLess(html.index("Reset password</a>"), html.index("If it was not you"))

    def test_text_is_escaped(self):
        self.assertNotIn("<script>", mailhtml.render("<script>", "a <b>x</b>"))

    def test_message_has_both_versions_and_the_seal(self):
        box = outbox.Outbox("/tmp", testing=True)
        sent = []

        class Server:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def starttls(self, **k): pass
            def login(self, *a): pass
            def send_message(self, m): sent.append(m)

        env = {"PORTAL_SMTP_HOST": "h", "PORTAL_SMTP_USER": "u@t.test", "PORTAL_SMTP_PASSWORD": "p"}
        with mock.patch.object(box, "settings", return_value=env), mock.patch("smtplib.SMTP", return_value=Server()):
            box.send_mail("a@t.test", "Reset your password", self.BODY)
        message = sent[0]
        self.assertIn("https://x.test/reset/abc", message.get_body(("plain",)).get_content())
        self.assertIn("<table", message.get_body(("html",)).get_content())
        self.assertTrue(any(p.get_content_type() == "image/png" and p["Content-ID"] == "<logo>" for p in message.walk()))


if __name__ == "__main__":
    unittest.main()


class SendByWebTest(unittest.TestCase):

    def test_brevo_api_is_used_and_counts_as_ready(self):
        box = outbox.Outbox(tempfile.mkdtemp(), testing=True)
        env = {"PORTAL_BREVO_KEY": "k", "PORTAL_MAIL_FROM": "clinic@t.test"}
        with mock.patch.object(box, "settings", return_value=env):
            self.assertTrue(box.mail_ready())
            with mock.patch("requests.post") as post, mock.patch("smtplib.SMTP") as smtp:
                box.send_mail("a@t.test", "Reset your password", "Open https://x.test/reset/abc now")
        smtp.assert_not_called()
        args, kw = post.call_args
        self.assertEqual(args[0], outbox.BREVO_URL)
        self.assertEqual(kw["headers"], {"api-key": "k"})
        self.assertEqual(kw["json"]["to"], [{"email": "a@t.test"}])
        self.assertEqual(kw["json"]["sender"]["email"], "clinic@t.test")
        self.assertIn("https://x.test/reset/abc", kw["json"]["textContent"])
        self.assertNotIn("cid:", kw["json"]["htmlContent"])

    def test_key_without_sender_is_not_ready(self):
        box = outbox.Outbox(tempfile.mkdtemp(), testing=True)
        with mock.patch.object(box, "settings", return_value={"PORTAL_BREVO_KEY": "k"}):
            self.assertFalse(box.mail_ready())
