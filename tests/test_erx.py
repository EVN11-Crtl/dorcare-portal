"""e-Prescriptions written by the clinic doctor."""
import re
import unittest
from datetime import timedelta

import test_portal
import clock

PW = test_portal.PW


class ErxTest(test_portal.PortalBase):
    def uid(self):
        return int(re.search(r"/erx/new/(\d+)", self.doc.get("/people/4").get_data(as_text=True)).group(1))

    def issue(self, who=None, **change):
        data = dict(medicine=["Amoxicillin"], dosage=["500 mg"], quantity=["21"], instructions=["1 cap 3x a day"],
                    notes="", valid_until=(clock.today() + timedelta(days=7)).isoformat(), password=PW,
                    patient_shown=self.name)
        data.update(change)
        return self.post(who or self.doc, f"/erx/new/{self.patient}", **data)

    def setUp(self):
        super().setUp()
        self.patient = self.uid()
        page = self.doc.get(f"/erx/new/{self.patient}").get_data(as_text=True)
        self.name = re.search(r'name="patient_shown" value="([^"]*)"', page).group(1)

    def test_only_a_doctor_or_admin_who_types_the_password_can_issue(self):
        for who in (self.nurse, self.a):
            self.assertEqual(self.issue(who).status_code, 403)
        self.assertEqual(self.a.get("/erx/1").status_code, 404)
        for change in ({"password": "wrong"}, {"medicine": [""], "dosage": [""], "quantity": [""], "instructions": [""]},
                       {"instructions": [""]}, {"valid_until": "2000-01-01"}, {"patient_shown": "Someone Else"}):
            self.assertEqual(self.issue(**change).status_code, 200, change)
        self.assertEqual(self.a.get("/erx/1").status_code, 404)

    def test_patient_downloads_verifies_and_sees_cancellation(self):
        self.assertEqual(self.issue().status_code, 302)
        self.assertIn(b"RX-", self.a.get("/erx").data)
        self.assertNotIn(b"RX-", self.a.get("/prescriptions").data)  # the AI reader is a separate thing
        self.assertNotIn(b"RX-", self.b.get("/erx").data)
        self.assertEqual(self.a.get("/notifications/count").get_json()["waiting"]["erx"], 1)
        self.assertEqual(self.a.get("/erx/1").status_code, 200)
        self.assertEqual(self.a.get("/notifications/count").get_json()["waiting"]["erx"], 0)  # opened
        self.assertEqual(self.b.get("/erx/1").status_code, 404)
        self.assertEqual(self.b.get("/erx/1/pdf").status_code, 404)
        self.assertTrue(self.a.get("/erx/1/pdf").data.startswith(b"%PDF"))
        link = re.search(r"/erx/verify/[\w-]+", self.a.get("/erx/1").get_data(as_text=True)).group()
        visitor = self.app.test_client()
        self.assertIn(b"Amoxicillin", visitor.get(link).data)
        self.assertIn(b">valid<", visitor.get(link).data)
        self.assertEqual(self.post(self.a, "/erx/1", reason="x", password=PW).status_code, 403)
        self.post(self.doc, "/erx/1", reason="Wrong strength", password="bad")
        self.assertIn(b">valid<", visitor.get(link).data)
        self.post(self.doc, "/erx/1", reason="Wrong strength", password=PW)
        self.assertIn(b">cancelled<", visitor.get(link).data)
        self.assertIn(b"Wrong strength", self.a.get("/erx/1").data)
        self.assertEqual(visitor.get("/erx/verify/nope").status_code, 404)
        for who in (self.doc, self.nurse, self.admin, self.a):
            self.assertEqual(who.get("/erx").status_code, 200)

    def test_doctor_finds_the_patient_and_the_desk_page_lists_them(self):
        for who in (self.doc, self.admin):
            self.assertIn("/erx/new", who.get("/").get_data(as_text=True))  # the button on the dashboard
            found = who.get("/erx/new", query_string={"q": self.name}).get_data(as_text=True)
            self.assertIn(f"/erx/new/{self.patient}", found)
        for who in (self.nurse, self.a):
            self.assertEqual(who.get("/erx/new", query_string={"q": self.name}).status_code, 403)
        self.issue()
        self.assertIn(b"Amoxicillin", self.nurse.get(f"/people/{self.patient}").data)

    def test_admin_publishes_and_it_is_valid_at_once(self):
        self.assertEqual(self.issue(self.admin, password="wrong").status_code, 200)
        self.assertEqual(self.a.get("/erx/1").status_code, 404)
        self.assertEqual(self.issue(self.admin, medicine=["Cetirizine"]).status_code, 302)
        seen = self.a.get("/erx").get_data(as_text=True)
        self.assertIn("Cetirizine", seen)
        self.assertIn("Valid", seen)
        self.assertNotIn("Not signed", seen)
        self.assertNotIn(b"Cetirizine", self.b.get("/erx").data)
        self.assertEqual(self.a.get("/notifications/count").get_json()["waiting"]["erx"], 1)
        link = re.search(r"/erx/verify/[\w-]+", self.a.get("/erx/1").get_data(as_text=True)).group()
        page = self.app.test_client().get(link).get_data(as_text=True)
        self.assertIn(">valid<", page)
        self.assertIn("Administrator", page)
        self.assertEqual(self.post(self.admin, "/erx/1", reason="Typing mistake", password=PW).status_code, 302)
        self.assertIn(b">cancelled<", self.app.test_client().get(link).data)

    def test_it_downloads_as_a_png_like_the_id(self):
        self.issue(medicine=["Amoxicillin", "Paracetamol"], dosage=["500 mg", "500 mg"], quantity=["21", "10"],
                   instructions=["1 cap 3x a day", "1 tablet if fever, every 6 hours"], notes="Drink water")
        from io import BytesIO
        from PIL import Image
        r = self.a.get("/erx/1/png")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertIn("RX-", r.headers["Content-Disposition"])
        with Image.open(BytesIO(r.data)) as im:
            self.assertEqual(im.width, 900)
            self.assertGreater(im.height, 1000)
        self.assertEqual(self.b.get("/erx/1/png").status_code, 404)
        self.assertEqual(self.app.test_client().get("/erx/1/png").status_code, 302)
        self.post(self.doc, "/erx/1", reason="Wrong", password=PW)
        self.assertEqual(self.a.get("/erx/1/png").status_code, 200)  # a cancelled one still downloads, marked cancelled


if __name__ == "__main__":
    unittest.main()
