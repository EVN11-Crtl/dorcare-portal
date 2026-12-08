"""Faults found by scanning the whole portal, so they stay fixed."""
import json
import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from reportlab.pdfbase.pdfmetrics import stringWidth

import test_portal
import certificates
import clock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ScanTest(test_portal.PortalBase):
    def test_huge_record_numbers_are_not_found_instead_of_crashing(self):
        huge = "9" * 30
        for url in ("/labs/{}", "/labs/{}/file", "/prescriptions/{}", "/prescriptions/{}/state", "/chat/{}",
                    "/certificates/{}", "/certificates/{}/pdf", "/notifications/{}", "/photo/{}", "/people/{}"):
            self.assertEqual(self.doc.get(url.format(huge)).status_code, 404, url)
        self.assertEqual(self.admin.get("/admin/users/" + huge).status_code, 404)
        self.assertEqual(self.post(self.a, f"/prescriptions/{huge}/share").status_code, 404)

    def test_expiry_date_is_stored_one_way_whatever_was_typed(self):
        self.post(self.a, "/certificates", purpose="OJT")
        later = clock.today() + timedelta(days=30)
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit",
                  valid_until=later.strftime("%Y%m%d"))  # also a valid ISO spelling
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        data = json.loads(con.execute("SELECT data FROM certs WHERE id=1").fetchone()[0])
        con.close()
        self.assertEqual(data["valid_until"], later.isoformat())

    def test_certificate_text_never_runs_off_the_page(self):
        data = {"patient": "A", "id_number": "1", "purpose": "P" * 300, "findings": "ok\n\n" + "x" * 900,
                "valid_until": "2030-01-01"}
        lines = [line for part in certificates.body(data) for line in part]
        width = certificates.A4[0] - 120
        self.assertLessEqual(max(stringWidth(line, "Helvetica", 11) for line in lines), width)
        self.assertEqual("".join(lines).count("x"), 900)  # nothing was cut away
        self.assertIn("", lines)  # a blank line stays a blank line

    def test_portal_keeps_philippine_time_on_any_server(self):
        expected = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=8)
        self.assertLess(abs((clock.now() - expected).total_seconds()), 5)
        for name in os.listdir(BASE):  # nothing may read the server's own clock
            if name.endswith(".py") and name != "clock.py":
                with open(os.path.join(BASE, name), encoding="utf-8") as f:
                    self.assertNotRegex(f.read(), r"datetime\.now\(\)|date\.today\(\)|utcnow", name)

    def test_the_example_file_is_gone(self):
        self.assertNotIn("example", self.admin.get("/admin/records").get_data(as_text=True).lower().split("<main")[1])
        self.assertEqual(self.admin.get("/admin/records/example.csv").status_code, 404)


if __name__ == "__main__":
    unittest.main()
