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
