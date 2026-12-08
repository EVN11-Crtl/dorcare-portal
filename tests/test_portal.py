import io, json, os, re, secrets, sqlite3, sys, tempfile, threading, unittest
from unittest import mock
from datetime import timedelta

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_reader
import clock
import explain
import app as app_module
import idcard
import recognition
from app import create_app

# tests must never touch a real database that this computer is connected to
os.environ.pop("PORTAL_DATABASE_URL", None)

PW = "test-password-123"
COURSE = "Bachelor of Science in Information Technology"


def png(lines=("x",)):
    im = Image.new("RGB", (1400, 600), "white")
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=48)
    for i, t in enumerate(lines):
        d.text((60, 60 + i * 100), t, font=font, fill="black")
    out = io.BytesIO()
    im.save(out, "PNG")
    out.seek(0)
    return out


class PortalBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        r = self.app.test_cli_runner().invoke(args=["create-admin", "--email", "admin@t.test",
                                                    "--name", "Admin", "--password", PW])
        self.assertEqual(r.exit_code, 0, r.output)
        self.admin = self.login("admin@t.test")
        for role, mail in (("doctor", "doc@t.test"), ("nurse", "nurse@t.test"),
                           ("student", "a@t.test"), ("student", "b@t.test")):
            self.post(self.admin, "/admin", action="create", role=role, email=mail, name=mail.split("@")[0],
                      id_number=mail.split("@")[0], password=PW, license="TEST-0000", course=COURSE)
        self.doc, self.nurse, self.a, self.b = (self.login(m) for m in
                                                ("doc@t.test", "nurse@t.test", "a@t.test", "b@t.test"))

    def tearDown(self):
        self.tmp.cleanup()

    def token(self, c, url="/login"):
        c.get(url)
        with c.session_transaction() as s:
            return s.get("csrf", "")

    def post(self, c, url, **data):
        data["csrf"] = self.token(c, "/history" if self.signed_in(c) else "/login")
        return c.post(url, data=data, content_type="multipart/form-data")

    def signed_in(self, c):
        with c.session_transaction() as s:
            return "uid" in s

    def login(self, mail):
        c = self.app.test_client()
        self.assertEqual(self.post(c, "/login", email=mail, password=PW).status_code, 302)
        return c

    def share(self, c, rid=1):
        return self.post(c, f"/prescriptions/{rid}/share")


class PortalTest(PortalBase):
    def test_visitors_meet_the_landing_page_before_signing_in(self):
        c = self.app.test_client()
        r = c.get("/")
        page = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        for link in ('href="/login"', 'href="/register"', "/static/landing.css"):
            self.assertIn(link, page)
        self.assertNotIn("Set-Cookie", r.headers)  # just looking leaves nothing behind
        self.assertNotRegex(page, r'\sstyle=|<script(?![^>]*\ssrc=)')  # the security policy would block these
        self.assertNotIn("landing.css", self.a.get("/").get_data(as_text=True))  # signed in: their own home
        self.assertIn("/login", c.get("/history").headers["Location"])

    def test_lab_flow_and_privacy(self):
        self.post(self.a, "/labs", test_type="Blood test", file=(io.BytesIO(b"%PDF-1.4 x"), "r.pdf"))
        self.assertEqual(self.b.get("/labs/1").status_code, 404)
        self.assertEqual(self.b.get("/labs/1/file").status_code, 404)
        self.assertEqual(self.admin.get("/labs/1").status_code, 200)  # admin may view
        self.post(self.nurse, "/records/lab/1/status", stage="pending")
        self.assertNotIn(b"Completed", self.a.get("/labs/1").data)
        self.post(self.doc, "/records/lab/1/status", stage="completed", note="Within normal range")
        page = self.a.get("/labs/1").data
        self.assertIn(b"Within normal range", page)
        self.assertIn(b"Completed", page)

    def test_rejects_bad_file_and_missing_csrf(self):
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(b"<script>"), "x.pdf"))
        self.assertEqual(self.a.get("/labs/1").status_code, 404)
        self.assertEqual(self.a.post("/certificates", data={"purpose": "x"}).status_code, 400)

    def test_public_cannot_register_as_doctor(self):
        c = self.app.test_client()
        self.post(c, "/register", role="doctor", email="evil@t.test", name="E", id_number="9",
                  password=PW, consent="1")
        self.assertNotIn(b"evil@t.test", self.admin.get("/admin").data)

    def test_login_throttle(self):
        c = self.app.test_client()
        codes = [self.post(c, "/login", email="a@t.test", password="wrong").status_code for _ in range(6)]
        self.assertEqual(codes[-1], 429)

    def test_prescription_hidden_until_verified(self):
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg TID", "Paracetamol 500mg q6h PRN"]), "p.png"))
        page = self.a.get("/prescriptions/1").data
        self.assertIn(b"No reading yet", page)
        self.assertNotIn(b"Amoxicillin", page)  # the printed-text draft is for the clinic's editor only
        self.share(self.a)
        self.assertIn(b"Amoxicillin", self.nurse.get("/prescriptions/1").data)
        fields = dict(medicine="Amoxicillin", dosage="500 mg", frequency="three times a day", instructions="")
        self.post(self.nurse, "/prescriptions/1", action="wrong", **fields)  # notes are optional
        self.assertIn(b"ask the clinic what to correct", self.a.get("/prescriptions/1").data)
        self.post(self.nurse, "/prescriptions/1", action="complete", **fields)  # one press, no tick box
        self.assertIn(b"three times a day", self.a.get("/prescriptions/1").data)

    def test_every_status_saves_with_blank_notes(self):
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.post(self.a, "/labs", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/certificates", purpose="Trip")
        self.share(self.a)
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        stage = lambda t: con.execute(f"SELECT stage FROM {t}").fetchone()[0]
        for who, url, table in ((self.doc, "/records/lab/1/status", "labs"), (self.admin, "/records/lab/1/status", "labs"),
                                (self.admin, "/records/prescription/1/status", "prescriptions"),
                                ):
            for want in ("completed", "wrong", "pending"):
                self.post(who, url, stage=want, note="")
                self.assertEqual(stage(table), want, (url, want))
        for action, want in (("wrong", "wrong"), ("pending", "pending"), ("complete", "completed")):
            self.post(self.nurse, "/prescriptions/1", action=action, note="")
            self.assertEqual(stage("prescriptions"), want)
        until = (clock.today() + timedelta(days=3)).isoformat()
        self.post(self.doc, "/signature", file=(png(), "s.png"))
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until=until, sign="1", password=PW)
        self.assertEqual(stage("certs"), "completed")
        self.assertTrue(self.a.get("/certificates/1/pdf").data.startswith(b"%PDF"))
        self.post(self.doc, "/certificates/1", action="revoke", remarks="Issued in error")
        self.assertEqual(stage("certs"), "wrong")
        con.close()

    def test_certificate_error_keeps_typed_remarks(self):
        self.post(self.a, "/certificates", purpose="Trip")
        page = self.post(self.doc, "/certificates/1", action="approve", remarks="Typed once", valid_until="").data
        self.assertIn(b"Typed once", page)
        self.post(self.doc, "/certificates/1", action="reject", remarks="Wrong form")
        self.assertIn(b"Wrong form", self.a.get("/certificates/1").data)

    def test_certificate_sign_verify_revoke_tamper(self):
        self.post(self.a, "/certificates", purpose="Enrollment clearance")
        until = (clock.today() + timedelta(days=30)).isoformat()
        self.post(self.doc, "/signature", file=(png(), "s.png"))
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until=until, sign="1", password="bad")
        self.assertEqual(self.a.get("/certificates/1/pdf").status_code, 404)
        self.post(self.doc, "/certificates/1", action="approve", remarks="line\n" * 60, valid_until=until, sign="1", password=PW)
        self.assertEqual(self.a.get("/certificates/1/pdf").status_code, 404)  # too long for one page
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until=until, sign="1", password=PW)
        pdf = self.a.get("/certificates/1/pdf")
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertEqual(self.b.get("/certificates/1/pdf").status_code, 404)
        link = re.search(rb"/verify/[\w\-]+", self.a.get("/certificates/1").data).group().decode()
        anon = self.app.test_client()
        self.assertIn(b"tag valid", anon.get(link).data)
        self.post(self.doc, "/certificates/1", action="revoke", remarks="Issued in error")
        self.assertIn(b"tag revoked", anon.get(link).data)
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.execute("UPDATE certs SET data=replace(data,'Enrollment','Forged')")
        con.commit(); con.close()
        self.assertEqual(anon.get(link).status_code, 404)

    def test_change_password(self):
        self.post(self.a, "/account", action="password", current=PW, new="another-password-456")
        c = self.app.test_client()
        self.assertEqual(self.post(c, "/login", email="a@t.test", password="another-password-456").status_code, 302)

    def test_pages_and_survey_removed(self):
        for c, urls in ((self.a, "/ /labs /prescriptions /certificates /history /account /id/qr.png /id/card.png"),
                        (self.doc, "/ /labs /prescriptions /certificates /signature /evaluation /scan /attendance /account /admin/submissions/prescription /admin/submissions/lab /admin/submissions/certificate"),
                        (self.admin, "/ /admin /admin/submissions/lab /admin/activity /history /scan /attendance /account /evaluation")):
            for u in urls.split():
                self.assertEqual(c.get(u).status_code, 200, u)
        self.assertEqual(self.a.get("/survey").status_code, 404)


class AdminTest(PortalBase):
    def submit_all(self):
        self.post(self.a, "/labs", test_type="Urinalysis", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg"]), "p.png"))
        self.share(self.a)
        self.post(self.b, "/certificates", purpose="=SUM(1) trip")

    def stage(self, table, rid=1):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        row = con.execute(f"SELECT stage, status FROM {table} WHERE id=?", (rid,)).fetchone()
        con.close()
        return row

    def test_submissions_status_workflow_and_export(self):
        self.submit_all()
        names = {"prescription": b"Prescription Upload #1", "lab": b"Laboratory Result #1", "certificate": b"Medical Certificate #1"}
        for kind, own in names.items():  # one tab per category, nothing mixed in
            rows = self.admin.get(f"/admin/submissions/{kind}").data.split(b"<main")[1]
            self.assertIn(own, rows)
            for other in names.values():
                if other != own:
                    self.assertNotIn(other, rows)
            self.assertIn(b"1 found", rows)
        self.assertIn(b"Urinalysis", self.admin.get("/admin/submissions/lab").data)
        self.assertIn(b"1 found", self.admin.get("/admin/submissions/certificate?q=b").data)
        self.assertIn(b"0 found", self.admin.get("/admin/submissions/lab?q=zzz").data)
        self.assertEqual(self.admin.get("/admin/submissions/other").status_code, 404)
        self.assertTrue(self.admin.get("/admin/submissions").headers["Location"].endswith("/admin/submissions/prescription"))
        self.post(self.admin, "/records/lab/1/status", stage="wrong", note="Page is cut off")
        self.assertEqual(self.stage("labs"), ("wrong", "pending"))
        self.assertIn(b"Page is cut off", self.a.get("/").data)
        self.post(self.admin, "/records/lab/1/status", stage="completed", note="Filed")
        self.assertEqual(self.stage("labs"), ("completed", "pending"))  # closed, not reviewed
        self.assertNotIn(b"not a medical review", self.a.get("/labs/1").data)
        self.post(self.nurse, "/records/lab/1/status", stage="wrong", note="Page is cut off")
        self.post(self.nurse, "/records/lab/1/status", stage="completed", note="Checked")
        self.assertEqual(self.stage("labs"), ("completed", "reviewed"))
        for url, kind in (("/records/prescription/1/status", "prescriptions"),
                          ("/records/certificate/1/status", "certs")):
            self.post(self.doc, url, stage="completed", note="x")  # needs the form or a signature
            self.assertEqual(self.stage(kind)[0], "pending")
        self.assertEqual(self.post(self.a, "/records/lab/1/status", stage="pending").status_code, 403)
        for kind in ("prescription", "certificate"):
            self.post(self.admin, f"/records/{kind}/1/status", stage="wrong", note="Please resend")
        self.assertEqual(self.stage("certs"), ("wrong", "rejected"))
        for kind in ("prescription", "certificate"):
            self.assertIn(b"1 found", self.admin.get(f"/admin/submissions/{kind}?stage=wrong").data)
        listing = self.admin.get("/admin/submissions/prescription").data
        self.assertNotIn(b'type="checkbox"', listing.split(b"<main")[-1])
        self.assertIn(b"Wrong Prescription", listing)
        self.assertNotIn(b"Wrong Prescription", self.admin.get("/admin/submissions/certificate").data.split(b"<main")[1])
        self.assertIn(b"'=SUM(1)", self.admin.get("/admin/submissions/certificate?format=csv").data)
        self.assertNotIn(b"Urinalysis", self.admin.get("/admin/submissions/certificate?format=csv").data)

    def test_edit_tracking_translation_and_visibility(self):
        reading = {"transcription": "Amoxicillin 500 mg", "items": [
            {"medicine": "Amoxicillin", "dosage": "500 mg", "frequency": "twice a day", "unclear": False}]}
        with ai_running(), fake_ai(reading):
            self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.share(self.a)
        self.assertNotIn(b"edited by reviewer", self.nurse.get("/prescriptions/1").data)
        self.assertNotIn(b">None</textarea>", self.nurse.get("/prescriptions/1").data)
        fields = dict(origin="0", medicine="Amoxicillin", dosage="250 mg", frequency="twice a day",
                      instructions="", translation="Inom ug usa", note="Take with food", comment="dose misread")
        self.post(self.nurse, "/prescriptions/1", action="pending", **fields)
        staff = self.nurse.get("/prescriptions/1").data.decode()
        for text in ("edited by reviewer", "500 mg", "250 mg", "Revision history", "AI read:"):
            self.assertIn(text, staff)
        patient = self.a.get("/prescriptions/1").data
        for hidden in (b"500 mg", b"250 mg", b"Inom ug usa", b"dose misread"):
            self.assertNotIn(hidden, patient)
        self.post(self.nurse, "/prescriptions/1", action="complete", **fields)
        patient = self.a.get("/prescriptions/1").data
        for text in (b"250 mg", b"and corrected"):
            self.assertIn(text, patient)
        for gone in (b"Inom ug usa", b"dose misread", b"In plain words", b"Take with food"):  # removed fields are ignored
            self.assertNotIn(gone, patient)
        self.post(self.doc, "/records/prescription/1/status", stage="pending")  # reopen
        patient = self.a.get("/prescriptions/1").data
        self.assertNotIn(b"250 mg", patient)
        self.assertNotIn(b"500 mg", patient)
        self.post(self.nurse, "/prescriptions/1", action="wrong", **fields)
        self.assertEqual(self.stage("prescriptions")[0], "wrong")
        self.assertIn(b"ask the clinic what to correct", self.a.get("/prescriptions/1").data)
        self.assertEqual(self.post(self.admin, "/prescriptions/1", action="pending", **fields).status_code, 403)

    def test_only_staff_reach_admin_pages(self):
        for client, url, code in ((self.a, "/admin/submissions", 403), (self.a, "/admin/activity", 403),
                                  (self.nurse, "/admin/activity", 403), (self.nurse, "/admin", 403),
                                  (self.a, "/admin/users/2", 403)):
            self.assertEqual(client.get(url).status_code, code, url)
        self.assertEqual(self.post(self.a, "/admin/submissions", action="confirm", item="lab:1").status_code, 405)

    def test_activity_log_records_sign_ins(self):
        self.post(self.app.test_client(), "/login", email="a@t.test", password="wrong")
        self.post(self.app.test_client(), "/login", email="ghost@t.test", password="wrong")
        page = self.admin.get("/admin/activity?q=sign").data
        for text in (b"Signed in", b"Failed sign-in", b"unknown email ghost@t.test"):
            self.assertIn(text, page)
        self.assertIn(b"Failed sign-in", self.admin.get("/admin/activity?format=csv").data)

    def test_admin_edits_user_and_resets_password(self):
        self.post(self.admin, "/admin/users/4", action="save", name="Renamed", id_number="Z-1",
                  email="a@t.test", role="admin")  # cannot promote to admin
        self.assertNotIn(b"Renamed", self.admin.get("/admin").data)
        self.post(self.admin, "/admin/users/4", action="save", name="Renamed", id_number="Z-1",
                  email="a@t.test", role="staff")
        self.post(self.admin, "/admin/users/4", action="password", password="reset-password-9")
        c = self.app.test_client()
        self.assertEqual(self.post(c, "/login", email="a@t.test", password="reset-password-9").status_code, 302)
        self.assertIn(b"Renamed", self.admin.get("/admin?q=Z-1").data)
        self.assertEqual(self.admin.get("/admin/users/1").status_code, 404)


def answer(content="", reasoning="", status=200, headers=None, error=""):
    resp = mock.Mock(status_code=status, headers=headers or {})
    resp.json.return_value = ({"choices": [{"message": {"content": content, "reasoning": reasoning}}]}
                              if status == 200 else {"error": {"message": error}})
    return resp


def fake_ai(payload, status=200):
    return mock.patch.object(ai_reader._http, "post", return_value=answer(json.dumps(payload), status=status))


def ai_running(on=True, url=ai_reader.GROQ_URL, model=ai_reader.GROQ_MODEL):
    cfg = {"url": url, "host": url.split("/")[2], "provider": "Groq" if "groq" in url else "OpenRouter",
           "key": "test-key" if on else "", "model": model, "timeout": 5}
    return mock.patch("ai_reader.settings", return_value=cfg)


class AITest(PortalBase):
    RX = {"transcription": "Biogesic 500mg", "items": [
        {"medicine": "Biogesic", "dosage": "500 mg", "frequency": "every 6 hours", "unclear": False},
        {"medicine": "Paracetamol", "dosage": "650 mg", "frequency": "once", "unclear": False},
        {"medicine": "Zzyzx", "dosage": "9 g", "unclear": True}]}

    def upload(self):
        return self.post(self.a, "/prescriptions", file=(png(), "p.png"))

    def test_ai_reading_is_shown_at_once_and_labelled(self):
        with ai_running(), fake_ai(self.RX) as post:
            self.upload()
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")
        sent = post.call_args.kwargs["json"]
        self.assertTrue(sent["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("a@t.test", json.dumps(sent))
        page = self.a.get("/prescriptions/1").data
        for text in (b"every 6 hours", b"650 mg", b"Not yet checked", b"Possible double dose", b"How to take it",
                     b"could not be read", b"Please share this with the clinic"):
            self.assertIn(text, page)  # what was read is shown at once, clearly labelled
        self.assertNotIn(b"Zzyzx", page)  # what could not be read is not shown as a guess
        self.assertNotIn(b"9 g", page)
        self.share(self.a)
        self.assertIn(b"Possible double dose", self.nurse.get("/prescriptions/1").data)
        self.assertIn(b"Zzyzx", self.nurse.get("/prescriptions/1").data)  # the clinic still sees the guess to correct it
        self.assertIn(b"650 mg", self.admin.get("/prescriptions/1").data)

    def test_when_too_many_are_unclear_nothing_is_shown_and_the_clinic_is_asked(self):
        bad = {"transcription": "x", "items": [
            {"medicine": "Aaa", "dosage": "1 g", "unclear": True}, {"medicine": "", "unclear": True},
            {"medicine": "Bbb", "dosage": "2 g", "unclear": True}, {"medicine": "Biogesic", "dosage": "500 mg", "unclear": False}]}
        with ai_running(), fake_ai(bad):
            self.upload()
        page = self.a.get("/prescriptions/1").data
        self.assertIn(b"Too hard to read", page)
        self.assertIn(b"Share with Clinic for Verification", page)
        for guess in (b"Aaa", b"Bbb", b"Biogesic", b"500 mg", b"How to take it"):
            self.assertNotIn(guess, page)
        self.share(self.a)
        self.assertIn(b"The clinic has your photo", self.a.get("/prescriptions/1").data)
        self.assertIn(b"Aaa", self.nurse.get("/prescriptions/1").data)
        two = {"transcription": "x", "items": [{"medicine": "Aaa", "unclear": True}, {"medicine": "Biogesic", "dosage": "500 mg", "unclear": False}]}
        with ai_running(), fake_ai(two):
            self.upload()
        page = self.a.get("/prescriptions/2").data
        self.assertNotIn(b"Too hard to read", page)
        self.assertIn(b"Biogesic", page)
        self.assertNotIn(b"Aaa", page)

    def test_nothing_is_sent_without_a_key(self):
        with ai_running(False), fake_ai(self.RX) as post:
            self.upload()
            self.post(self.a, "/labs", file=(png(), "r.png"))
            page = self.a.get("/prescriptions/1").data
        self.assertEqual(post.call_count, 0)
        self.assertNotIn(b"Try again", page)
        self.assertIn(b"share the photo with the clinic", page)

    def test_prescription_upload_reads_automatically(self):
        reading = {"raw_text": "", "items": []}
        with ai_running(), mock.patch("ai_reader.read_prescription", return_value=reading) as rx:
            self.upload()
            self.post(self.a, "/labs", file=(png(), "r.png"))
            forms = self.a.get("/prescriptions").data + self.a.get("/labs").data
        self.assertEqual(rx.call_count, 1)
        for gone in (b'name="ai_ok"', b"clinic only", b"sample or anonymised"):
            self.assertNotIn(gone, forms)

    def test_owner_can_try_again(self):
        with ai_running(), fake_ai({}, 500), mock.patch("ai_reader.time.sleep"):
            self.upload()
        with ai_running(), fake_ai(self.RX) as post:
            self.assertIn(b"Try again", self.a.get("/prescriptions/1").data)
            self.assertEqual(self.post(self.b, "/prescriptions/1", action="reread").status_code, 404)
            self.assertEqual(self.post(self.a, "/prescriptions/1", action="complete").status_code, 403)
            self.share(self.a)
            self.assertEqual(self.post(self.nurse, "/prescriptions/1", action="reread").status_code, 403)
            self.post(self.a, "/prescriptions/1", action="reread")
            self.assertEqual(post.call_count, 1)
            self.assertIn(b"every 6 hours", self.a.get("/prescriptions/1").data)
            self.post(self.nurse, "/prescriptions/1", action="pending", medicine="Biogesic", dosage="250 mg",
                      frequency="", instructions="")
            self.assertNotIn(b"every 6 hours", self.a.get("/prescriptions/1").data)  # clinician took over
            self.assertEqual(self.post(self.a, "/prescriptions/1", action="reread").status_code, 403)

    def test_bad_ai_answers_fall_back(self):
        for payload, status in (({}, 500), ({"nonsense": 1}, 200)):
            with ai_running(), fake_ai(payload, status), mock.patch("ai_reader.time.sleep"):
                self.assertEqual(self.upload().status_code, 302)
        for rid in (1, 2):
            self.assertIn(b"No reading yet", self.a.get(f"/prescriptions/{rid}").data)
            self.share(self.a, rid)
            page = self.nurse.get(f"/prescriptions/{rid}").data
            self.assertIn(b"Machine draft", page)
            for gone in (b"AI not used", b"printed-text reader", b"could not be read automatically"):
                self.assertNotIn(gone, page)

    def test_lab_results_are_never_sent_to_the_ai(self):
        with ai_running(), fake_ai({"summary": "Blood count", "values": []}) as post:
            self.post(self.a, "/labs", file=(png(), "r.png"))
        self.assertEqual(post.call_count, 0)
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.execute("""UPDATE labs SET ai='{"summary": "Cafergot Suppositories", "values": []}'""")  # saved earlier
        con.commit(); con.close()
        for c in (self.doc, self.nurse, self.admin, self.a):
            page = c.get("/labs/1").data
            for gone in (b"AI reading", b"Check every value", b"not a diagnosis", b"Cafergot"):
                self.assertNotIn(gone, page)

    def test_background_reading_and_restart(self):
        self.app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True, "AI_SYNC": False})
        gate = threading.Event()
        def slow(path):
            gate.wait(10)
            return {"raw_text": "", "items": []}
        with ai_running(False), mock.patch("recognition.recognize", side_effect=slow):
            self.a = self.login("a@t.test")
            self.upload()
            self.assertIn(b"Reading your photo", self.a.get("/prescriptions/1").data)
            create_app({"DATA_DIR": self.tmp.name, "TESTING": True})  # a restart marks cut-off jobs
            self.assertNotIn(b"Reading your photo", self.a.get("/prescriptions/1").data)
            gate.set()
            self.app.extensions["reader"].pool.shutdown(wait=True)  # finish before clean-up


class NotificationTest(PortalBase):
    def count(self, c):
        return c.get("/notifications/count").get_json()["unread"]

    def upload(self):
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin 500 mg"]), "p.png"))
        self.share(self.a)

    def marked(self, c, url="/admin/submissions/prescription"):
        page = c.get(url).data
        return b'class="unopened"' in page

    def test_new_work_is_highlighted_until_each_person_opens_it(self):
        self.upload()
        self.assertEqual([self.count(c) for c in (self.admin, self.doc, self.nurse, self.a, self.b)],
                         [1, 1, 1, 0, 0])
        self.assertTrue(self.marked(self.admin))
        listing = self.nurse.get("/prescriptions").data
        self.assertIn(b'class="count mark"', listing)
        self.assertNotIn(b">New</span>", listing)
        self.assertTrue(self.marked(self.admin, "/"))
        self.assertIn(b"1 found", self.admin.get("/admin/submissions/prescription?unopened=1").data)
        self.admin.get("/prescriptions/1")
        self.assertFalse(self.marked(self.admin))
        self.assertEqual(self.count(self.admin), 0)
        self.assertIn(b"0 found", self.admin.get("/admin/submissions/prescription?unopened=1").data)
        self.assertTrue(self.marked(self.nurse))  # each person has their own marks

    def test_changes_reach_patient_and_other_staff(self):
        self.upload()
        for c in (self.admin, self.doc, self.nurse):
            c.get("/prescriptions/1")
        self.post(self.nurse, "/prescriptions/1", action="pending", medicine="Amoxicillin", dosage="500 mg",
                  frequency="", instructions="")
        self.assertEqual(self.count(self.a), 0)  # hidden edits are not announced to the patient
        self.post(self.nurse, "/prescriptions/1", action="complete", medicine="Amoxicillin", dosage="500 mg",
                  frequency="", instructions="")
        self.assertEqual(self.count(self.a), 1)
        self.assertEqual(self.count(self.nurse), 0)  # not told about own action
        self.assertEqual(self.count(self.admin), 2)
        self.assertTrue(self.marked(self.a, "/"))
        self.assertIn(b'class="count mark"', self.a.get("/prescriptions").data)
        page = self.a.get("/notifications").data
        self.assertIn(b"is completed", page)
        self.post(self.a, "/notifications/read")
        self.assertEqual(self.count(self.a), 0)
        self.assertTrue(self.marked(self.a, "/"))  # still not opened
        self.a.get("/prescriptions/1")
        self.assertFalse(self.marked(self.a, "/"))

    def test_notifications_are_private_and_polling_does_not_extend_the_session(self):
        self.upload()
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        nid = con.execute("SELECT id FROM notifications LIMIT 1").fetchone()[0]
        con.close()
        self.assertEqual(self.b.get(f"/notifications/{nid}").status_code, 404)
        self.assertNotIn("Set-Cookie", self.admin.get("/notifications/count").headers)
        self.assertIn("Set-Cookie", self.admin.get("/").headers)

    def test_account_changes_and_certificates(self):
        self.post(self.a, "/account", action="profile", name="a", email="a@t.test", phone="1")
        self.assertIn(b"updated their personal information", self.admin.get("/notifications").data)
        self.post(self.admin, "/admin/users/4", action="password", password="reset-password-9")
        self.post(self.b, "/certificates", purpose="Trip")
        self.post(self.doc, "/certificates/1", action="reject", remarks="Wrong form")
        self.assertIn(b"Wrong Submission", self.b.get("/notifications").data)

    def test_upgrade_highlights_waiting_work(self):
        self.upload()
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.execute("DROP TABLE notifications")
        con.commit(); con.close()
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        self.assertTrue(self.marked(self.admin))
        self.assertEqual(self.count(self.admin), 0)

    def test_admin_completed_never_releases_unchecked_medicines(self):
        self.upload()
        self.assertIn(b'value="completed"', self.admin.get("/prescriptions/1").data)
        self.post(self.admin, "/records/prescription/1/status", stage="completed", note="Closed at desk")
        page = self.a.get("/prescriptions/1").data
        self.assertIn(b"Completed", page)
        self.assertNotIn(b"Amoxicillin", page)
        self.assertNotIn(b"Checked by", page)
        for listing in (page, self.admin.get("/admin/submissions/prescription").data, self.admin.get("/prescriptions/1").data):
            for gone in (b"not clinically checked", b"has not checked", b"Closed by the clinic office",
                         b"It is not a clinical check"):
                self.assertNotIn(gone, listing)


class ShareTest(PortalBase):
    RX = {"transcription": "Amoxicillin 500mg TID", "items": [
        {"medicine": "Amoxicillin", "dosage": "500 mg", "frequency": "three times a day", "unclear": False}]}

    def setUp(self):
        super().setUp()
        with ai_running(), fake_ai(self.RX):
            self.post(self.a, "/prescriptions", file=(png(), "p.png"))

    def count(self, c):
        return c.get("/notifications/count").get_json()["unread"]

    def test_clinic_sees_nothing_until_the_owner_shares(self):
        self.assertIn(b"Share with Clinic for Verification", self.a.get("/prescriptions/1").data)
        self.assertIn(b"not shared", self.a.get("/prescriptions").data)
        for c in (self.admin, self.doc, self.nurse):
            self.assertEqual(self.count(c), 0)
            for url in ("/prescriptions/1", "/prescriptions/1/file", "/prescriptions/1/state"):
                self.assertEqual(c.get(url).status_code, 404, url)
            self.assertIn(b"0 found", c.get("/admin/submissions/prescription").data)
            self.assertNotIn(b"Prescription #1", c.get("/").data.split(b"Recent activity")[0])
            self.assertNotIn(b'href="/prescriptions/1"', c.get("/people/4").data)
            self.assertEqual(self.post(c, "/records/prescription/1/status", stage="wrong").status_code, 404)
        self.assertNotIn(b'href="/prescriptions/1"', self.nurse.get("/prescriptions").data)
        self.assertEqual(self.post(self.nurse, "/prescriptions/1", action="complete").status_code, 404)
        self.assertEqual(len(self.admin.get("/admin/submissions/prescription?format=csv").data.splitlines()), 1)  # header only

    def test_sharing_tells_the_clinic_once(self):
        self.assertEqual(self.share(self.b).status_code, 404)
        self.assertEqual(self.share(self.nurse).status_code, 404)
        self.share(self.a)
        self.share(self.a)  # a second press changes nothing
        self.assertEqual([self.count(c) for c in (self.admin, self.doc, self.nurse, self.a)], [1, 1, 1, 0])
        self.assertEqual(self.share(self.nurse).status_code, 403)
        page = self.a.get("/prescriptions/1").data
        self.assertIn(b"Shared with the clinic", page)
        self.assertNotIn(b"Share with Clinic for Verification", page)
        self.assertIn(b"three times a day", self.nurse.get("/prescriptions/1").data)
        self.assertIn(b"1 found", self.admin.get("/admin/submissions/prescription").data)

    def test_upgrade_keeps_earlier_uploads_with_the_clinic(self):
        path = os.path.join(self.tmp.name, "portal.db")
        con = sqlite3.connect(path)
        con.execute("DROP INDEX prescriptions_shared")  # the earlier version had no such index
        con.execute("ALTER TABLE prescriptions DROP COLUMN shared_at")
        con.commit(); con.close()
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        self.assertEqual(self.nurse.get("/prescriptions/1").status_code, 200)
        with ai_running(), fake_ai(self.RX):
            self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})  # a restart must not share new private uploads
        self.assertEqual(self.nurse.get("/prescriptions/2").status_code, 404)


class WordingTest(PortalBase):
    def test_full_category_names_everywhere(self):
        self.post(self.a, "/labs", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.doc, "/records/lab/1/status", stage="completed")
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))  # wording saved by the old version
        con.execute("INSERT INTO logs(user_id,actor_id,action,created) VALUES(4,4,'Lab #9 marked Pending','2026-01-01')")
        con.execute("UPDATE notifications SET text='New certificate request #1 from a' WHERE kind='certificate'")
        con.commit(); con.close()
        pages = {self.a: "/ /labs /certificates /labs/1 /certificates/1 /history /notifications /prescriptions",
                 self.admin: "/ /admin/submissions/prescription /admin/submissions/lab /admin/submissions/certificate /labs/1 /certificates/1 /people/4 /notifications /evaluation /admin/activity",
                 self.doc: "/ /labs /certificates /history /notifications"}
        for client, urls in pages.items():
            for url in urls.split():
                html = client.get(url).data.decode()
                shown = re.sub(r"<[^>]*>", " ", html)
                found = re.search(r"\b(Labs?|Certs?|lab result|certificate request)\b", shown)
                self.assertIsNone(found, (url, found and shown[max(found.start() - 60, 0):found.end() + 40]))
        self.assertIn(b"Laboratory Result #9 marked Pending", self.a.get("/history").data)
        self.assertIn(b"New Medical Certificate #1 from a", self.admin.get("/notifications").data)

    def test_each_category_has_its_own_path(self):
        home = self.a.get("/").data
        self.assertNotIn(b'type="file"', home)
        for path in (b'href="/prescriptions"', b'href="/labs"', b'href="/certificates"'):
            self.assertIn(path, home)

    def test_status_and_disclosure_text(self):
        with ai_running():
            self.assertNotIn(b"AI reading is set up", self.admin.get("/").data)
            self.assertIn(b"online AI service (Groq)", self.app.test_client().get("/register").data)


def says(text):
    return mock.patch.object(ai_reader._http, "post", return_value=answer(text))


class HealthChatTest(PortalBase):
    def send(self, body, c=None):
        return self.post(c or self.a, "/chat/send", body=body)

    def page(self, c=None, url="/chat"):
        return (c or self.a).get(url).data.decode()

    def count(self, c):
        return c.get("/notifications/count").get_json()["unread"]

    def test_ai_answers_with_the_rules_and_no_identity(self):
        with ai_running(), says("<think>hm</think>**Pila na ka adlaw?** Pahuway ug inom og tubig.") as post:
            self.send("Labad akong ulo")
        page = self.page()
        for text in ("Labad akong ulo", "Pila na ka adlaw? Pahuway", "not a doctor", "Request a Doctor"):
            self.assertIn(text, page)
        self.assertNotIn("hm</think>", page)
        sent = post.call_args.kwargs["json"]
        self.assertIn("Never diagnose", sent["messages"][0]["content"])
        self.assertEqual(sent["messages"][-1], {"role": "user", "content": "Labad akong ulo"})
        for private in ("a@t.test", '"a"'):
            self.assertNotIn(private, json.dumps(sent))

    def test_message_text_is_never_run_as_page_code(self):
        with ai_running(), says("<img src=x onerror=alert(1)>"):
            self.send("<script>alert(1)</script>")
        page = self.page()
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)

    def test_emergency_words_are_answered_without_the_ai(self):
        with ai_running(), says("ok") as post:
            for text in ("I have chest pain", "Sakit kaayo akong dughan", "lisod kaayo mag ginhawa"):
                self.send(text)
            self.assertEqual(post.call_count, 0)
            self.assertEqual(self.page().count('class="msg alert"'), 3)
            self.assertIn("Call 911", self.page())
            self.send("my head hurts")  # an ordinary message still gets the AI, without the urgent ones
            self.assertEqual([m["content"] for m in post.call_args.kwargs["json"]["messages"][1:]], ["my head hurts"])
        self.assertEqual(self.count(self.doc), 0)  # nothing reaches the clinic unasked

    def test_after_self_harm_words_the_ai_stays_out(self):
        for text in ("I want to die", "gusto na ko mamatay", "gusto ko maghikog"):
            self.assertTrue(__import__("chat").SELF_HARM.search(text), text)
        with ai_running(), says("ok") as post:
            self.send("I want to die")
            self.send("my head hurts")
        self.assertEqual(post.call_count, 0)
        page = self.page()
        self.assertIn("1553", page)
        self.assertEqual(page.count('class="msg alert"'), 2)

    def test_request_a_doctor_and_talk(self):
        with ai_running(), says("Rest."):
            self.send("my head hurts")
        for c in (self.doc, self.nurse, self.admin, self.b):
            self.assertEqual(c.get("/chat/1").status_code, 404)
            self.assertEqual(c.get("/chat/1/updates").status_code, 404)
        self.assertNotIn("Health Chat #1", self.page(self.doc, "/doctor-requests"))
        self.assertEqual(self.post(self.doc, "/chat/1/reply", body="hi").status_code, 404)
        self.post(self.a, "/chat/request")
        self.post(self.a, "/chat/request")  # asking twice tells the clinic once
        self.assertEqual([self.count(c) for c in (self.admin, self.doc, self.nurse, self.b)], [1, 1, 1, 0])
        self.assertIn('class="count mark"', self.page(self.doc, "/doctor-requests"))
        self.assertIn("1 waiting for a doctor", self.page(self.admin, "/"))
        self.assertIn("my head hurts", self.page(self.doc, "/chat/1"))
        self.assertNotIn('class="count mark"', self.page(self.doc, "/doctor-requests"))
        with ai_running(), says("AI should be quiet") as post:
            self.send("are you there?")
        self.assertEqual(post.call_count, 0)
        self.assertEqual(self.b.get("/chat/1").status_code, 404)
        self.assertEqual(self.post(self.a, "/chat/1/reply", body="x").status_code, 403)
        last = self.a.get("/chat/1/updates").get_json()["messages"][-1]["id"]
        self.post(self.doc, "/chat/1/reply", body="How long has it hurt?")
        self.post(self.doc, "/chat/1/reply", body="Any fever?")
        self.assertEqual(self.count(self.a), 1)  # one notice, not one per message
        news = self.a.get(f"/chat/1/updates?after={last}").get_json()
        self.assertEqual([m["body"] for m in news["messages"]], ["How long has it hurt?", "Any fever?"])
        self.assertEqual((news["status"], news["messages"][0]["who"]), ("doctor", "doc · Doctor"))
        self.assertEqual(self.count(self.a), 0)  # seen on screen
        self.assertNotIn("Set-Cookie", self.a.get("/chat/1/updates").headers)
        self.post(self.admin, "/chat/1/reply", body="The doctor is coming.")
        self.assertIn("Admin · Admin, not a doctor", self.page())
        self.assertIn('id="body"', self.page(self.admin, "/chat/1"))
        self.post(self.doc, "/chat/1/end")
        self.assertEqual(self.post(self.doc, "/chat/1/reply", body="late").status_code, 409)
        self.assertIn("Earlier chats", self.page())
        self.assertIn("Any fever?", self.page(url="/chat/1"))
        self.send("new problem")
        self.assertEqual(self.doc.get("/chat/2").status_code, 404)  # a new chat is private again

    def test_ai_off_or_failing_still_offers_a_doctor(self):
        with ai_running(False):
            self.send("my head hurts")
        self.assertIn("not available", self.page())
        with ai_running(), mock.patch.object(ai_reader._http, "post", return_value=answer(status=429)):
            self.send("still hurts")
        page = self.page()
        self.assertIn("could not answer just now", page)
        self.assertIn("Request a Doctor", page)

    def test_guides_are_shown_once_and_given_to_the_ai(self):
        with ai_running(), says("Pila na ka adlaw?") as post:
            self.send("Labad kaayo akong ulo")
            self.send("sakit gihapon akong ulo")
        page = self.page()
        self.assertEqual(page.count('class="msg guide"'), 1)
        for text in ("Mahimo karon", "https://www.nhs.uk/conditions/headaches/", "Source: NHS (UK)"):
            self.assertIn(text, page)
        self.assertIn("REFERENCE:\n[Headache]", post.call_args.kwargs["json"]["messages"][0]["content"])
        with ai_running(False):
            self.send("I also have a fever")
        page = self.page()
        self.assertIn("Do not take ibuprofen or aspirin", page)  # sourced facts work without the AI
        self.assertIn("Safe to do now", page)

    def test_ai_replies_that_name_medicine_or_dose_are_held_back(self):
        guide = __import__("guide")
        for bad in ("Take Paracetamol", "Inom og Biogesic", "two 500 mg", "1 tableta kada adlaw", "an antibiotic"):
            self.assertTrue(guide.GIVES_MEDICINE.search(bad), bad)
        for fine in ("Inom og tubig ug pahuway", "Drink 250 ml of water", "How long, from 0 to 10?",
                     "Ask a pharmacist before any medicine"):
            self.assertFalse(guide.GIVES_MEDICINE.search(fine), fine)
        with ai_running(), says("Take paracetamol 500 mg every 4 hours."):
            self.send("my knee feels odd")
        page = self.page()
        self.assertNotIn("every 4 hours", page)
        self.assertIn("I cannot recommend a medicine or dose", page)

    def test_more_emergency_signs_and_ordinary_complaints(self):
        chat = __import__("chat")
        for text in ("I have a stiff neck", "nagsuka ko og dugo", "I cannot see", "nabagok akong ulo",
                     "kalit nga grabe ang sakit sa ulo"):
            self.assertTrue(chat.URGENT.search(text), text)
        for text in ("Labad akong ulo", "I have a cough", "sakit akong tiyan", "nalipong ko gamay"):
            self.assertFalse(chat.URGENT.search(text) or chat.SELF_HARM.search(text), text)

    def test_three_dots_menu_ends_or_renews_a_chat(self):
        page = self.page()
        self.assertIn("Chat options", page)
        self.assertEqual(page.count("<button disabled>"), 2)  # nothing to end yet
        with ai_running(False):
            self.send("my head hurts")
        for label in ("End Chat", "Request New Chat"):
            self.assertIn(label, self.page())
        self.assertEqual(self.post(self.b, "/chat/1/new").status_code, 404)
        self.assertEqual(self.post(self.doc, "/chat/1/new").status_code, 403)
        ended = self.post(self.a, "/chat/1/end")
        self.assertTrue(ended.headers["Location"].endswith("/chat/1"))
        self.assertIn("ended", self.page(url="/chat/1"))
        with ai_running(False):
            self.send("second chat")
        self.post(self.a, "/chat/1/new")  # from an old chat: the open one is left alone
        self.assertIn("second chat", self.page())
        self.post(self.a, "/chat/2/new")
        page = self.page()
        self.assertNotIn("second chat", page)
        self.assertIn("Health Chat #2", page)  # kept under Earlier chats

    def test_certificate_status_needs_remarks(self):
        self.post(self.a, "/certificates", purpose="Trip")
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        row = lambda: con.execute("SELECT stage, status FROM certs").fetchone()
        until = (clock.today() + timedelta(days=3)).isoformat()
        for who in (self.admin, self.nurse):
            for stage in ("wrong", "pending"):
                self.post(who, "/records/certificate/1/status", stage=stage, note="  ")
        self.post(self.admin, "/records/certificate/1/status", stage="completed")
        for action in ("approve", "reject"):
            self.post(self.doc, "/certificates/1", action=action, remarks=" ", valid_until=until)
        self.assertEqual(row(), ("pending", "pending"))
        for c, url in ((self.admin, "/certificates/1"), (self.doc, "/certificates/1")):
            page = c.get(url).data.decode()
            self.assertIn("Status Notes / Remarks (required", page)
            self.assertRegex(page, r"<textarea[^>]* required")
        # the admin can close it without any signature; the doctor can still issue it
        self.post(self.admin, "/records/certificate/1/status", stage="completed", note="Given on paper")
        self.assertEqual(row(), ("completed", "pending"))
        self.assertIn(b"no certificate file", self.a.get("/certificates/1").data)
        self.assertEqual(self.a.get("/certificates/1/pdf").status_code, 404)
        # no signature on file and no password
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until=until)
        self.assertEqual(row(), ("completed", "approved"))
        self.assertTrue(self.a.get("/certificates/1/pdf").data.startswith(b"%PDF"))
        link = re.search(rb"/verify/[\w\-]+", self.a.get("/certificates/1").data).group().decode()
        public = self.app.test_client().get(link).data
        self.assertIn(b"tag valid", public)
        self.assertIn(b"<dd>No</dd>", public)
        self.post(self.doc, "/certificates/1", action="revoke", remarks=" ")
        self.assertEqual(row()[1], "approved")
        con.close()

    def test_one_numbered_indicator_everywhere(self):
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.share(self.a)
        self.post(self.a, "/labs", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/labs", file=(io.BytesIO(b"%PDF-1.4"), "s.pdf"))
        counts = self.nurse.get("/notifications/count").get_json()
        self.assertEqual((counts["waiting"]["prescription"], counts["waiting"]["lab"], counts["waiting"]["certificate"]), (1, 2, 0))
        home = self.nurse.get("/").data.decode()
        self.assertIn('data-waiting="lab" title="Not opened yet">2</b>', home)
        self.assertIn('data-waiting="certificate" title="Not opened yet" hidden>0</b>', home)
        for url in ("/", "/admin/submissions/lab", "/notifications", "/people/4"):
            page = self.nurse.get(url).data.decode()
            self.assertIn('class="count', page)
            self.assertNotIn('class="dot"', page)
        self.nurse.get("/labs/1")
        self.assertEqual(self.nurse.get("/notifications/count").get_json()["waiting"]["lab"], 1)

    def test_back_button_on_every_page_but_home(self):
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.share(self.a)
        self.post(self.a, "/labs", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/certificates", purpose="Trip")
        with ai_running(False):
            self.post(self.a, "/chat/send", body="my head hurts")
        self.post(self.a, "/chat/request")
        want = {
            self.a: {"/prescriptions": "/", "/prescriptions/1": "/prescriptions", "/labs": "/", "/labs/1": "/labs",
                     "/certificates": "/", "/certificates/1": "/certificates", "/chat": "/", "/history": "/",
                     "/notifications": "/", "/account": "/"},
            self.admin: {"/admin/submissions/lab": "/", "/prescriptions/1": "/admin/submissions/prescription",
                         "/labs/1": "/admin/submissions/lab", "/certificates/1": "/admin/submissions/certificate",
                         "/doctor-requests": "/", "/chat/1": "/doctor-requests", "/scan": "/", "/attendance": "/",
                         "/admin": "/", "/admin/users/4": "/admin", "/people/4": "/scan", "/admin/activity": "/",
                         "/evaluation": "/", "/admin/ai": "/", "/account": "/", "/notifications": "/"},
            self.doc: {"/signature": "/", "/history": "/", "/certificates/1": "/admin/submissions/certificate"}}
        for c, pages in want.items():
            self.assertNotIn("← Back", c.get("/").data.decode())
            for url, back in pages.items():
                found = re.findall(r'href="([^"]*)">← ', c.get(url).data.decode())
                self.assertEqual(found, [back], url)

    def test_chat_notice_wording(self):
        page = self.a.get("/chat").data.decode()
        self.assertIn("not a doctor", page)
        for gone in ("outside the university", "name or ID number", "Call 911"):
            self.assertNotIn(gone, page)

    def test_prescriptions_have_no_notes_box(self):
        self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.share(self.a)
        for c in (self.admin, self.nurse, self.doc):
            page = c.get("/prescriptions/1").data
            for gone in (b'name="note"', b"Notes / remarks", b"Current note"):
                self.assertNotIn(gone, page)
        self.post(self.admin, "/records/prescription/1/status", stage="wrong", note="should be ignored")
        self.assertNotIn(b"should be ignored", self.a.get("/prescriptions/1").data)

    def test_only_patients_start_chats_and_posts_need_a_token(self):
        for c in (self.admin, self.doc, self.nurse):
            self.assertEqual(c.get("/chat").status_code, 403)
        self.assertEqual(self.a.get("/doctor-requests").status_code, 403)
        self.assertEqual(self.a.post("/chat/send", data={"body": "x"}).status_code, 400)


class DetailTest(PortalBase):
    RX = {"transcription": "SECRET-RAW Amoxicillin 500mg cap, 1 cap TID pc x 7 days #21", "items": [
        {"medicine": "Amoxicillin", "dosage": "500 mg", "form": "capsule", "amount": "1 capsule",
         "route": "by mouth", "frequency": "three times a day", "timing": "after meals",
         "duration": "7 days", "quantity": "21 capsules", "written": "Amoxicillin 500mg 1 cap TID pc",
         "unclear": False}]}

    def setUp(self):
        super().setUp()
        with ai_running(), fake_ai(self.RX):
            self.post(self.a, "/prescriptions", file=(png(), "p.png"))
        self.share(self.a)

    def page(self, c):
        return c.get("/prescriptions/1").data.decode()

    def fields(self, **change):
        item = {k: v for k, v in self.RX["items"][0].items() if k in ai_reader.DETAILS}
        return {"origin": "0", **{f: "" for f in ai_reader.DETAILS}, **item, **change}

    def test_patient_gets_a_detailed_explanation_without_the_raw_text(self):
        page = self.page(self.a)
        for text in ("Take 1 capsule by mouth, three times a day, after meals, for 7 days.", "How much each time",
                     "21 capsules", "TID = three times a day", "pc = after meals"):
            self.assertIn(text, page)
        self.assertNotIn("SECRET-RAW", page)
        self.assertNotIn("as the AI read it", page)

    def test_admin_sees_and_corrects_the_reading(self):
        page = self.page(self.admin)
        for text in ('name="amount" value="1 capsule"', "Patient reads:", "SECRET-RAW", 'value="correct"'):
            self.assertIn(text, page)
        self.post(self.admin, "/prescriptions/1", action="correct", **self.fields(frequency="twice a day"))
        page = self.page(self.a)
        self.assertIn("Take 1 capsule by mouth, twice a day, after meals, for 7 days.", page)
        self.assertIn("Corrected by the clinic office", page)
        self.assertIn("Not yet checked", page)
        self.assertNotIn("three times a day", page)
        self.assertNotIn("Checked and corrected by", page)
        self.assertIn("Corrected by office", self.page(self.nurse))
        self.assertEqual(self.post(self.admin, "/prescriptions/1", action="complete", **self.fields()).status_code, 403)
        self.assertEqual(self.post(self.a, "/prescriptions/1", action="correct", **self.fields()).status_code, 403)
        # after a clinician has reviewed it, the office can no longer change it
        self.post(self.nurse, "/prescriptions/1", action="complete", **self.fields())
        self.assertNotIn('value="correct"', self.page(self.admin))
        self.assertEqual(self.post(self.admin, "/prescriptions/1", action="correct", **self.fields()).status_code, 409)
        self.assertIn("three times a day", self.page(self.a))

    def test_missing_directions_are_said_plainly(self):
        self.assertEqual(explain.sentence({"medicine": "X", "route": "by mouth"}), "")
        self.assertEqual(explain.sentence({"form": "eye drops", "amount": "1 drop", "route": "in the left eye",
                                           "frequency": "twice a day"}), "Use 1 drop in the left eye, twice a day.")


class NavigationTest(PortalBase):
    def test_bell_sits_inside_the_navigation_and_not_first(self):
        for c in (self.admin, self.doc, self.a):
            nav = c.get("/").data.split(b'<nav aria-label="Main">')[1].split(b"</nav>")[0]
            links = re.findall(rb'<a [^>]*href="([^"]+)"', nav)
            self.assertEqual(links[-2:], [b"/notifications", b"/account"])
            self.assertNotEqual(links[0], b"/notifications")


class DeskTest(PortalBase):
    def user(self, mail):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        row = con.execute("SELECT id, qr_token FROM users WHERE email=?", (mail,)).fetchone()
        con.close()
        return row

    def test_qr_scan_attendance_and_access(self):
        uid, token = self.user("a@t.test")
        card = self.a.get("/id/card.png").data
        for client in (self.admin, self.nurse):
            r = self.post(client, "/scan", image=(io.BytesIO(card), "card.png"))
            self.assertEqual(r.headers["Location"], f"/people/{uid}")
        r = self.post(self.admin, "/scan/decode", frame=(idcard.qr_png(token), "f.png"))
        self.assertEqual(r.get_json(), {"url": f"/people/{uid}"})
        self.assertEqual(self.a.get("/scan").status_code, 403)
        self.assertEqual(self.a.get(f"/people/{uid}").status_code, 403)
        self.post(self.admin, f"/people/{uid}", action="in", purpose="Consultation")
        self.post(self.admin, f"/people/{uid}", action="in", purpose="Consultation")
        self.post(self.admin, f"/people/{uid}", action="out")
        self.assertEqual(self.admin.get("/attendance?format=csv").data.count(b"Consultation"), 1)
        self.post(self.a, "/account", action="new_qr")  # no longer exists
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        self.assertEqual(self.user("a@t.test")[1], token)  # issued once, never replaced
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("UPDATE users SET qr_token=? WHERE email='b@t.test'", (token,))
        con.close()

    def test_download_is_the_picture_on_screen(self):
        shown = self.a.get("/id/card.png")
        saved = self.a.get("/id/card.png?download=1")
        self.assertEqual(shown.data, saved.data)
        self.assertIn("attachment", saved.headers["Content-Disposition"])
        self.assertTrue(self.a.get("/id/card.pdf").data.startswith(b"%PDF"))
        page = self.a.get("/account").data
        self.assertIn(b'src="/id/card.png"', page)
        self.assertNotIn(b"New code", page)
        self.assertNotIn(b"Show this code", page)
        _, token = self.user("a@t.test")
        self.assertEqual(idcard.decode(io.BytesIO(saved.data)), idcard.PREFIX + token)

    def test_upgrade_maps_old_statuses(self):
        self.post(self.a, "/labs", test_type="Other", file=(io.BytesIO(b"%PDF-1.4"), "r.pdf"))
        self.post(self.a, "/certificates", purpose="Trip")
        path = os.path.join(self.tmp.name, "portal.db")
        con = sqlite3.connect(path)
        con.execute("UPDATE labs SET stage='verified'")
        con.execute("UPDATE certs SET stage='returned'")
        con.commit(); con.close()
        create_app({"DATA_DIR": self.tmp.name, "TESTING": True})
        con = sqlite3.connect(path)
        self.assertEqual(con.execute("SELECT stage FROM labs").fetchone()[0], "completed")
        self.assertEqual(con.execute("SELECT stage FROM certs").fetchone()[0], "wrong")
        con.close()

    def test_qr_codes_decode_reliably(self):
        for _ in range(200):
            token = secrets.token_urlsafe(18)
            self.assertEqual(idcard.decode(idcard.qr_png(token)), idcard.PREFIX + token)

    def test_profile_edit_visible_at_desk(self):
        uid, _ = self.user("a@t.test")
        self.post(self.a, "/account", action="profile", name="New Name", email="a@t.test",
                  phone="0900", allergies="Penicillin", id_number="HACK", role="doctor")
        self.assertIn(b"Penicillin", self.nurse.get(f"/people/{uid}").data)
        page = self.admin.get(f"/people/{uid}").data
        self.assertIn(b"New Name", page)
        self.assertIn(b"Penicillin", page)
        self.assertNotIn(b"HACK", page)
        self.post(self.a, "/account", action="profile", name="X", email="new@t.test")  # no password
        self.assertIn(b"a@t.test", self.a.get("/account").data)

    def test_upgrade_keeps_old_data(self):
        old = tempfile.TemporaryDirectory()
        con = sqlite3.connect(os.path.join(old.name, "portal.db"))
        con.executescript(app_module.SCHEMA)
        con.execute("INSERT INTO users(email,password,name,id_number,role) VALUES('o@t','x','Old','7','student')")
        con.commit(); con.close()
        create_app({"DATA_DIR": old.name, "TESTING": True})
        create_app({"DATA_DIR": old.name, "TESTING": True})  # safe to run twice
        con = sqlite3.connect(os.path.join(old.name, "portal.db"))
        self.assertTrue(con.execute("SELECT qr_token FROM users WHERE name='Old'").fetchone()[0])
        con.close(); old.cleanup()


class ReaderTest(unittest.TestCase):
    """The ways a hosted service can answer."""
    GOOD = json.dumps({"transcription": "x", "items": [{"medicine": "Cetirizine", "unclear": False}]})

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "p.png")
        with open(self.path, "wb") as f:
            f.write(png().read())

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, *answers, **setup):
        with ai_running(**setup), mock.patch.object(ai_reader._http, "post", side_effect=list(answers)) as post, \
                mock.patch("ai_reader.time.sleep") as self.sleep:
            return ai_reader.read_prescription(self.path), post

    def test_answer_shapes(self):
        for reply in (answer(self.GOOD), answer("```json\n" + self.GOOD + "\n```"),
                      answer("<think>{no}</think>" + self.GOOD), answer("", reasoning="Hm {x} " + self.GOOD)):
            result, _ = self.read(reply)
            self.assertEqual(result["items"][0]["medicine"], "Cetirizine")

    def test_json_mode_refused_is_retried_without_it(self):
        result, post = self.read(answer(status=400, error="json_validate_failed"), answer(self.GOOD))
        self.assertEqual(result["items"][0]["medicine"], "Cetirizine")
        self.assertIn("response_format", post.call_args_list[0].kwargs["json"])
        self.assertNotIn("response_format", post.call_args_list[1].kwargs["json"])

    def test_busy_or_rate_limited_is_retried_once(self):
        result, post = self.read(answer(status=429, headers={"retry-after": "2"}), answer(self.GOOD))
        self.sleep.assert_called_once_with(2.0)
        with self.assertRaisesRegex(ai_reader.AIError, "free limit"):
            self.read(answer(status=429, headers={"retry-after": "9000"}))
        self.sleep.assert_not_called()

    def test_plain_text_last_resort_is_always_unclear(self):
        result, _ = self.read(answer("hm"), answer("hm"), answer("Cetirizine 10 mg"))
        self.assertTrue(result["items"][0]["unclear"])

    def test_errors_are_explained(self):
        with self.assertRaisesRegex(ai_reader.AIError, "rejected the API key"):
            self.read(answer(status=401, error="bad key"))
        with self.assertRaisesRegex(ai_reader.AIError, "no readable text"):
            self.read(answer(""), answer(""), answer(""))
        with self.assertRaisesRegex(ai_reader.AIError, "set-ai-key"):
            self.read(on=False)
        with self.assertRaisesRegex(ai_reader.AIError, "https"):
            self.read(url="http://example.com/v1")

    def test_openrouter_request(self):
        _, post = self.read(answer(self.GOOD), url="https://openrouter.ai/api/v1", model="x/y:free")
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["provider"], {"data_collection": "deny"})
        self.assertNotIn("reasoning_effort", sent)

    def test_key_file_and_status(self):
        saved, dotenv = ai_reader.ENV_FILE, ai_reader.DOTENV
        ai_reader.DOTENV = os.path.join(self.tmp.name, ".env")
        ai_reader.ENV_FILE = os.path.join(self.tmp.name, "ai.env")
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("AI_", "GROQ_"))}
        try:
            with mock.patch.dict(os.environ, clean, clear=True):
                self.assertFalse(ai_reader.status()["ok"])
                with open(ai_reader.DOTENV, "w") as f:
                    f.write("AI_API_KEY=from-dotenv\n")
                self.assertEqual(ai_reader.settings()["key"], "from-dotenv")  # same file ai_check.py reads
                with open(ai_reader.ENV_FILE, "w", encoding="utf-8-sig") as f:
                    f.write('# mine\nAI_API_KEY="abc"\n')
                self.assertEqual(ai_reader.settings()["key"], "abc")
                listing = mock.Mock(status_code=200)
                listing.json.return_value = {"data": [{"id": "something-else"}]}
                with mock.patch.object(ai_reader._http, "get", return_value=listing):
                    self.assertIn("does not offer", ai_reader.status(fresh=True)["message"])
                    listing.status_code = 401
                    self.assertIn("rejected", ai_reader.status(fresh=True)["message"])
        finally:
            ai_reader.ENV_FILE, ai_reader.DOTENV = saved, dotenv


class RecognitionTest(unittest.TestCase):
    def test_parse(self):
        items = recognition.parse([("Amoxicilin 500mg", 90), ("Sig: 1 cap TID pc for 7 days", 90)])
        self.assertEqual(items[0]["medicine"], "Amoxicillin")
        self.assertEqual(items[0]["frequency"], "three times a day")
        self.assertIn("after meals", items[0]["instructions"])

    def test_error_rate(self):
        self.assertEqual(recognition.cer_wer("abc def", "abc def"), (0, 0))
        self.assertEqual(recognition.cer_wer("abc def", "abc dxf")[1], 0.5)


class CourseTest(PortalBase):
    def register(self, **extra):
        c = self.app.test_client()
        data = dict(role="student", email="new@t.test", name="New Student", id_number="2026-1",
                    password="mango river lantern 42", consent="1")
        data.update(extra)
        self.post(c, "/register", **data)
        return self.row("SELECT * FROM users WHERE email='new@t.test'")

    def row(self, sql):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.row_factory = sqlite3.Row
        found = con.execute(sql).fetchone()
        con.close()
        return found

    def test_students_must_choose_a_listed_course(self):
        self.assertIsNone(self.register())
        self.assertIsNone(self.register(course="Bachelor of Wizardry"))
        self.assertEqual(self.register(course=COURSE)["course"], COURSE)

    def test_other_roles_have_no_course(self):
        self.assertEqual(self.register(role="instructor", course=COURSE)["course"], "")

    def test_course_shows_where_the_clinic_needs_it(self):
        uid = self.row("SELECT id FROM users WHERE email='a@t.test'")["id"]
        self.post(self.nurse, f"/people/{uid}", action="in", purpose="Consultation")
        self.post(self.a, "/certificates", purpose="OJT")
        for who, path in ((self.a, "/"), (self.a, "/account"), (self.nurse, f"/people/{uid}"),
                          (self.nurse, "/attendance"), (self.nurse, "/attendance?format=csv"),
                          (self.admin, "/admin"), (self.doc, "/certificates/1"),
                          (self.doc, "/admin/submissions/certificate"),
                          (self.doc, "/admin/submissions/certificate?format=csv")):
            self.assertIn(COURSE.encode(), who.get(path).data, path)
        self.assertIn(b"a@t.test", self.admin.get("/admin?q=information+technology").data.replace(b"<wbr>", b""))
        self.assertEqual(self.a.get("/id/card.png").status_code, 200)
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until="2999-01-01")
        data = json.loads(self.row("SELECT data FROM certs")["data"])
        self.assertEqual(data["course"], COURSE)
        self.assertIn("Course: " + COURSE, [line for block in __import__("certificates").body(data) for line in block])
        self.assertEqual(self.a.get("/certificates/1/pdf").status_code, 200)

    def test_student_can_change_course_and_blank_keeps_it(self):
        other = "Bachelor of Science in Nursing"
        self.post(self.a, "/account", action="profile", name="a", email="a@t.test", course=other)
        self.post(self.a, "/account", action="profile", name="a", email="a@t.test", course="")
        self.assertEqual(self.row("SELECT course FROM users WHERE email='a@t.test'")["course"], other)

    def test_admin_edit_sets_and_clears_course(self):
        uid = self.row("SELECT id FROM users WHERE email='a@t.test'")["id"]
        fields = dict(action="save", name="a", email="a@t.test", id_number="a")
        self.post(self.admin, f"/admin/users/{uid}", role="student", course="Bachelor of Science in Biology", **fields)
        self.assertEqual(self.row(f"SELECT course FROM users WHERE id={uid}")["course"],
                         "Bachelor of Science in Biology")
        self.post(self.admin, f"/admin/users/{uid}", role="staff", course=COURSE, **fields)
        self.assertEqual(self.row(f"SELECT course FROM users WHERE id={uid}")["course"], "")

    def test_student_from_an_earlier_version_is_asked_to_add_it(self):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        with con:
            con.execute("UPDATE users SET course='' WHERE email='a@t.test'")
        con.close()
        self.assertIn(b"Add your course", self.a.get("/").data)
        self.assertNotIn(b"Add your course", self.b.get("/").data)


if __name__ == "__main__":
    unittest.main()
