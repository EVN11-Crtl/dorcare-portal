"""The 15-minute sign-in pause, and signing in again after an old session or page."""
import re
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import test_portal
import clock
import security

PW = test_portal.PW


class SignInTest(test_portal.PortalBase):
    def attempt(self, client, password, email="a@t.test"):
        client.get("/login")
        return self.post(client, "/login", email=email, password=password)

    def test_pause_survives_leaving_the_page_and_a_restart_of_the_counters(self):
        c = self.app.test_client()
        for _ in range(5):
            page = self.attempt(c, "wrong password here").get_data(as_text=True)
        self.assertIn("data-countdown", page)
        c.get("/")
        self.assertIn("data-countdown", c.get("/login").get_data(as_text=True))  # still there on return
        self.assertEqual(self.attempt(c, PW).status_code, 429)  # the right password has to wait too
        self.assertEqual(self.attempt(c, PW, "b@t.test").status_code, 429)  # and so does this browser
        other = self.app.test_client()  # cookies cleared: the account is still paused
        self.assertEqual(self.attempt(other, PW).status_code, 429)
        later = clock.now() + timedelta(minutes=16)
        with mock.patch.object(clock, "now", return_value=later), mock.patch.object(security, "time", SimpleNamespace(time=lambda: time.time() + 960)):
            self.assertNotIn("data-countdown", c.get("/login").get_data(as_text=True))
            self.assertEqual(self.attempt(c, PW).status_code, 302)

    def test_signing_out_and_in_again(self):
        c = self.app.test_client()
        for _ in range(3):
            self.assertEqual(self.attempt(c, PW).status_code, 302)
            self.assertEqual(self.post(c, "/logout").status_code, 302)

    def test_an_old_sign_in_page_gives_a_working_form(self):
        c = self.app.test_client()
        r = c.post("/login", data={"csrf": "0" * 32, "email": "a@t.test", "password": PW})
        self.assertEqual(r.status_code, 400)
        token = re.search(r'name="csrf" value="([^"]+)"', r.get_data(as_text=True)).group(1)
        r = c.post("/login", data={"csrf": token, "email": "a@t.test", "password": PW})
        self.assertEqual(r.status_code, 302)


if __name__ == "__main__":
    unittest.main()
