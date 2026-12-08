"""Measuring the AI reader: the offline benchmark, the summary and the CSV export."""
import csv
import os
import tempfile
import unittest

import benchmark
from tests.test_clinic import ClinicBase


class BenchmarkTest(unittest.TestCase):
    def folder(self):
        d = tempfile.mkdtemp()
        for name, text in (("a", "Amoxicillin 500 mg"), ("b", "Paracetamol 500 mg")):
            open(os.path.join(d, name + ".png"), "wb").write(b"x")
            open(os.path.join(d, name + ".txt"), "w").write(text)
        open(os.path.join(d, "lonely.png"), "wb").write(b"x")  # no text file: ignored
        return d

    def test_only_photos_with_a_transcription_are_used(self):
        self.assertEqual([os.path.basename(p) for p, _ in benchmark.pairs(self.folder())], ["a.png", "b.png"])

    def test_a_perfect_reading_scores_zero_and_a_failure_does_not_stop_the_run(self):
        def reader(path):
            if path.endswith("b.png"):
                raise RuntimeError("the service is busy")
            return {"raw_text": "amoxicillin 500 MG"}
        rows = benchmark.evaluate(self.folder(), reader)
        self.assertEqual((rows[0]["cer"], rows[0]["wer"]), (0.0, 0.0))
        self.assertIsNone(rows[1]["cer"])
        self.assertIn("busy", rows[1]["error"])

    def test_the_summary_refuses_to_praise_a_tiny_sample(self):
        small = benchmark.summarize([0.0, 0.5])
        self.assertFalse(small["enough"])
        self.assertIn("Collect at least", small["verdict"])
        big = benchmark.summarize([0.05] * 24 + [0.4] * 6, [0.1] * 30)
        self.assertTrue(big["enough"])
        self.assertAlmostEqual(big["good"], 0.8)
        self.assertEqual(benchmark.summarize([])["verdict"], "No samples yet.")

    def test_csv_has_percentages_and_blank_for_failures(self):
        d = tempfile.mkdtemp()
        out = os.path.join(d, "r.csv")
        benchmark.write_csv([{"file": "a.png", "characters": 10, "cer": 0.123, "wer": 0.5, "seconds": 1.0, "error": ""},
                             {"file": "b.png", "characters": 9, "cer": None, "wer": None, "seconds": 0.1, "error": "x"}], out)
        rows = list(csv.DictReader(open(out)))
        self.assertEqual((rows[0]["cer_percent"], rows[1]["cer_percent"]), ("12.3", ""))


class EvaluationPageTest(ClinicBase):
    def seed(self):
        import sqlite3
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        uid = self.uid("a@t.test")
        for i, cer in enumerate((0.05, 0.3)):
            con.execute("INSERT INTO prescriptions(user_id,created,cer,wer,engine,truth,reviewed) VALUES(?,?,?,?,?,?,?)",
                        (uid, "2026-01-01 08:00:00", cer, cer * 2, "ai", "Amoxicillin", "2026-01-02 08:00:00"))
        con.commit()
        con.close()

    def test_the_page_warns_when_there_are_too_few_samples(self):
        self.seed()
        page = self.doc.get("/evaluation").get_data(as_text=True)
        self.assertIn("Too few to trust", page)
        self.assertIn("Download as spreadsheet", page)

    def test_the_csv_has_no_names_and_only_the_desk_can_download_it(self):
        self.seed()
        r = self.doc.get("/evaluation/export.csv")
        self.assertEqual(r.status_code, 200)
        text = r.get_data(as_text=True)
        self.assertIn("5.0", text)
        self.assertNotIn("a@t.test", text)
        self.assertNotIn("Amoxicillin", text)
        for who in (self.a, self.app.test_client()):
            self.assertIn(who.get("/evaluation/export.csv").status_code, (302, 403))

    def test_the_cli_benchmark_runs_with_a_fake_reader(self):
        from unittest import mock
        d = tempfile.mkdtemp()
        open(os.path.join(d, "a.png"), "wb").write(b"x")
        open(os.path.join(d, "a.txt"), "w").write("Paracetamol 500 mg")
        out = os.path.join(d, "o.csv")
        with mock.patch("ai_reader.ready"), mock.patch("ai_reader.read_prescription", return_value={"raw_text": "Paracetamol 500 mg"}):
            r = self.app.test_cli_runner().invoke(args=["benchmark", d, "--out", out, "--pause", "0"])
        self.assertEqual(r.exit_code, 0, r.output)
        self.assertIn("1 read, 0 failed", r.output)
        self.assertTrue(os.path.exists(out))
