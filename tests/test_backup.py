import unittest
from unittest import mock

import ai_reader

PNG = None


def reply(status=200, text='{"items": []}'):
    r = mock.Mock(status_code=status, headers={})
    r.json.return_value = {"choices": [{"message": {"content": text}}]} if status == 200 else {"error": {"message": "x"}}
    return r


class Setup(unittest.TestCase):
    def cfg(self, **env):
        with mock.patch.object(ai_reader, "DOTENV", "/nonexistent/.env"), \
                mock.patch.object(ai_reader, "ENV_FILE", "/nonexistent/ai.env"), \
                mock.patch.dict("os.environ", env, clear=True):
            return ai_reader.settings()

    def test_groq_main_cohere_backup(self):
        cfg = self.cfg(GROQ_API_KEY="g", COHERE_API_KEY="c")
        self.assertEqual((cfg["provider"], cfg["model"]), ("Groq", ai_reader.GROQ_MODEL))
        self.assertEqual((cfg["backup"]["provider"], cfg["backup"]["model"]), ("Cohere", ai_reader.COHERE_MODEL))
        self.assertEqual(cfg["timeout"], 40)

    def test_groq_alone(self):
        cfg = self.cfg(GROQ_API_KEY="g")
        self.assertNotIn("backup", cfg)
        self.assertEqual(cfg["timeout"], 90)

    def test_only_cohere_key_works_alone(self):
        cfg = self.cfg(COHERE_API_KEY="c")
        self.assertEqual(cfg["provider"], "Cohere")
        self.assertIsNone(cfg.get("backup"))

    def test_status_names_backup(self):
        with mock.patch.object(ai_reader, "settings", return_value=self.cfg(GROQ_API_KEY="g", COHERE_API_KEY="c")):
            message = ai_reader.status()["message"]
        self.assertIn("Backup if it fails: command-a-vision-07-2025 on Cohere", message)


class Fallback(unittest.TestCase):
    def setUp(self):
        ai_reader.rest["until"] = 0
        ai_reader.fell_back["why"] = ""
        self.cfg = Setup().cfg(GROQ_API_KEY="g", COHERE_API_KEY="c")

    def test_backup_answers_when_main_is_limited(self):
        def post(url, **k):
            return reply(429) if "groq" in url else reply(200, "ok")
        with mock.patch.object(ai_reader._http, "post", side_effect=post), mock.patch("ai_reader.time.sleep"):
            self.assertEqual(ai_reader.chat(self.cfg, "p", "x", False)[0], "ok")
        self.assertIn("Groq failed", ai_reader.fell_back["why"])

    def test_main_is_skipped_for_a_minute_after_failing(self):
        calls = []

        def post(url, **k):
            calls.append(url)
            return reply(500) if "groq" in url else reply(200, "ok")
        with mock.patch.object(ai_reader._http, "post", side_effect=post), mock.patch("ai_reader.time.sleep"):
            ai_reader.chat(self.cfg, "p", "x", False)
            calls.clear()
            ai_reader.chat(self.cfg, "p", "x", False)
        self.assertEqual(len(calls), 1)
        self.assertIn("cohere", calls[0])

    def test_main_answers_without_backup(self):
        with mock.patch.object(ai_reader._http, "post", return_value=reply(200, "fine")):
            self.assertEqual(ai_reader.chat(self.cfg, "p", "x", False)[0], "fine")
        self.assertEqual(ai_reader.fell_back["why"], "")

    def test_both_fail_is_an_error(self):
        with mock.patch.object(ai_reader._http, "post", return_value=reply(503)), mock.patch("ai_reader.time.sleep"):
            with self.assertRaises(ai_reader.AIError):
                ai_reader.chat(self.cfg, "p", "x", False)

    def test_json_mode_refused_returns_nothing_so_the_caller_asks_again(self):
        with mock.patch.object(ai_reader._http, "post", return_value=reply(400)):
            self.assertEqual(ai_reader._chat(self.cfg, "p", "x", True), [])

    def test_conversation_falls_back(self):
        def post(url, **k):
            return reply(500) if "groq" in url else reply(200, "hello")
        with mock.patch.object(ai_reader._http, "post", side_effect=post), mock.patch("ai_reader.ready", return_value=self.cfg):
            self.assertEqual(ai_reader.converse("s", [{"role": "user", "content": "hi"}]), "hello")


if __name__ == "__main__":
    unittest.main()


class SpellOut(unittest.TestCase):
    def test_short_codes_become_full_words(self):
        import explain
        self.assertEqual(explain.spell_out("i HS"), "one at bedtime")
        self.assertEqual(explain.spell_out("prn pain"), "only when needed for pain")
        self.assertEqual(explain.spell_out("In rect, i HS, prn pain."),
                         "In the rectum, one at bedtime, only when needed for pain.")
        self.assertEqual(explain.spell_out("Take with water"), "Take with water")

    def test_reader_never_keeps_the_codes(self):
        import ai_reader
        items = ai_reader.parse_items({"items": [{"medicine": "Cafergot", "frequency": "i HS",
                "timing": "prn pain", "instructions": "In rect, i HS, prn pain.", "written": "Sig: In rect, i HS, prn pain."}]})
        self.assertEqual(items[0]["frequency"], "one at bedtime")
        self.assertEqual(items[0]["timing"], "only when needed for pain")
        self.assertIn("Sig:", items[0]["written"])  # the original line stays as written

    def test_hash_number_is_the_total_not_the_dose(self):
        import ai_reader
        items = ai_reader.parse_items({"items": [{"medicine": "Cafergot", "amount": "#12", "frequency": "i HS"}]})
        self.assertEqual(items[0]["quantity"], "12")
        self.assertEqual(items[0]["amount"], "")
