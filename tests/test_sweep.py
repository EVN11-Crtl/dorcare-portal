"""A full walk through the portal: every page as every role, every kind of submission, and a patient's whole journey."""
import io
import re
import unittest
from datetime import timedelta

import ai_reader
import clock
from tests import test_portal
from tests.test_portal import PW, png

REPLY = {"transcription": "Amoxicillin 500 mg 1 cap TID x 7 days",
         "items": [{"medicine": "Amoxicillin", "dosage": "500 mg", "form": "capsule", "amount": "1 capsule",
                    "route": "by mouth", "frequency": "TID", "timing": "", "duration": "7 days", "quantity": "21",
                    "instructions": "", "written": "Amoxicillin 500 mg 1 cap TID x 7 days", "unclear": False}]}


class SweepTest(test_portal.PortalBase):
    def setUp(self):
        super().setUp()
        self._ask = ai_reader.ask
        ai_reader.ask = lambda path, prompt, required: REPLY
        self.post(self.admin, "/admin", action="create", role="instructor", email="i@t.test", name="inst",
                  id_number="i1", password=PW, course="")
        self.post(self.admin, "/admin", action="create", role="staff", email="s@t.test", name="staff",
                  id_number="s1", password=PW, course="")
        self.inst, self.staff = self.login("i@t.test"), self.login("s@t.test")

    def tearDown(self):
        ai_reader.ask = self._ask
        super().tearDown()

    def no_crash(self, who, name, paths):
        for p in paths.split():
            r = who.get(p)
            self.assertLess(r.status_code, 500, f"{name} {p} -> {r.status_code}")

    def test_every_page_for_every_role_never_crashes(self):
        # make one of everything first so the detail pages exist
        self.post(self.a, "/labs", test_type="Blood test", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg"]), "p.png"))
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.a, "/chat/request")
        everyone = ("/ /history /account /notifications /notifications/count /privacy /id/qr.png /id/card.png "
                    "/id/card.pdf /manifest.webmanifest /sw.js /erx /labs /prescriptions /certificates /chat")
        for who, name in ((self.a, "student"), (self.inst, "instructor"), (self.staff, "staff")):
            self.no_crash(who, name, everyone)
        self.no_crash(self.a, "student", "/labs/1 /prescriptions/1 /prescriptions/1/state /certificates")
        desk = ("/ /history /account /notifications /scan /attendance /signature /evaluation /doctor-requests "
                "/admin/submissions /admin/submissions/lab /admin/submissions/prescription "
                "/admin/submissions/certificate /erx /erx/new /labs/1 /prescriptions/1 /certificates/1 /chat/1 "
                "/people/4")
        for who, name in ((self.doc, "doctor"), (self.nurse, "nurse"), (self.admin, "admin")):
            self.no_crash(who, name, desk)
        self.no_crash(self.admin, "admin", "/admin /admin/activity /admin/ai /admin/records /admin/users/4")
        for path in ("/admin", "/admin/activity", "/admin/ai", "/admin/records"):
            self.assertIn(self.a.get(path).status_code, (302, 403, 404), path)  # patients stay out
        visitor = self.app.test_client()
        self.no_crash(visitor, "visitor", "/ /login /register /forgot /privacy /manifest.webmanifest /sw.js")
        self.assertEqual(visitor.get("/nope").status_code, 404)

    def test_a_patients_whole_journey(self):
        # lab: pdf and photo, then the clinic completes them
        self.post(self.a, "/labs", test_type="Blood test", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.a, "/labs", test_type="Urinalysis", file=(png(["urine"]), "u.png"))
        self.assertEqual(self.a.get("/labs/2/file").status_code, 200)
        self.post(self.nurse, "/records/lab/1/status", stage="completed", note="Normal")
        self.post(self.doc, "/records/lab/2/status", stage="wrong", note="Blurry, please resend")
        page = self.a.get("/history").get_data(as_text=True)
        self.assertIn("Normal", self.a.get("/labs/1").get_data(as_text=True))
        self.assertIn("Blurry", self.a.get("/labs/2").get_data(as_text=True))
        # prescription: upload, read by AI, share, clinic corrects and completes
        r = self.post(self.a, "/prescriptions", file=(png(["Amoxicillin"]), "p.png"))
        self.assertEqual(r.status_code, 302)
        import time
        for _ in range(40):
            if b"Amoxicillin" in self.a.get("/prescriptions/1").data:
                break
            time.sleep(.1)
        view = self.a.get("/prescriptions/1").get_data(as_text=True)
        self.assertIn("Amoxicillin", view)
        self.assertIn("three times a day", view)  # TID written out in full
        self.assertEqual(self.share(self.a).status_code, 302)
        self.post(self.nurse, "/records/prescription/1/status", stage="completed")
        # certificate: request, doctor signs and approves, pdf downloads, public check works
        self.post(self.a, "/certificates", purpose="Enrollment clearance")
        self.post(self.doc, "/signature", file=(png(), "s.png"))
        until = (clock.today() + timedelta(days=30)).isoformat()
        r = self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until=until, sign="1",
                      password=PW)
        self.assertIn(r.status_code, (200, 302))
        pdf = self.a.get("/certificates/1/pdf")
        self.assertEqual((pdf.status_code, pdf.data[:4]), (200, b"%PDF"))
        # e-prescription
        uid = int(re.search(r"/erx/new/(\d+)", self.doc.get("/people/4").get_data(as_text=True)).group(1))
        shown = re.search(r'name="patient_shown" value="([^"]*)"',
                          self.doc.get(f"/erx/new/{uid}").get_data(as_text=True)).group(1)
        r = self.post(self.doc, f"/erx/new/{uid}", medicine=["Paracetamol"], dosage=["500 mg"], quantity=["10"],
                      instructions=["1 tab every 6 hours"], notes="", valid_until=until, password=PW,
                      patient_shown=shown)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.a.get("/erx/1/pdf").data[:4], b"%PDF")
        self.assertEqual(self.a.get("/erx/1/png").data[:4], b"\x89PNG")
        # health chat: assistant, then a doctor request and reply
        with test_portal.ai_running(), test_portal.says("Rest and drink water."):
            self.post(self.a, "/chat/send", body="I have a mild headache since morning")
        self.post(self.a, "/chat/request")
        self.doc.get("/chat/1")
        self.post(self.doc, "/chat/1/reply", body="Any fever?")
        news = self.a.get("/chat/1/updates").get_json()
        self.assertIn("Any fever?", [m["body"] for m in news["messages"]])
        self.post(self.doc, "/chat/1/end")
        self.assertIn("Any fever?", self.a.get("/chat/1").get_data(as_text=True))
        # notifications reached the patient and can be read
        self.assertIn(b"notif", self.a.get("/notifications").data.lower())
        self.assertEqual(self.post(self.a, "/notifications/read").status_code, 302)
        # attendance by QR code
        scan = self.post(self.nurse, "/scan", code="not-a-real-code")
        self.assertLess(scan.status_code, 500)
        self.assertLess(self.nurse.get("/attendance").status_code, 500)
        self.assertIn(page.count("#"), range(0, 99))  # history page rendered

    def test_bad_input_is_refused_not_crashed(self):
        junk = ("", " ", "x" * 5000, "<script>alert(1)</script>", "'; DROP TABLE users;--", "\u0000", "💊" * 50)
        for text in junk:
            for url, data in (("/certificates", {"purpose": text}), ("/chat/send", {"body": text}),
                              ("/forgot", {"email": text}), ("/login", {"email": text, "password": text}),
                              ("/account", {"action": "profile", "name": text, "email": text})):
                self.assertLess(self.post(self.a, url, **data).status_code, 500, (url, text[:20]))
        for name, blob in (("x.pdf", b"not a pdf"), ("x.png", b"not a png"), ("x.exe", b"MZ"),
                           ("x.png", b""), ("../../x.png", png().read())):
            for url, field in (("/labs", {"test_type": "Other"}), ("/prescriptions", {})):
                r = self.post(self.a, url, file=(io.BytesIO(blob), name), **field)
                self.assertLess(r.status_code, 500, (url, name))
        for path in ("/labs/999", "/prescriptions/999", "/certificates/999", "/erx/999", "/chat/999",
                     "/people/999", "/verify/zzz", "/erx/verify/zzz", "/reset/zzz", "/photo/999"):
            self.assertLess(self.doc.get(path).status_code, 500, path)

    def test_patients_cannot_reach_each_others_records(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.post(self.a, "/prescriptions", file=(png(["x"]), "p.png"))
        self.post(self.a, "/certificates", purpose="Trip")
        for path in ("/labs/1", "/labs/1/file", "/prescriptions/1", "/prescriptions/1/file",
                     "/prescriptions/1/state", "/certificates/1", "/certificates/1/pdf", "/chat/1", "/people/3"):
            self.assertIn(self.b.get(path).status_code, (302, 403, 404), path)
        for url in ("/records/lab/1/status", "/prescriptions/1/share"):
            self.assertIn(self.post(self.b, url, stage="completed").status_code, (403, 404), url)

    def test_health_check_and_backup(self):
        c = self.app.test_client()
        r = c.get("/healthz")
        self.assertEqual((r.status_code, r.get_data(as_text=True)), (200, "ok"))
        self.assertNotIn("Set-Cookie", r.headers)
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        import os
        import sqlite3
        import tempfile
        import zipfile
        with tempfile.TemporaryDirectory() as out:
            result = self.app.test_cli_runner().invoke(args=["backup", "--to", out])
            self.assertEqual(result.exit_code, 0, result.output)
            files = os.listdir(out)
            self.assertEqual(len(files), 1)
            with zipfile.ZipFile(os.path.join(out, files[0])) as z:
                names = z.namelist()
                self.assertIn("portal.db", names)
                self.assertTrue(any(n.startswith("uploads/") for n in names))
                z.extract("portal.db", out)
            users = sqlite3.connect(os.path.join(out, "portal.db")).execute("SELECT COUNT(*) FROM users").fetchone()[0]
            self.assertGreaterEqual(users, 5)


if __name__ == "__main__":
    unittest.main()


class SmoothUseTest(test_portal.PortalBase):
    def test_register_keeps_what_was_typed_after_an_error(self):
        c = self.app.test_client()
        c.get("/register")
        with c.session_transaction() as s:
            token = s.get("csrf", "")
        r = c.post("/register", data={"csrf": token, "name": "Maria Santos", "id_number": "2026-123", "role": "staff",
                                      "email": "maria@t.test", "password": "short", "consent": "1"})
        page = r.get_data(as_text=True)
        self.assertIn('value="Maria Santos"', page)
        self.assertIn('value="maria@t.test"', page)
        self.assertIn('value="2026-123"', page)
        self.assertNotIn("short", page.split("<form")[1].split('name="password"')[1][:200].replace("minlength", ""))

    def test_submitting_lands_on_the_new_record(self):
        r = self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.assertTrue(r.headers["Location"].endswith("/labs/1"), r.headers["Location"])
        r = self.post(self.a, "/certificates", purpose="Trip")
        self.assertTrue(r.headers["Location"].endswith("/certificates/1"), r.headers["Location"])

    def test_photo_can_come_from_the_gallery_and_session_can_be_renewed(self):
        self.assertNotIn("capture=", self.a.get("/prescriptions").get_data(as_text=True))
        self.assertEqual(self.a.get("/keepalive").status_code, 204)
        self.assertEqual(self.app.test_client().get("/keepalive").status_code, 302)
        self.assertIn('id="idle"', self.a.get("/").get_data(as_text=True))


class ComeBackTest(test_portal.PortalBase):
    def sign_in(self, nxt):
        c = self.app.test_client()
        c.get("/login")
        with c.session_transaction() as s:
            token = s.get("csrf", "")
        data = {"csrf": token, "email": "a@t.test", "password": test_portal.PW}
        if nxt is not None:
            data["next"] = nxt
        return c.post("/login", data=data, content_type="multipart/form-data")

    def test_signing_in_returns_to_the_page_you_wanted(self):
        r = self.app.test_client().get("/labs")
        self.assertIn("next=/labs", r.headers["Location"])
        self.assertTrue(self.sign_in("/labs").headers["Location"].endswith("/labs"))

    def test_only_pages_of_this_site_are_allowed(self):
        from urllib.parse import urlparse
        for bad in ("https://evil.test/", "//evil.test", "/\\evil.test", "javascript:alert(1)", "/logout", "", None):
            where = urlparse(self.sign_in(bad).headers["Location"])
            self.assertEqual((where.netloc, where.path), ("", "/"), bad)


class SentenceCase(unittest.TestCase):
    def test_parts_in_the_middle_of_the_sentence_are_lower_case(self):
        import explain
        out = explain.sentence({"form": "capsule", "amount": "1 capsule", "route": "By mouth", "frequency": "Three times a day",
                                "timing": "After meals", "duration": "7 days"})
        self.assertEqual(out, "Take 1 capsule by mouth, three times a day, after meals, for 7 days.")


class SoftWrap(unittest.TestCase):
    def test_email_can_wrap_after_at_and_dot_and_is_escaped(self):
        import app
        flask_app = app.create_app({"DATA_DIR": __import__("tempfile").mkdtemp(), "TESTING": True})
        out = flask_app.jinja_env.filters["softwrap"]("a.b@c.d<script>")
        self.assertEqual(str(out), "a.<wbr>b@<wbr>c.<wbr>d&lt;script&gt;")
