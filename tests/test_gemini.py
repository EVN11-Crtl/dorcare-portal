"""Gemini is the main AI model; Groq is the automatic backup."""
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_reader  # noqa: E402


class Reply:
    def __init__(self, code=200, body=None):
        self.status_code, self._body, self.headers = code, body or {}, {}

    def json(self):
        return self._body


def good(text='{"items": []}'):
    return Reply(200, {"choices": [{"message": {"content": text}}]})


BACKUP = {"url": ai_reader.GROQ_URL, "host": "api.groq.com", "provider": "Groq", "key": "groq-test",
          "model": ai_reader.GROQ_MODEL, "timeout": 5}
MAIN = {"url": ai_reader.GEMINI_URL, "host": ai_reader.GEMINI_HOST, "provider": "Google Gemini", "key": "gem-test",
        "model": ai_reader.GEMINI_MODEL, "timeout": 5, "backup": BACKUP}


class GeminiTest(unittest.TestCase):
    def setUp(self):
        ai_reader.rest["until"] = 0

    def test_gemini_is_main_when_its_key_exists_and_groq_stays_as_backup(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "AI_API_KEY", "GROQ_API_KEY", "AI_API_URL", "AI_MODEL"):
                os.environ.pop(name, None)
            saved = ai_reader.ENV_FILE, ai_reader.DOTENV
            ai_reader.DOTENV, ai_reader.ENV_FILE = os.path.join(tmp, ".env"), os.path.join(tmp, "ai.env")
            try:
                ai_reader.save_env(ai_reader.ENV_FILE, {"AI_API_KEY": "groq-key"})
                self.assertEqual(ai_reader.settings()["provider"], "Groq")  # no Gemini key: as before
                ai_reader.save_env(ai_reader.ENV_FILE, {"GEMINI_API_KEY": "gem-key"})
                cfg = ai_reader.settings()
                self.assertEqual((cfg["provider"], cfg["model"], cfg["key"]), ("Google Gemini", "gemini-3.5-flash", "gem-key"))
                self.assertEqual((cfg["backup"]["provider"], cfg["backup"]["key"]), ("Groq", "groq-key"))
                with open(ai_reader.ENV_FILE, encoding="utf-8") as f:
                    self.assertIn("AI_API_KEY=groq-key", f.read())  # saving a key keeps the others
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(os.stat(ai_reader.ENV_FILE).st_mode), 0o600)
                ai_reader.save_env(ai_reader.ENV_FILE, {"GEMINI_API_KEY": "new"})
                self.assertEqual(ai_reader.settings()["key"], "new")
            finally:
                ai_reader.ENV_FILE, ai_reader.DOTENV = saved

    def test_gemini_without_a_groq_key_has_no_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("AI_API_KEY", "GROQ_API_KEY"):
                os.environ.pop(name, None)
            saved = ai_reader.ENV_FILE, ai_reader.DOTENV
            ai_reader.DOTENV, ai_reader.ENV_FILE = os.path.join(tmp, ".env"), os.path.join(tmp, "ai.env")
            try:
                ai_reader.save_env(ai_reader.ENV_FILE, {"GEMINI_API_KEY": "gem-key"})
                self.assertIsNone(ai_reader.settings()["backup"])
            finally:
                ai_reader.ENV_FILE, ai_reader.DOTENV = saved

    def test_a_failing_gemini_sends_the_same_question_to_groq(self):
        hosts = []

        def post(url, **kwargs):
            hosts.append(url.split("/")[2])
            return Reply(429, {"error": {"message": "quota"}}) if "googleapis" in url else good()

        with mock.patch.object(ai_reader._http, "post", side_effect=post), mock.patch("ai_reader.time.sleep"):
            self.assertIn('{"items": []}', ai_reader.chat(MAIN, "p", "img", True))
        self.assertEqual(hosts[-1], "api.groq.com")
        self.assertIn("Google Gemini failed", ai_reader.fell_back["why"])
        self.assertIn("quota", ai_reader.fell_back["why"])  # the real reason is visible, not hidden
        self.assertIn(ai_reader.GEMINI_HOST, hosts)
        with mock.patch.object(ai_reader._http, "post", return_value=Reply(500)), mock.patch("ai_reader.time.sleep"):
            with self.assertRaises(ai_reader.AIError):  # both down: a clear error, not a crash
                ai_reader.chat(MAIN, "p", "img", True)
        with mock.patch.object(ai_reader._http, "post", return_value=Reply(429)), mock.patch("ai_reader.time.sleep"):
            with self.assertRaisesRegex(ai_reader.AIError, "Gemini"):
                ai_reader.chat(dict(MAIN, backup=None), "p", "img", True)

    def test_a_gemini_400_is_an_error_to_show_and_falls_back(self):
        def post(url, **kwargs):
            return Reply(400, {"error": {"message": "bad request detail"}}) if "googleapis" in url else good()
        with mock.patch.object(ai_reader._http, "post", side_effect=post):
            ai_reader.chat(MAIN, "p", "img", True)
        self.assertIn("bad request detail", ai_reader.fell_back["why"])
        ai_reader.rest["until"] = 0
        with mock.patch.object(ai_reader._http, "post", return_value=good()):
            ai_reader.chat(MAIN, "p", "img", True)
        self.assertEqual(ai_reader.fell_back["why"], "")

    def test_health_chat_falls_back_too_and_a_working_gemini_never_calls_groq(self):
        calls = []

        def post(url, **kwargs):
            calls.append(url.split("/")[2])
            return Reply(503) if "googleapis" in url else good("Drink water.")

        with mock.patch("ai_reader.settings", return_value=MAIN), mock.patch.object(ai_reader._http, "post", side_effect=post), \
                mock.patch("ai_reader.time.sleep"):
            self.assertEqual(ai_reader.converse("be kind", [{"role": "user", "content": "hi"}]), "Drink water.")
        self.assertEqual(calls[-1], "api.groq.com")
        calls.clear()
        with mock.patch("ai_reader.settings", return_value=MAIN), mock.patch.object(
                ai_reader._http, "post", side_effect=lambda url, **k: calls.append(url.split("/")[2]) or good("ok")):
            ai_reader.converse("s", [{"role": "user", "content": "hi"}])
        self.assertEqual(calls, [ai_reader.GEMINI_HOST])

    def test_after_a_failure_gemini_is_skipped_for_a_minute_so_users_do_not_wait(self):
        hosts = []

        def post(url, **kwargs):
            hosts.append(url.split("/")[2])
            return Reply(503) if "googleapis" in url else good()

        with mock.patch.object(ai_reader._http, "post", side_effect=post), mock.patch("ai_reader.time.sleep"):
            ai_reader.chat(MAIN, "p", "img", True)
            hosts.clear()
            ai_reader.chat(MAIN, "p", "img", True)
        self.assertEqual(hosts, ["api.groq.com"])
        ai_reader.rest["until"] = 0
        with mock.patch.object(ai_reader._http, "post", return_value=good()) as post:
            ai_reader.chat(MAIN, "p", "img", True)
        self.assertIn("googleapis", post.call_args[0][0])

    def test_gemini_is_told_to_think_briefly(self):
        sent = []
        with mock.patch.object(ai_reader._http, "post", side_effect=lambda url, **k: sent.append(k["json"]) or good()):
            ai_reader.chat(MAIN, "p", "img", True)
            ai_reader.chat(dict(MAIN, effort="off"), "p", "img", True)
            ai_reader.chat(BACKUP, "p", "img", True)
        self.assertEqual(sent[0]["reasoning_effort"], "low")
        self.assertNotIn("reasoning_effort", sent[1])
        self.assertEqual(sent[2]["reasoning_effort"], "none")  # Groq's own setting is unchanged

    def test_status_reports_the_backup(self):
        listing = lambda *ids: Reply(200, {"data": [{"id": i} for i in ids]})
        with mock.patch("ai_reader.settings", return_value=MAIN):
            self.assertTrue(ai_reader.status()["ok"])
            with mock.patch.object(ai_reader._http, "get", side_effect=[listing("models/gemini-3.5-flash"), listing(ai_reader.GROQ_MODEL)]):
                self.assertIn("Backup if it fails", ai_reader.status(fresh=True)["message"])
            with mock.patch.object(ai_reader._http, "get", side_effect=[Reply(403), listing(ai_reader.GROQ_MODEL)]):
                state = ai_reader.status(fresh=True)
                self.assertTrue(state["ok"])
                self.assertEqual(state["provider"], "Groq")
                self.assertIn("rejected the API key", state["message"])
            with mock.patch.object(ai_reader._http, "get", side_effect=[Reply(403), Reply(401)]):
                self.assertFalse(ai_reader.status(fresh=True)["ok"])


if __name__ == "__main__":
    unittest.main()
