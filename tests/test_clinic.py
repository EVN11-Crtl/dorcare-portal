"""Consultations, medicine stock, announcements, statistics, alerts, and a person's own data."""
import io
import json
import os
import sqlite3
import zipfile
from datetime import timedelta

import clock
from tests import test_portal
from tests.test_portal import PW


class ClinicBase(test_portal.PortalBase):
    def sql(self, query, *args):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.row_factory = sqlite3.Row
        try:
            return con.execute(query, args).fetchall()
        finally:
            con.close()

    def uid(self, email):
        return self.sql("SELECT id FROM users WHERE email=?", email)[0]["id"]

    def add_medicine(self, name="Paracetamol", stock=20, low_at=5):
        self.post(self.nurse, "/medicines", action="add", name=name, unit="tablet", stock=str(stock), low_at=str(low_at))
        return self.sql("SELECT id FROM medicines WHERE name=?", name)[0]["id"]

    def visit(self, who=None, patient="a@t.test", **extra):
        data = {"complaint": "Headache and fever", "diagnosis": "Viral fever", "temp": "38.2", "bp_sys": "120", "bp_dia": "80"}
        data.update(extra)
        return self.post(who or self.doc, f"/consultations/new/{self.uid(patient)}", **data)


class ConsultationTest(ClinicBase):
    def test_a_doctor_records_a_consultation_the_patient_can_read(self):
        r = self.visit()
        self.assertEqual(r.status_code, 302)
        row = self.sql("SELECT * FROM visits")[0]
        self.assertEqual((row["bp_sys"], row["bp_dia"], row["temp"]), (120, 80, 38.2))
        page = self.a.get(f"/consultations/{row['id']}").get_data(as_text=True)
        self.assertIn("Viral fever", page)
        self.assertIn("120/80", page)
        self.assertIn("Viral fever", self.a.get("/consultations").get_data(as_text=True))
        self.assertIn("consultation was added", self.a.get("/notifications").get_data(as_text=True))

    def test_other_patients_and_visitors_cannot_see_it(self):
        self.visit()
        self.assertEqual(self.b.get("/consultations/1").status_code, 404)
        self.assertNotIn("Viral fever", self.b.get("/consultations").get_data(as_text=True))
        self.assertEqual(self.app.test_client().get("/consultations/1").status_code, 302)

    def test_who_may_write(self):
        self.assertEqual(self.post(self.a, f"/consultations/new/{self.uid('b@t.test')}", complaint="x").status_code, 403)
        self.assertEqual(self.post(self.admin, f"/consultations/new/{self.uid('a@t.test')}", complaint="x").status_code, 403)
        self.assertEqual(self.admin.get("/consultations").status_code, 200)  # the administrator may read
        self.assertEqual(self.visit(self.nurse).status_code, 302)

    def test_bad_measurements_are_refused_and_what_was_typed_comes_back(self):
        for field, value in (("temp", "99"), ("temp", "nan"), ("pulse", "abc"), ("spo2", "101"), ("bp_sys", "80")):
            r = self.visit(**{field: value, "bp_dia": "90" if field == "bp_sys" else "80"})
            self.assertEqual(r.status_code, 200, (field, value))
            self.assertIn("Headache and fever", r.get_data(as_text=True))  # typed text is kept
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM visits")[0]["n"], 0)
        self.assertEqual(self.visit(bp_dia="").status_code, 200)  # only one blood pressure number
        self.assertEqual(self.visit(complaint="  ").status_code, 200)
        self.assertEqual(self.visit(followup="2001-01-01").status_code, 200)

    def test_pressing_save_twice_makes_one_consultation(self):
        self.visit()
        self.visit()
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM visits")[0]["n"], 1)

    def test_medicine_given_comes_out_of_the_stock(self):
        m = self.add_medicine(stock=10)
        self.visit(med_1=str(m), qty_1="4", med_2=str(m), qty_2="1")  # the same medicine twice adds up
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 5)
        self.assertEqual(self.sql("SELECT qty FROM dispenses")[0]["qty"], 5)
        self.assertIn("Paracetamol", self.a.get("/consultations/1").get_data(as_text=True))

    def test_not_enough_stock_saves_nothing_at_all(self):
        m = self.add_medicine(stock=3)
        r = self.visit(med_1=str(m), qty_1="4")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Not enough Paracetamol", r.get_data(as_text=True))
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM visits")[0]["n"], 0)
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 3)
        two = self.add_medicine("Ibuprofen", stock=2)
        self.visit(med_1=str(m), qty_1="2", med_2=str(two), qty_2="5")  # the second one fails, so the first is put back
        self.assertEqual(self.sql("SELECT stock FROM medicines ORDER BY id")[0]["stock"], 3)

    def test_give_later_and_undo_put_the_stock_back(self):
        m = self.add_medicine(stock=10)
        self.visit()
        self.post(self.nurse, "/consultations/1", action="dispense", med_1=str(m), qty_1="3")
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 7)
        did = self.sql("SELECT id FROM dispenses")[0]["id"]
        self.post(self.nurse, "/consultations/1", action="undo", dispense=str(did))
        self.post(self.nurse, "/consultations/1", action="undo", dispense=str(did))  # twice: still only once
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 10)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM dispenses")[0]["n"], 0)
        self.assertEqual(self.post(self.a, "/consultations/1", action="dispense", med_1=str(m), qty_1="1").status_code, 403)

    def test_correcting_is_for_the_author_or_a_doctor(self):
        self.visit(self.nurse)
        self.assertEqual(self.nurse.get("/consultations/1/edit").status_code, 200)
        self.assertEqual(self.doc.get("/consultations/1/edit").status_code, 200)
        self.assertEqual(self.a.get("/consultations/1/edit").status_code, 403)
        self.post(self.doc, "/consultations/1/edit", complaint="Headache", diagnosis="Migraine")
        self.assertEqual(self.sql("SELECT diagnosis FROM visits")[0]["diagnosis"], "Migraine")
        self.visit(self.nurse, patient="b@t.test", complaint="Cough")
        self.assertEqual(self.nurse.get("/consultations/2/edit").status_code, 200)  # her own
        self.visit(self.doc, complaint="Rash")
        self.assertEqual(self.nurse.get("/consultations/3/edit").status_code, 403)  # a doctor's

    def test_search_and_csv(self):
        self.visit()
        self.assertIn("Viral fever", self.doc.get("/consultations?q=viral").get_data(as_text=True))
        self.assertNotIn("Viral fever", self.doc.get("/consultations?q=zzzz").get_data(as_text=True))
        csv = self.doc.get("/consultations?format=csv")
        self.assertEqual(csv.status_code, 200)
        self.assertIn(b"Viral fever", csv.data)
        self.assertNotEqual(self.nurse.get("/consultations?format=csv").mimetype, "text/csv")

    def test_the_person_page_offers_it(self):
        self.assertIn("New consultation", self.doc.get(f"/people/{self.uid('a@t.test')}").get_data(as_text=True))
        self.assertEqual(self.doc.get("/consultations/new?q=a%40").status_code, 200)


class MedicineTest(ClinicBase):
    def test_add_restock_correct_retire(self):
        m = self.add_medicine(stock=10, low_at=5)
        self.post(self.nurse, "/medicines", action="add", name="paracetamol", unit="tablet", stock="1")  # same name
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM medicines")[0]["n"], 1)
        self.post(self.nurse, "/medicines", action="restock", id=str(m), qty="5", reason="delivery")
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 15)
        self.post(self.nurse, "/medicines", action="correct", id=str(m), count="12", reason="")  # a reason is needed
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 15)
        self.post(self.nurse, "/medicines", action="correct", id=str(m), count="12", reason="counted")
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 12)
        self.assertEqual([r["delta"] for r in self.sql("SELECT delta FROM stock_log ORDER BY id")], [10, 5, -3])
        for bad in ("-1", "x", "99999999999", ""):
            self.post(self.nurse, "/medicines", action="restock", id=str(m), qty=bad)
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 12)
        self.post(self.nurse, "/medicines", action="retire", id=str(m))
        self.assertEqual(self.sql("SELECT active FROM medicines")[0]["active"], 0)
        r = self.visit(med_1=str(m), qty_1="1")  # a retired medicine cannot be given
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sql("SELECT stock FROM medicines")[0]["stock"], 12)

    def test_patients_cannot_reach_the_stock(self):
        self.assertEqual(self.a.get("/medicines").status_code, 403)
        self.assertEqual(self.post(self.a, "/medicines", action="add", name="X").status_code, 403)

    def test_the_pages_open(self):
        m = self.add_medicine(stock=2, low_at=5)
        page = self.nurse.get("/medicines").get_data(as_text=True)
        self.assertIn("low", page)
        self.assertEqual(self.nurse.get(f"/medicines/{m}").status_code, 200)
        self.assertEqual(self.nurse.get("/medicines?show=low&q=para").status_code, 200)
        self.assertEqual(self.nurse.get("/medicines/9999").status_code, 404)


class AnnouncementTest(ClinicBase):
    def announce(self, who=None, **extra):
        data = {"title": "Flu shots", "body": "Free flu shots on Friday.\nBring your ID.", "audience": "all", "tell": "1"}
        data.update(extra)
        return self.post(who or self.nurse, "/announcements/new", **data)

    def test_posting_shows_on_home_and_tells_people(self):
        self.announce()
        self.assertIn("Flu shots", self.a.get("/").get_data(as_text=True))
        self.assertIn("Flu shots", self.doc.get("/").get_data(as_text=True))
        self.assertIn("New announcement: Flu shots", self.a.get("/notifications").get_data(as_text=True))

    def test_audience_and_expiry(self):
        self.announce(title="Staff meeting", audience="staff", tell="")
        self.announce(title="Student news", audience="patients", tell="")
        self.assertNotIn("Staff meeting", self.a.get("/announcements").get_data(as_text=True))
        self.assertIn("Student news", self.a.get("/announcements").get_data(as_text=True))
        self.assertIn("Staff meeting", self.doc.get("/announcements").get_data(as_text=True))
        self.assertNotIn("Student news", self.doc.get("/").get_data(as_text=True))
        self.sql_expire = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        yesterday = (clock.today() - timedelta(days=1)).isoformat()
        self.sql_expire.execute("UPDATE announcements SET expires=? WHERE title='Student news'", (yesterday,))
        self.sql_expire.commit()
        self.sql_expire.close()
        self.assertNotIn("Student news", self.a.get("/announcements").get_data(as_text=True))
        self.assertIn("Ended", self.admin.get("/announcements").get_data(as_text=True))

    def test_only_the_team_posts_and_only_the_author_or_admin_changes_it(self):
        self.assertEqual(self.post(self.a, "/announcements/new", title="x", body="y").status_code, 403)
        self.announce()
        self.assertEqual(self.doc.get("/announcements/1/edit").status_code, 403)
        self.assertEqual(self.post(self.doc, "/announcements/1/delete").status_code, 403)
        self.assertEqual(self.admin.get("/announcements/1/edit").status_code, 200)
        self.post(self.nurse, "/announcements/1/edit", title="Flu shots moved", body="Now Monday.", audience="all")
        self.assertEqual(self.sql("SELECT title FROM announcements")[0]["title"], "Flu shots moved")
        self.post(self.nurse, "/announcements/1/delete")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM announcements")[0]["n"], 0)

    def test_bad_input_is_explained_and_kept(self):
        r = self.announce(title="", body="x")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.announce(title="t", body="b" * 2001).status_code, 200)
        self.assertEqual(self.announce(title="t", body="b", audience="everybody").status_code, 200)
        self.assertEqual(self.announce(title="t", body="b", expires="2001-01-01").status_code, 200)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM announcements")[0]["n"], 0)

    def test_script_in_a_message_is_not_run(self):
        self.announce(title="<script>alert(1)</script>", body="<b>x</b>")
        page = self.a.get("/announcements").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)


class StatisticsAndAlertsTest(ClinicBase):
    def test_statistics_count_and_hide_names(self):
        m = self.add_medicine(stock=10)
        self.visit(med_1=str(m), qty_1="2")
        page = self.doc.get("/statistics").get_data(as_text=True)
        self.assertIn("viral fever", page)
        self.assertNotIn("a@t.test", page)
        self.assertEqual(self.a.get("/statistics").status_code, 403)
        for query in ("?start=2020-01-01&end=2030-01-01", "?start=nope", "?start=2026-12-31&end=2026-01-01", "?end=" + "9" * 30):
            self.assertEqual(self.doc.get("/statistics" + query).status_code, 200, query)

    def test_alerts_for_stock_and_waiting_requests(self):
        self.add_medicine("Amoxicillin", stock=0, low_at=5)
        page = self.admin.get("/").get_data(as_text=True)
        self.assertIn("Medicine finished", page)
        self.assertIn("Medicine finished", self.nurse.get("/").get_data(as_text=True))
        full = self.admin.get("/admin/alerts").get_data(as_text=True)
        self.assertIn("No backup yet", full)
        self.assertEqual(self.nurse.get("/admin/alerts").status_code, 403)
        self.assertNotIn("No backup yet", self.nurse.get("/").get_data(as_text=True))  # security alerts are for the admin

    def test_many_failed_sign_ins_raise_an_alert(self):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        stamp = clock.now().strftime("%Y-%m-%d %H:%M:%S")
        for n in range(20):
            con.execute("INSERT INTO logs(user_id,actor_id,action,created,ip) VALUES(1,1,'Failed sign-in',?,?)", (stamp, f"10.0.0.{n}"))
        con.commit()
        con.close()
        self.assertIn("Many failed sign-ins", self.admin.get("/admin/alerts").get_data(as_text=True))


class MyDataTest(ClinicBase):
    def prepare(self):
        self.post(self.a, "/labs", test_type="Blood", file=(io.BytesIO(b"%PDF-1.4 hello"), "result.pdf"))
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.a, "/chat/request")
        self.visit()

    def test_download_has_everything_and_no_secrets(self):
        self.prepare()
        wrong = self.post(self.a, "/account/my-data/download", password="wrong password")
        self.assertEqual(wrong.status_code, 302)
        r = self.post(self.a, "/account/my-data/download", password=PW)
        self.assertEqual(r.mimetype, "application/zip")
        z = zipfile.ZipFile(io.BytesIO(r.data))
        data = json.loads(z.read("data.json"))
        self.assertEqual(data["profile"]["email"], "a@t.test")
        self.assertEqual(len(data["consultations"]), 1)
        self.assertEqual(len(data["laboratory_results"]), 1)
        self.assertTrue(any(n.startswith("files/laboratory-1-result") for n in z.namelist()))
        everything = z.read("data.json").decode()
        for secret in ("password", "qr_token", "totp", "recovery"):
            self.assertNotIn(f'"{secret}', everything)
        self.assertNotIn("scrypt:", everything)
        self.assertNotIn("pbkdf2:", everything)

    def test_only_patients_download_and_erase(self):
        self.assertEqual(self.post(self.doc, "/account/my-data/download", password=PW).status_code, 403)
        self.assertEqual(self.post(self.doc, "/account/my-data/erase", password=PW, phrase="ERASE", sure="1").status_code, 403)
        self.assertEqual(self.doc.get("/account/my-data").status_code, 200)

    def test_erasing_removes_personal_data_and_keeps_clinic_records(self):
        self.prepare()
        uid = self.uid("a@t.test")
        files = os.listdir(os.path.join(self.tmp.name, "uploads"))
        self.assertTrue(files)
        r = self.post(self.a, "/account/my-data/erase", password=PW, phrase="nope", sure="1")  # not confirmed
        self.assertEqual(self.sql("SELECT active FROM users WHERE id=?", uid)[0]["active"], 1)
        self.post(self.a, "/account/my-data/erase", password="wrong password", phrase="ERASE", sure="1")
        self.assertEqual(self.sql("SELECT active FROM users WHERE id=?", uid)[0]["active"], 1)
        r = self.post(self.a, "/account/my-data/erase", password=PW, phrase="erase", sure="1")
        self.assertEqual(r.status_code, 302)
        u = self.sql("SELECT * FROM users WHERE id=?", uid)[0]
        self.assertEqual((u["name"], u["active"], u["email"]), ("Erased account", 0, f"erased-{uid}@erased.invalid"))
        self.assertFalse(u["phone"] or u["photo"] or u["allergies"])
        self.assertTrue(u["erased_at"])
        for table in ("labs", "chats", "notifications"):
            self.assertEqual(self.sql(f"SELECT COUNT(*) n FROM {table} WHERE user_id=?", uid)[0]["n"], 0, table)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "uploads")), [])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM visits WHERE user_id=?", uid)[0]["n"], 1)  # the clinic's own record
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM certs WHERE user_id=?", uid)[0]["n"], 1)
        self.assertFalse(self.signed_in(self.a))
        fresh = self.app.test_client()
        self.assertEqual(self.post(fresh, "/login", email="a@t.test", password=PW).status_code, 200)  # cannot sign in
        self.assertIn("Erased account", self.doc.get("/consultations").get_data(as_text=True))
        self.assertNotIn("Erased account", self.admin.get("/admin").get_data(as_text=True))
        self.assertEqual(self.admin.get(f"/admin/users/{uid}").status_code, 404)

    def test_the_administrator_can_erase_for_a_patient(self):
        uid = self.uid("b@t.test")
        self.post(self.admin, f"/admin/users/{uid}", action="erase", password="wrong password", phrase="ERASE", sure="1")
        self.assertEqual(self.sql("SELECT active FROM users WHERE id=?", uid)[0]["active"], 1)
        self.post(self.admin, f"/admin/users/{uid}", action="erase", password=PW, phrase="ERASE", sure="1")
        self.assertEqual(self.sql("SELECT name FROM users WHERE id=?", uid)[0]["name"], "Erased account")
        doc = self.uid("doc@t.test")
        self.post(self.admin, f"/admin/users/{doc}", action="erase", password=PW, phrase="ERASE", sure="1")
        self.assertEqual(self.sql("SELECT name FROM users WHERE id=?", doc)[0]["name"], "doc")  # staff are not erased

    def test_purge_after_the_retention_period(self):
        self.prepare()
        uid = self.uid("a@t.test")
        self.post(self.a, "/account/my-data/erase", password=PW, phrase="ERASE", sure="1")
        runner = self.app.test_cli_runner()
        out = runner.invoke(args=["purge-erased", "--years", "5"])
        self.assertIn("0 erased", out.output)
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        con.execute("UPDATE users SET erased_at='2015-01-01 00:00:00' WHERE id=?", (uid,))
        con.commit()
        con.close()
        out = runner.invoke(args=["purge-erased", "--years", "5", "--dry-run"])
        self.assertIn("1 erased account(s) would be", out.output)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM visits")[0]["n"], 1)
        out = runner.invoke(args=["purge-erased", "--years", "5"])
        self.assertIn("1 erased account(s) were", out.output)
        for table in ("visits", "certs"):
            self.assertEqual(self.sql(f"SELECT COUNT(*) n FROM {table} WHERE user_id=?", uid)[0]["n"], 0)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM users WHERE id=?", uid)[0]["n"], 0)


class PagesNeverCrash(ClinicBase):
    def test_every_new_page_for_every_role(self):
        m = self.add_medicine()
        self.visit(med_1=str(m), qty_1="1")
        self.post(self.nurse, "/announcements/new", title="Hello", body="World", audience="all")
        pages = ("/consultations /consultations/1 /consultations/new /consultations/new/4 /consultations/1/edit "
                 "/medicines /medicines/1 /announcements /announcements/new /announcements/1/edit /statistics "
                 "/admin/alerts /account/my-data /").split()
        for who, name in ((self.a, "student"), (self.b, "other student"), (self.doc, "doctor"), (self.nurse, "nurse"),
                          (self.admin, "admin"), (self.app.test_client(), "visitor")):
            for p in pages:
                self.assertLess(who.get(p).status_code, 500, f"{name} {p}")
