"""The health record page and the print buttons."""
from tests.test_clinic import ClinicBase
from tests.test_portal import png


class RecordTest(ClinicBase):
    def seen(self, who, path):
        return who.get(path).get_data(as_text=True)

    def test_the_desk_sees_the_whole_story_in_one_place(self):
        tomorrow = (__import__("clock").today()).isoformat()
        self.visit(complaint="Cough since Monday", diagnosis="Viral fever", weight="60", height="170", followup=tomorrow)
        self.post(self.a, "/certificates", purpose="Trip")
        uid = self.uid("a@t.test")
        page = self.seen(self.doc, f"/people/{uid}/record")
        for word in ("Cough since Monday", "Viral fever", "Medical Certificate", tomorrow, "Timeline", "Print or save as PDF", "Allergies"):
            self.assertIn(word, page)
        self.assertTrue(self.sql("SELECT 1 FROM logs WHERE action LIKE 'Health record viewed%'"))

    def test_the_desk_does_not_see_a_prescription_photo_until_it_is_shared(self):
        uid = self.uid("a@t.test")
        self.post(self.a, "/prescriptions", file=(png(["Amoxicillin"]), "p.png"))
        self.assertNotIn("/prescriptions/1", self.seen(self.doc, f"/people/{uid}/record"))
        self.assertIn("/prescriptions/1", self.seen(self.a, "/record"))

    def test_a_patient_sees_only_their_own(self):
        self.visit(complaint="Private complaint of A")
        self.assertIn("Private complaint of A", self.seen(self.a, "/record"))
        self.assertNotIn("Private complaint of A", self.seen(self.b, "/record"))
        for who in (self.a, self.b):
            self.assertEqual(who.get(f"/people/{self.uid('a@t.test')}/record").status_code, 403)

    def test_staff_have_no_record_of_their_own_and_admins_have_none_to_open(self):
        self.assertEqual(self.doc.get("/record").status_code, 403)
        self.assertEqual(self.doc.get(f"/people/{self.uid('admin@t.test')}/record").status_code, 404)
        self.assertEqual(self.doc.get("/people/9999/record").status_code, 404)
        self.assertEqual(self.app.test_client().get("/record").status_code, 302)

    def test_an_empty_record_says_so(self):
        self.assertIn("Nothing is recorded yet", self.seen(self.b, "/record"))

    def test_links_and_print_buttons_exist(self):
        uid = self.uid("a@t.test")
        self.assertIn(f"/people/{uid}/record", self.seen(self.doc, f"/people/{uid}"))
        self.assertIn("/record", self.seen(self.a, "/"))
        self.assertIn("data-print", self.seen(self.a, "/record"))
