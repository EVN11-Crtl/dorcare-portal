import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_reader
import clock
import reminders
from tests.test_clinic import ClinicBase
from tests.test_portal import PW, png

REPLY = {"transcription": "Losartan 50 mg 1 tab BID after meals x 14 days / Biogesic 500 mg q6h PRN",
         "items": [{"medicine": "Losartan", "dosage": "50 mg", "form": "tablet", "amount": "1 tablet", "route": "by mouth",
                    "frequency": "twice a day", "timing": "after meals", "duration": "14 days", "quantity": "28",
                    "instructions": "", "written": "Losartan 50 mg 1 tab BID after meals x 14 days", "unclear": False},
                   {"medicine": "Biogesic", "dosage": "500 mg", "form": "tablet", "amount": "1 tablet", "route": "by mouth",
                    "frequency": "every 6 hours as needed for fever", "timing": "", "duration": "", "quantity": "",
                    "instructions": "", "written": "Biogesic 500 mg q6h PRN", "unclear": False},
                   {"medicine": "", "dosage": "", "form": "", "amount": "", "route": "", "frequency": "", "timing": "",
                    "duration": "", "quantity": "", "instructions": "", "written": "?", "unclear": True}]}


def form(**extra):
    data = {"medicine": "Losartan", "dosage": "50 mg", "amount": "1 tablet", "every_day": "1", "meal": "after",
            "start_date": "2026-12-10", "end_date": "", "instructions": ""}
    data.update(extra)
    return data


class ParserTest(ClinicBase):
    def plan(self, text):
        return reminders.parse_schedule(text, datetime(2026, 12, 10).date())

    def test_common_prescription_wording(self):
        cases = {"once a day": ["08:00"], "OD": ["08:00"], "twice a day": ["08:00", "20:00"], "BID": ["08:00", "20:00"],
                 "three times a day": ["08:00", "14:00", "20:00"], "TID": ["08:00", "14:00", "20:00"],
                 "QID": ["06:00", "12:00", "18:00", "22:00"], "every 8 hours": ["08:00", "14:00", "20:00"],
                 "q12h": ["08:00", "20:00"], "at bedtime": ["21:00"], "every morning": ["08:00"],
                 "duha ka higayon": ["08:00", "20:00"], "kada adlaw": ["08:00"]}
        for text, times in cases.items():
            self.assertEqual(self.plan(text)["times"], times, text)

    def test_meals_and_duration(self):
        plan = self.plan("three times a day after meals for 7 days")
        self.assertEqual(plan["times"], ["07:30", "12:30", "18:30"])
        self.assertEqual((plan["meal"], plan["duration_days"]), ("after", 7))
        self.assertEqual(self.plan("twice a day before meals")["times"], ["06:30", "17:30"])
        self.assertEqual(self.plan("once a day x 2 weeks")["duration_days"], 14)
        self.assertEqual(self.plan("every 6 hours")["duration_days"], None)

    def test_as_needed_and_unknown_are_flagged(self):
        plan = self.plan("only when needed for pain")
        self.assertTrue(plan["as_needed"])
        self.assertFalse(plan["found"])
        self.assertFalse(self.plan("")["found"])
        self.assertEqual(self.plan("once a week")["days"], "3")

    def test_sentence(self):
        data = {"medicine": "Losartan", "dosage": "50 mg", "amount": "1 tablet", "meal": "after", "times": ["08:00", "20:00"],
                "days": "daily", "start_date": "2026-12-10", "end_date": "2026-12-24"}
        self.assertEqual(reminders.describe(data), "Take 1 tablet of Losartan 50 mg at 8:00 AM and 8:00 PM, every day, after meals. Until Dec 24, 2026.")
        data.update(days="0,2,4", end_date="", meal="")
        self.assertIn("on Mon, Wed and Fri", reminders.describe(data))


class ReminderBase(ClinicBase):
    def setUp(self):
        super().setUp()
        self.t0 = datetime(2026, 12, 10, 8, 0, 0)
        self.at(self.t0 - timedelta(hours=1))

    def tearDown(self):
        self.patch.stop()
        super().tearDown()

    def at(self, moment):
        if getattr(self, "patch", None):
            self.patch.stop()
        self.moment = moment
        self.patch = mock.patch.object(clock, "now", return_value=moment)
        self.patch.start()

    def add(self, who=None, **extra):
        return self.post(who or self.a, "/reminders/new", **form(**extra))

    def doses(self):
        return self.sql("SELECT * FROM reminder_doses ORDER BY id")

    def unread(self, email, needle):
        return needle in (self.sql("SELECT group_concat(text, ' | ') t FROM notifications WHERE user_id=?", self.uid(email))[0]["t"] or "")


class CreateTest(ReminderBase):
    def test_a_senior_sets_a_reminder_and_sees_it_everywhere(self):
        r = self.add(time=["08:00", "20:00"])
        self.assertEqual(r.status_code, 302)
        row = self.sql("SELECT * FROM reminders")[0]
        self.assertEqual((row["times"], row["days"], row["source"], row["meal"]), ("08:00,20:00", "daily", "manual", "after"))
        page = self.a.get("/reminders").get_data(as_text=True)
        self.assertIn("Take 1 tablet of Losartan 50 mg at 8:00 AM and 8:00 PM, every day, after meals.", page)
        home = self.a.get("/").get_data(as_text=True)
        self.assertIn("Losartan", home)
        self.assertIn("8:00 AM", home)
        self.assertIn('href="/reminders"', home)
        self.assertIn('data-alarm="/reminders/alarms"', home)

    def test_messages_open_as_a_centered_popup(self):
        self.add(time=["08:00"])
        page = self.a.get("/reminders").get_data(as_text=True)
        self.assertIn('class="popup-layer"', page)
        self.assertIn('role="alertdialog"', page)
        self.assertIn("Reminder saved", page)
        self.assertNotIn("popup-layer", self.a.get("/reminders").get_data(as_text=True))

    def test_the_form_asks_for_every_field_the_scan_fills(self):
        page = self.a.get("/reminders/new").get_data(as_text=True)
        for text in ("Name of the medicine", "Dosage", "Amount each time", "What time of day?", "Start date", "End date"):
            self.assertIn(text, page)
        for name in ('name="medicine"', 'name="dosage"', 'name="time"', 'name="meal"', 'name="start_date"', 'name="end_date"'):
            self.assertIn(name, page)

    def test_bad_input_is_explained_and_kept(self):
        cases = ((dict(medicine=""), "Type the name"), (dict(time=[]), "at least one time"),
                 (dict(time=["25:99"]), "Choose each time"), (dict(every_day="", day=[]), "at least one day"),
                 (dict(start_date="2026-12-10", end_date="2026-12-01", time=["08:00"]), "cannot be before"),
                 (dict(start_date="nope", time=["08:00"]), "calendar"),
                 (dict(time=[f"0{n}:00" for n in range(9)]), "at most 8"))
        for extra, text in cases:
            extra.setdefault("time", ["08:00"])
            r = self.add(medicine=extra.pop("medicine", "Amlodipine"), **extra)
            self.assertEqual(r.status_code, 400, text)
            body = r.get_data(as_text=True)
            self.assertIn(text, body)
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)
        self.assertIn('value="Amlodipine"', self.add(medicine="Amlodipine", time=[], every_day="1").get_data(as_text=True))

    def test_weekdays_end_dates_and_no_duplicates(self):
        self.add(time=["08:00", "08:00", "12:00"], every_day="", day=["0", "2"], end_date="2026-12-31")
        row = self.sql("SELECT * FROM reminders")[0]
        self.assertEqual((row["times"], row["days"], row["end_date"]), ("08:00,12:00", "0,2", "2026-12-31"))

    def test_who_may_use_reminders(self):
        self.assertEqual(self.doc.get("/reminders").status_code, 403)
        self.assertEqual(self.nurse.get("/reminders/new").status_code, 403)
        self.assertEqual(self.add(self.doc, time=["08:00"]).status_code, 403)
        self.assertEqual(self.app.test_client().get("/reminders").status_code, 302)
        self.assertEqual(self.admin.get("/reminders").status_code, 302)
        self.assertEqual(self.admin.get("/admin/reminders").status_code, 200)
        self.assertEqual(self.a.get("/admin/reminders").status_code, 403)
        self.assertEqual(self.doc.get("/admin/reminders").status_code, 403)

    def test_edit_pause_resume_delete(self):
        self.add(time=["08:00"])
        rid = self.sql("SELECT id FROM reminders")[0]["id"]
        self.assertEqual(self.b.get(f"/reminders/{rid}/edit").status_code, 404)
        self.assertEqual(self.post(self.b, f"/reminders/{rid}/delete").status_code, 404)
        self.assertIn("Losartan", self.a.get(f"/reminders/{rid}/edit").get_data(as_text=True))
        self.post(self.a, f"/reminders/{rid}/edit", **form(medicine="Amlodipine", time=["09:30"]))
        row = self.sql("SELECT * FROM reminders")[0]
        self.assertEqual((row["medicine"], row["times"]), ("Amlodipine", "09:30"))
        self.post(self.a, f"/reminders/{rid}/pause")
        self.assertEqual(self.sql("SELECT active FROM reminders")[0]["active"], 0)
        self.assertIn("Paused", self.a.get("/reminders").get_data(as_text=True))
        self.post(self.a, f"/reminders/{rid}/resume")
        self.assertEqual(self.sql("SELECT active FROM reminders")[0]["active"], 1)
        self.assertEqual(self.post(self.a, f"/reminders/{rid}/explode").status_code, 404)
        self.post(self.a, f"/reminders/{rid}/delete")
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)

    def test_admin_sets_a_reminder_for_a_person(self):
        self.assertEqual(self.post(self.admin, "/reminders/new", **form(time=["08:00"])).status_code, 400)
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)
        page = self.admin.get(f"/reminders/new?for={self.uid('a@t.test')}").get_data(as_text=True)
        self.assertIn(f'value="{self.uid("a@t.test")}" selected', page)
        self.assertEqual(self.admin.get(f"/reminders/new?for={self.uid('doc@t.test')}").status_code, 404)
        r = self.post(self.admin, "/reminders/new", user_id=str(self.uid("a@t.test")), **form(time=["08:00"]))
        self.assertEqual(r.status_code, 302)
        row = self.sql("SELECT * FROM reminders")[0]
        self.assertEqual((row["user_id"], row["source"]), (self.uid("a@t.test"), "admin"))
        self.assertTrue(self.unread("a@t.test", "set a medicine reminder for you"))
        self.assertIn("Set by the clinic", self.a.get("/reminders").get_data(as_text=True))
        self.assertIn("Losartan", self.admin.get("/admin/reminders").get_data(as_text=True))
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders WHERE user_id=?", self.uid("b@t.test"))[0]["c"], 0)


class RingTest(ReminderBase):
    def setUp(self):
        super().setUp()
        self.add(time=["08:00"])

    def test_nothing_happens_before_the_time(self):
        self.a.get("/reminders/alarms")
        self.assertEqual(self.doses(), [])

    def test_at_the_time_the_user_and_the_admin_are_told_once(self):
        self.at(self.t0 + timedelta(minutes=2))
        data = self.a.get("/reminders/alarms").get_json()
        self.assertEqual(len(data["alarms"]), 1)
        self.assertEqual((data["alarms"][0]["medicine"], data["alarms"][0]["time"]), ("Losartan", "8:00 AM"))
        self.a.get("/reminders/alarms")
        self.admin.get("/admin/reminders")
        self.assertEqual(len(self.doses()), 1)
        self.assertTrue(self.unread("a@t.test", "Time to take your medicine: Losartan 50 mg (1 tablet) at 8:00 AM"))
        self.assertTrue(self.unread("admin@t.test", "a: time to take Losartan 50 mg (8:00 AM)"))
        self.assertFalse(self.unread("b@t.test", "Losartan"))
        self.assertFalse(self.unread("doc@t.test", "Losartan"))
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND text LIKE '%Time to take%'",
                                  self.uid("a@t.test"))[0]["c"], 1)
        self.assertIn("Losartan", self.a.get("/").get_data(as_text=True))

    def test_the_alarm_stays_until_it_is_answered_then_goes_quiet(self):
        self.at(self.t0 + timedelta(minutes=2))
        self.a.get("/reminders/alarms")
        did = self.doses()[0]["id"]
        self.at(self.t0 + timedelta(minutes=30))
        self.assertEqual(len(self.a.get("/reminders/alarms").get_json()["alarms"]), 1)
        r = self.a.post(f"/reminders/doses/{did}/answer", data={"csrf": self.token(self.a, "/history"), "action": "taken"},
                        headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json()["ok"], True)
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.assertEqual(self.doses()[0]["status"], "taken")
        self.at(self.t0 + timedelta(minutes=200))
        self.a.get("/reminders/alarms")
        self.assertEqual(self.doses()[0]["status"], "taken")
        self.assertIn("Taken", self.a.get("/reminders").get_data(as_text=True))

    def test_snooze_hides_the_alarm_then_it_comes_back(self):
        self.at(self.t0 + timedelta(minutes=2))
        self.a.get("/reminders/alarms")
        did = self.doses()[0]["id"]
        self.post(self.a, f"/reminders/doses/{did}/answer", action="snooze", minutes="10")
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.at(self.t0 + timedelta(minutes=13))
        self.assertEqual(len(self.a.get("/reminders/alarms").get_json()["alarms"]), 1)

    def test_skipped_tells_the_admin(self):
        self.at(self.t0 + timedelta(minutes=2))
        self.a.get("/reminders/alarms")
        did = self.doses()[0]["id"]
        self.post(self.a, f"/reminders/doses/{did}/answer", action="skipped")
        self.assertEqual(self.doses()[0]["status"], "skipped")
        self.assertTrue(self.unread("admin@t.test", "a skipped Losartan"))

    def test_an_unanswered_dose_becomes_missed_and_both_are_told(self):
        self.at(self.t0 + timedelta(minutes=2))
        self.a.get("/reminders/alarms")
        self.at(self.t0 + timedelta(minutes=75))
        self.a.get("/reminders/alarms")
        self.assertEqual(self.doses()[0]["status"], "missed")
        self.assertTrue(self.unread("a@t.test", "You may have missed your medicine: Losartan 50 mg at 8:00 AM"))
        self.assertTrue(self.unread("admin@t.test", "a may have missed Losartan 50 mg (8:00 AM)"))
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.assertIn("1</b> missed", self.admin.get("/").get_data(as_text=True).replace("</b> ", "</b> "))

    def test_nobody_else_can_answer(self):
        self.at(self.t0 + timedelta(minutes=2))
        self.a.get("/reminders/alarms")
        did = self.doses()[0]["id"]
        self.assertEqual(self.post(self.b, f"/reminders/doses/{did}/answer", action="taken").status_code, 404)
        self.assertEqual(self.post(self.doc, f"/reminders/doses/{did}/answer", action="taken").status_code, 404)
        self.assertEqual(self.post(self.a, f"/reminders/doses/{did}/answer", action="dance").status_code, 400)
        self.assertEqual(self.post(self.a, "/reminders/doses/999/answer", action="taken").status_code, 404)
        self.assertEqual(self.post(self.a, f"/reminders/doses/{did}/ask", note="x").status_code, 403)
        self.assertEqual(self.b.get("/reminders/alarms").get_json()["alarms"], [])

    def test_a_reminder_made_after_its_time_does_not_ring_for_today(self):
        self.at(datetime(2026, 12, 10, 15, 0))
        self.post(self.b, "/reminders/new", **form(time=["08:00"]))
        self.b.get("/reminders/alarms")
        self.assertEqual([d for d in self.doses() if d["user_id"] == self.uid("b@t.test")], [])

    def test_paused_and_finished_reminders_stay_quiet(self):
        rid = self.sql("SELECT id FROM reminders")[0]["id"]
        self.post(self.a, f"/reminders/{rid}/pause")
        self.at(self.t0 + timedelta(minutes=2))
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.post(self.a, f"/reminders/{rid}/resume")
        self.sql_write("UPDATE reminders SET end_date='2026-12-01'")
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])

    def sql_write(self, query):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        with con:
            con.execute(query)
        con.close()

    def test_weekday_rules(self):
        self.sql_write("DELETE FROM reminders")
        self.post(self.a, "/reminders/new", **form(time=["08:00"], every_day="", day=["0"]))
        self.at(self.t0 + timedelta(minutes=2))
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.post(self.a, "/reminders/new", **form(medicine="Thursday pill", time=["08:00"], every_day="", day=["3"],
                                                   start_date="2026-12-01"))
        self.sql_write("UPDATE reminders SET created='2026-12-01 00:00:00'")
        alarms = self.a.get("/reminders/alarms").get_json()["alarms"]
        self.assertEqual([x["medicine"] for x in alarms], ["Thursday pill"])


class FollowUpTest(ReminderBase):
    def setUp(self):
        super().setUp()
        self.add(time=["08:00"])
        self.at(self.t0 + timedelta(minutes=10))
        self.a.get("/reminders/alarms")
        self.did = self.doses()[0]["id"]

    def test_admin_checks_and_the_user_answers(self):
        page = self.admin.get("/admin/reminders").get_data(as_text=True)
        self.assertIn("Ask if taken", page)
        self.assertIn("Losartan", page)
        r = self.post(self.admin, f"/reminders/doses/{self.did}/ask", note="Please drink water")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.unread("a@t.test", "is checking on you: did you take Losartan 50 mg at 8:00 AM"))
        self.assertTrue(self.unread("a@t.test", "Please drink water"))
        alarm = self.a.get("/reminders/alarms").get_json()["alarms"][0]
        self.assertEqual((alarm["asked_by"], alarm["note"]), ("Admin", "Please drink water"))
        self.post(self.a, f"/reminders/doses/{self.did}/answer", action="taken")
        self.assertTrue(self.unread("admin@t.test", "a says they took Losartan 50 mg"))
        self.assertEqual(self.a.get("/reminders/alarms").get_json()["alarms"], [])
        self.assertEqual(self.doses()[0]["ask_open"], 0)

    def test_not_yet_keeps_the_dose_and_tells_the_admin(self):
        self.post(self.admin, f"/reminders/doses/{self.did}/ask")
        self.post(self.a, f"/reminders/doses/{self.did}/answer", action="notyet")
        self.assertTrue(self.unread("admin@t.test", "a has not taken Losartan 50 mg"))
        self.assertEqual(self.doses()[0]["status"], "due")

    def test_the_admin_can_mark_taken_and_cannot_ask_twice_after_that(self):
        self.post(self.admin, f"/reminders/doses/{self.did}/answer", action="taken")
        self.assertEqual(self.doses()[0]["status"], "taken")
        r = self.post(self.admin, f"/reminders/doses/{self.did}/ask")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.doses()[0]["ask_open"], 0)

    def test_a_general_check_in_message(self):
        self.post(self.admin, f"/admin/reminders/ask-person/{self.uid('a@t.test')}", note="Call me")
        self.assertTrue(self.unread("a@t.test", "have you taken your medicine today?"))
        self.assertEqual(self.post(self.a, f"/admin/reminders/ask-person/{self.uid('a@t.test')}").status_code, 403)

    def test_notifications_carry_no_health_details_outside_the_page(self):
        pushed = []
        with mock.patch.object(__import__("push"), "notify", side_effect=lambda *a, **k: pushed.append((a, k)), create=True):
            self.post(self.admin, f"/reminders/doses/{self.did}/ask")
        self.assertNotIn("Losartan", json.dumps(pushed, default=str))


class DashboardTest(ReminderBase):
    def test_both_dashboards_show_the_reminders(self):
        self.add(time=["08:00", "20:00"])
        self.at(self.t0 + timedelta(minutes=10))
        home = self.a.get("/").get_data(as_text=True)
        self.assertIn("My medicine today", home)
        self.assertIn("8:00 AM", home)
        self.assertIn("I took it", home)
        admin = self.admin.get("/").get_data(as_text=True)
        self.assertIn("Medicine reminders today", admin)
        self.assertIn("For a", admin)
        self.assertIn("Ask if taken", admin)
        self.assertNotIn("Medicine reminders today", self.doc.get("/").get_data(as_text=True))
        self.assertIn("No medicine reminders for today", self.b.get("/").get_data(as_text=True))

    def test_navigation(self):
        self.assertIn('href="/reminders"', self.a.get("/").get_data(as_text=True))
        self.assertIn('href="/admin/reminders"', self.admin.get("/").get_data(as_text=True))
        self.assertNotIn('href="/admin/reminders"', self.doc.get("/").get_data(as_text=True))


class ScanTest(ReminderBase):
    def setUp(self):
        super().setUp()
        self._ask = ai_reader.ask
        ai_reader.ask = lambda path, prompt, required: REPLY
        self.post(self.a, "/prescriptions", file=(png(["Losartan 50 mg BID"]), "p.png"))

    def tearDown(self):
        ai_reader.ask = self._ask
        super().tearDown()

    def test_the_prescription_offers_the_button(self):
        page = self.a.get("/prescriptions/1").get_data(as_text=True)
        self.assertIn("Add as Reminder", page)
        self.assertIn('/reminders/from-scan/1', page)
        self.assertEqual(self.admin.get("/prescriptions/1").status_code, 404)
        self.share(self.a)
        self.assertIn("Set reminders for a", self.admin.get("/prescriptions/1").get_data(as_text=True))
        self.assertEqual(self.b.get("/prescriptions/1").status_code, 404)

    def test_the_form_is_filled_in_from_the_prescription_and_editable(self):
        page = self.a.get("/reminders/from-scan/1").get_data(as_text=True)
        self.assertIn('name="i0_medicine" value="Losartan"', page)
        self.assertIn('name="i0_time" value="07:30"', page)
        self.assertIn('name="i0_time" value="18:30"', page)
        self.assertIn('value="after" checked', page)
        self.assertIn('name="i0_end_date" value="2026-12-23"', page)
        self.assertIn('name="i1_medicine" value="Biogesic"', page)
        self.assertIn("Please check the times", page)
        self.assertNotIn('name="i2_medicine"', page)
        self.assertIn("Take 1 tablet of Losartan 50 mg at 7:30 AM and 6:30 PM, every day, after meals.", page)
        self.assertIn('<input type="checkbox" name="i1_use" value="1" data-use>', page)
        self.assertEqual(self.b.get("/reminders/from-scan/1").status_code, 404)
        self.assertEqual(self.doc.get("/reminders/from-scan/1").status_code, 403)
        self.assertEqual(self.app.test_client().get("/reminders/from-scan/1").status_code, 302)

    def save(self, who=None, **extra):
        data = {"count": "2", "i0_use": "1", "i0_medicine": "Losartan", "i0_dosage": "50 mg", "i0_amount": "1 tablet",
                "i0_time": ["08:00", "20:00"], "i0_every_day": "1", "i0_meal": "after", "i0_start_date": "2026-12-10",
                "i0_end_date": "2026-12-23", "i1_use": "", "i1_medicine": "Biogesic", "i1_time": ["08:00"],
                "i1_every_day": "1", "i1_start_date": "2026-12-10"}
        data.update(extra)
        return self.post(who or self.a, "/reminders/from-scan/1", **data)

    def test_saving_keeps_only_what_is_ticked_with_the_edits(self):
        r = self.save(i0_medicine="Losartan Potassium", i0_time=["07:30"])
        self.assertEqual(r.status_code, 302)
        rows = self.sql("SELECT * FROM reminders")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["medicine"], rows[0]["times"], rows[0]["source"], rows[0]["prescription_id"]),
                         ("Losartan Potassium", "07:30", "scan", 1))

    def test_a_mistake_saves_nothing_and_keeps_what_was_typed(self):
        r = self.save(i0_time=["99:99"])
        self.assertEqual(r.status_code, 400)
        body = r.get_data(as_text=True)
        self.assertIn("Medicine 1", body)
        self.assertIn('name="i0_medicine" value="Losartan"', body)
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)
        self.assertEqual(self.save(i0_use="").status_code, 302)
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)

    def test_nobody_else_can_save_it(self):
        self.assertEqual(self.save(self.b).status_code, 404)
        self.assertEqual(self.save(self.doc).status_code, 403)
        self.assertEqual(self.sql("SELECT COUNT(*) c FROM reminders")[0]["c"], 0)

    def test_the_admin_can_set_them_for_the_owner_once_it_is_shared(self):
        self.assertEqual(self.save(self.admin).status_code, 404)
        self.share(self.a)
        self.assertEqual(self.save(self.admin).status_code, 302)
        row = self.sql("SELECT * FROM reminders")[0]
        self.assertEqual(row["user_id"], self.uid("a@t.test"))
        self.assertTrue(self.unread("a@t.test", "added 1 medicine reminder from your prescription"))

    def test_a_checked_prescription_uses_the_corrected_medicines(self):
        self.share(self.a)
        fields = dict(medicine="Losartan", dosage="100 mg", frequency="once a day", instructions="in the morning")
        self.post(self.nurse, "/prescriptions/1", action="complete", **fields)
        page = self.a.get("/reminders/from-scan/1").get_data(as_text=True)
        self.assertIn('name="i0_dosage" value="100 mg"', page)
        self.assertIn("Checked by the clinic", page)
        self.assertNotIn('name="i1_medicine"', page)
        self.assertIn("Add as Reminder", self.a.get("/prescriptions/1").get_data(as_text=True))


class DataTest(ReminderBase):
    def count(self, table):
        con = sqlite3.connect(os.path.join(self.tmp.name, "portal.db"))
        try:
            return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            con.close()

    def test_export_includes_and_erasure_removes_reminders(self):
        self.add(time=["08:00"])
        self.at(self.t0 + timedelta(minutes=10))
        self.a.get("/reminders/alarms")
        r = self.post(self.a, "/account/my-data/download", password=PW)
        self.assertEqual(r.status_code, 200)
        import io
        import zipfile
        text = zipfile.ZipFile(io.BytesIO(r.data)).read("data.json").decode()
        self.assertIn("medicine_reminders", text)
        self.assertIn("Losartan", text)
        self.assertEqual((self.count("reminders"), self.count("reminder_doses")), (1, 1))
        r = self.post(self.a, "/account/my-data/erase", password=PW, phrase="ERASE", sure="1")
        self.assertEqual(r.status_code, 302)
        self.assertEqual((self.count("reminders"), self.count("reminder_doses")), (0, 0))
