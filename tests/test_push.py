"""Device notifications: signing, who gets one, and when a device stops getting them."""
import base64, json, re, sqlite3, os, time, unittest
from unittest import mock

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from test_portal import PW, PortalBase, png
import notify
import push

PHONE = "https://fcm.googleapis.com/fcm/send/phone-1:abc_DEF"
LAPTOP = "https://web.push.apple.com/QGuQ-laptop"


def raw(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class PushTest(PortalBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(push.requests, "post", return_value=mock.Mock(status_code=201))
        self.sent = patcher.start()
        self.addCleanup(patcher.stop)

    def db(self, sql, *args):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        try:
            with con:
                return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def owners(self):
        rows = self.db("SELECT u.email, p.endpoint FROM push_subs p JOIN users u ON u.id=p.user_id")
        return sorted(tuple(r) for r in rows)

    def subscribe(self, c, endpoint=PHONE):
        return c.post("/push/subscribe", data={"endpoint": endpoint, "csrf": self.token(c, "/account")})

    def act(self, c, path):
        return c.post(path, data={"csrf": self.token(c, "/account")})

    def tell(self, *mails):
        """Send an in-app notification, as the rest of the portal does."""
        ids = [self.db("SELECT id FROM users WHERE email=?", m)[0][0] for m in mails]
        with self.app.test_request_context():
            self.app.preprocess_request()
            notify.send(self.app.extensions["push"], ids, "x", url="/history")

    def test_the_card_is_on_the_account_page(self):
        page = self.a.get("/account").get_data(as_text=True)
        self.assertIn('id="push"', page)
        self.assertIn('data-on="0"', page)
        self.assertIn("/static/push.js", page)
        self.assertEqual(self.subscribe(self.a).status_code, 200)
        self.assertIn('data-on="1"', self.a.get("/account").get_data(as_text=True))

    def test_only_real_push_services_are_accepted(self):
        for bad in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://evil.example/x",
                    "https://fcm.googleapis.com.evil.example/x", "https://fcm.googleapis.com@evil.example/x",
                    "https://evil.example\\@fcm.googleapis.com/x", "https://evil.example#.push.apple.com/x",
                    "https://fcm.googleapis.com:8080/x", "https://push.apple.com.evil.example/", "", "x" * 20,
                    "https://fcm.googleapis.com/" + "a" * 1000):
            self.assertEqual(self.subscribe(self.a, bad).status_code, 400, bad)
        self.assertEqual(self.owners(), [])
        for good in (PHONE, LAPTOP, "https://updates.push.services.mozilla.com/wpush/v2/abc",
                     "https://wns2-sg2p.notify.windows.com/w/?token=BQY%2b"):
            self.assertTrue(push.allowed(good), good)

    def test_needs_sign_in_and_the_form_token(self):
        self.assertEqual(self.a.post("/push/subscribe", data={"endpoint": PHONE}).status_code, 400)
        c = self.app.test_client()
        r = c.post("/push/subscribe", data={"endpoint": PHONE, "csrf": self.token(c)})
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.owners(), [])

    def test_sends_an_empty_signed_message_to_the_right_person_only(self):
        self.subscribe(self.a)
        self.tell("a@t.test")
        self.assertEqual(self.sent.call_count, 1)
        args, kwargs = self.sent.call_args
        self.assertEqual((args[0], kwargs["data"], kwargs["allow_redirects"]), (PHONE, b"", False))
        found = re.fullmatch(r"vapid t=([\w-]+)\.([\w-]+)\.([\w-]+), k=([\w-]+)", kwargs["headers"]["Authorization"])
        head, claims, signature, key = found.groups()
        self.assertIn(f'data-key="{key}"', self.a.get("/account").get_data(as_text=True))
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw(key))
        sig = raw(signature)
        public.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")),
                      f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if wrong
        self.assertEqual(json.loads(raw(head)), {"typ": "JWT", "alg": "ES256"})
        claims = json.loads(raw(claims))
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertTrue(time.time() < claims["exp"] <= time.time() + 86400)
        self.assertTrue(claims["sub"].startswith("https://"))
        self.tell("a@t.test")  # again within a minute: not repeated
        self.tell("doc@t.test")  # someone without a device
        self.assertEqual(self.sent.call_count, 1)

    def test_the_key_stays_the_same_after_a_restart(self):
        self.assertEqual(push.Signer("one").public, push.Signer("one").public)
        self.assertNotEqual(push.Signer("one").public, push.Signer("two").public)

    def test_a_real_event_notifies_the_device(self):
        self.subscribe(self.a)
        doctor = self.login("doc@t.test")
        self.subscribe(doctor, LAPTOP)
        self.post(self.a, "/labs", test_type="CBC", file=(png(), "r.png"))
        self.assertEqual([c.args[0] for c in self.sent.call_args_list], [LAPTOP])  # not the sender

    def test_gone_subscriptions_are_removed_and_failures_do_not_break_pages(self):
        self.subscribe(self.a)
        self.sent.return_value = mock.Mock(status_code=410)
        self.tell("a@t.test")
        self.assertEqual(self.owners(), [])
        self.subscribe(self.a)
        self.sent.side_effect = OSError("offline")
        r = self.act(self.a, "/push/test")
        self.assertEqual(r.status_code, 502)
        self.assertEqual(len(self.owners()), 1)

    def test_test_button(self):
        self.assertEqual(self.act(self.a, "/push/test").status_code, 400)
        self.subscribe(self.a)
        r = self.act(self.a, "/push/test")
        self.assertEqual((r.status_code, "Sent" in r.get_json()["message"]), (200, True))

    def test_turning_off_and_signing_out_stop_it(self):
        self.subscribe(self.a)
        self.act(self.a, "/push/unsubscribe")
        self.assertEqual(self.owners(), [])
        self.subscribe(self.a)
        self.post(self.a, "/logout")
        self.assertEqual(self.owners(), [])

    def test_it_stays_after_the_session_ends_but_not_for_the_next_person(self):
        self.subscribe(self.a)
        self.db("DELETE FROM sessions")  # timed out
        self.tell("a@t.test")
        self.assertEqual(self.sent.call_count, 1)
        # someone else signs in on the same browser
        self.a.get("/login")
        self.post(self.a, "/login", email="doc@t.test", password=PW)
        self.assertEqual(self.owners(), [])

    def test_another_person_taking_over_the_device(self):
        self.subscribe(self.a)
        doctor = self.login("doc@t.test")
        self.subscribe(doctor, PHONE)
        self.assertEqual(self.owners(), [("doc@t.test", PHONE)])

    def test_changing_the_password_stops_other_devices_only(self):
        other = self.login("a@t.test")
        self.subscribe(other, LAPTOP)
        self.subscribe(self.a)
        self.post(self.a, "/account", action="password", current=PW, new="mango river lantern 42")
        self.assertEqual(self.owners(), [("a@t.test", PHONE)])

    def test_signing_in_again_keeps_the_device_through_a_password_change(self):
        self.subscribe(self.a)
        self.db("DELETE FROM sessions")
        self.a.get("/login")
        self.post(self.a, "/login", email="a@t.test", password=PW)
        self.post(self.a, "/account", action="password", current=PW, new="mango river lantern 42")
        self.assertEqual(self.owners(), [("a@t.test", PHONE)])

    def test_disabled_accounts_get_nothing(self):
        self.subscribe(self.a)
        self.db("UPDATE users SET active=0 WHERE email='a@t.test'")
        self.tell("a@t.test")
        self.assertEqual(self.sent.call_count, 0)

    def test_at_most_ten_devices(self):
        for n in range(12):
            self.subscribe(self.a, f"{PHONE}-{n}")
            self.a.delete_cookie(push.COOKIE)  # a different browser each time
        self.assertEqual(len(self.owners()), push.MOST_DEVICES)
        self.assertIn(("a@t.test", f"{PHONE}-11"), self.owners())

    def test_the_words_on_the_phone_are_fixed(self):
        script = self.a.get("/sw.js").get_data(as_text=True)
        self.assertIn("showNotification", script)
        self.assertNotIn("event.data", script)


if __name__ == "__main__":
    unittest.main()
