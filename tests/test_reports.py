"""The "Report a problem" note to the administrator."""
from tests.test_clinic import ClinicBase
from tests.test_portal import PW


class ReportTest(ClinicBase):
    def send(self, who, note="The page is blank", **extra):
        return self.post(who, "/report-problem", note=note, **extra)

    def test_a_patient_sends_a_note_and_the_admin_is_told(self):
        r = self.send(self.a, "Cannot upload my photo", **{"from": "/prescriptions"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/prescriptions"))
        row = self.sql("SELECT * FROM problem_reports")[0]
        self.assertEqual((row["note"], row["page"]), ("Cannot upload my photo", "/prescriptions"))
        self.assertIn("Cannot upload my photo", self.admin.get("/admin/problems").get_data(as_text=True))
        self.assertTrue(self.sql("SELECT 1 FROM notifications WHERE text LIKE 'Problem reported%'"))

    def test_only_a_local_page_is_kept(self):
        self.send(self.a, "first", **{"from": "https://evil.example/x"})
        self.send(self.a, "again", **{"from": "//evil.example"})
        self.assertEqual({r["page"] for r in self.sql("SELECT page FROM problem_reports")}, {""})

    def test_empty_and_long_notes_are_refused(self):
        self.send(self.a, "   ")
        self.send(self.a, "x" * 1001)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM problem_reports")[0]["n"], 0)

    def test_the_report_page_does_not_offer_to_report_itself(self):
        self.assertNotIn("Report a problem</a>", self.a.get("/report-problem").get_data(as_text=True))

    def test_it_is_limited_to_five_an_hour(self):
        codes = [self.send(self.a, f"n{i}").status_code for i in range(7)]
        self.assertEqual(codes.count(429), 2)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM problem_reports")[0]["n"], 5)

    def test_only_the_admin_reads_and_handles_them(self):
        self.send(self.a)
        for who in (self.a, self.doc, self.nurse):
            self.assertEqual(who.get("/admin/problems").status_code, 403)
            self.assertEqual(self.post(who, "/admin/problems/1").status_code, 403)
        self.assertEqual(self.app.test_client().get("/admin/problems").status_code, 302)
        self.assertEqual(self.app.test_client().get("/report-problem").status_code, 302)
        self.post(self.admin, "/admin/problems/1")
        self.assertIsNotNone(self.sql("SELECT handled_at FROM problem_reports")[0]["handled_at"])
        self.post(self.admin, "/admin/problems/1")
        self.assertIsNone(self.sql("SELECT handled_at FROM problem_reports")[0]["handled_at"])
        self.assertEqual(self.post(self.admin, "/admin/problems/99").status_code, 404)

    def test_the_link_is_in_the_footer_and_erasing_removes_the_notes(self):
        self.assertIn("/report-problem", self.a.get("/").get_data(as_text=True))
        self.send(self.a)
        self.send(self.b, "other")
        self.post(self.a, "/account/my-data/erase", password=PW, phrase="ERASE", sure="1")
        self.assertEqual([r["note"] for r in self.sql("SELECT note FROM problem_reports")], ["other"])
