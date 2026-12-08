import unittest
from unittest import mock

import ai_reader

CFG = {"url": "https://g/x", "host": ai_reader.GEMINI_HOST, "provider": "Google Gemini", "key": "k", "model": "m",
       "timeout": 5, "effort": "low", "vote": True, "vote_timeout": 5,
       "backup": {"url": "https://q/x", "host": "api.groq.com", "provider": "Groq", "key": "k", "model": "m", "timeout": 5},
       "tiebreak": {"url": "https://m/x", "host": "api.mistral.ai", "provider": "Mistral", "key": "k", "model": "m", "timeout": 5}}


def item(medicine="Amoxicillin", dosage="500 mg", frequency="three times a day", duration="7 days", **more):
    return {"medicine": medicine, "dosage": dosage, "frequency": frequency, "duration": duration, "unclear": False, **more}


def reading(*items):
    return {"transcription": "x", "items": [dict(i) for i in items]}


class Vote(unittest.TestCase):
    def run_read(self, answers, tiebreak=True):
        """answers: provider name -> items list, or an AIError message."""
        cfg = dict(CFG, tiebreak=CFG["tiebreak"] if tiebreak else None)

        def fake(c, image, as_json):
            got = answers[c["provider"]]
            if isinstance(got, str):
                raise ai_reader.AIError(f"{c['provider']} {got}")
            return [__import__("json").dumps(reading(*got))]

        with mock.patch("ai_reader.settings", return_value=cfg), mock.patch("ai_reader.problem", return_value=""), \
                mock.patch("ai_reader.image_data", return_value="x"), \
                mock.patch("ai_reader._chat", side_effect=lambda c, p, i, j: fake(c, i, j)) as chat:
            return ai_reader.read_prescription("photo.jpg"), chat

    def test_agree_without_third(self):
        out, chat = self.run_read({"Google Gemini": [item()], "Groq": [item(frequency="3 times a day")],
                                   "Mistral": "should not be asked"})
        self.assertEqual(chat.call_count, 2)
        self.assertFalse(out["items"][0]["unclear"])
        self.assertEqual(ai_reader.votes["readers"], ["Google Gemini", "Groq"])

    def test_third_settles_by_majority(self):
        out, _ = self.run_read({"Google Gemini": [item(dosage="500 mg")], "Groq": [item(dosage="250 mg")],
                                "Mistral": [item(dosage="250 mg")]})
        self.assertEqual(out["items"][0]["dosage"], "250 mg")
        self.assertFalse(out["items"][0]["unclear"])

    def test_no_majority_is_unclear(self):
        out, _ = self.run_read({"Google Gemini": [item(dosage="500 mg")], "Groq": [item(dosage="250 mg")],
                                "Mistral": [item(dosage="100 mg")]})
        self.assertTrue(out["items"][0]["unclear"])
        self.assertEqual(out["items"][0]["disputed"], ["dosage"])

    def test_disagree_without_third_is_unclear(self):
        out, _ = self.run_read({"Google Gemini": [item(duration="7 days")], "Groq": [item(duration="5 days")]},
                               tiebreak=False)
        self.assertTrue(out["items"][0]["unclear"])
        self.assertIn("no third reader", ai_reader.votes["tiebreak"])

    def test_one_reader_fails_other_is_used(self):
        out, _ = self.run_read({"Google Gemini": "free limit reached. Try again later.", "Groq": [item()]})
        self.assertEqual(out["items"][0]["medicine"], "Amoxicillin")
        self.assertIn("free limit", ai_reader.fell_back["why"])

    def test_both_fail(self):
        with self.assertRaisesRegex(ai_reader.AIError, "Groq"):
            self.run_read({"Google Gemini": "answered 503.", "Groq": "took longer"})

    def test_medicine_only_one_found_needs_third(self):
        out, _ = self.run_read({"Google Gemini": [item(), item("Paracetamol", "500 mg")], "Groq": [item()],
                                "Mistral": [item()]})
        para = [i for i in out["items"] if i["medicine"] == "Paracetamol"][0]
        self.assertTrue(para["unclear"])
        self.assertIn("did not agree", " ".join(ai_reader.check_items([para], "ai")[0]["warnings"]) or "did not agree")

    def test_settings_third_reader(self):
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "MISTRAL_API_KEY": "m"}):
            cfg = ai_reader.settings()
        self.assertTrue(cfg["vote"])
        self.assertEqual(cfg["tiebreak"]["provider"], "Mistral")

    def test_canon(self):
        self.assertEqual(ai_reader.canon("Three times a day"), ai_reader.canon("3 times a day"))
        self.assertNotEqual(ai_reader.canon("500 mg"), ai_reader.canon("250 mg"))


if __name__ == "__main__":
    unittest.main()


class Order(unittest.TestCase):
    def cfg(self, **env):
        base = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "MISTRAL_API_KEY": "m"}
        with mock.patch.dict("os.environ", {**base, **env}):
            return ai_reader.settings()

    def test_default_order(self):
        cfg = self.cfg()
        self.assertEqual((cfg["provider"], cfg["backup"]["provider"], cfg["tiebreak"]["provider"]),
                         ("Google Gemini", "Groq", "Mistral"))

    def test_gemini_last(self):
        cfg = self.cfg(AI_ORDER="groq,mistral,gemini")
        self.assertEqual((cfg["provider"], cfg["backup"]["provider"], cfg["tiebreak"]["provider"]),
                         ("Groq", "Mistral", "Google Gemini"))

    def test_two_services_fallback_order(self):
        cfg = self.cfg(AI_ORDER="groq,gemini", MISTRAL_API_KEY="", AI_VOTE="off")
        self.assertEqual((cfg["provider"], cfg["backup"]["provider"], cfg["tiebreak"]), ("Groq", "Google Gemini", None))
        self.assertFalse(cfg["vote"])


class Named(unittest.TestCase):
    def test_third_reader_named_by_its_address(self):
        env = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "THIRD_API_KEY": "c",
               "THIRD_API_URL": "https://api.cohere.ai/compatibility/v1", "THIRD_MODEL": "command-a-vision-07-2025"}
        with mock.patch.dict("os.environ", env):
            cfg = ai_reader.settings()
        self.assertEqual(cfg["tiebreak"]["provider"], "Cohere")
        self.assertEqual(cfg["tiebreak"]["model"], "command-a-vision-07-2025")


class NothingInvented(Vote):
    def test_detail_only_one_reader_gave_is_dropped(self):
        out, chat = self.run_read({"Google Gemini": [item()],
                                   "Groq": [item(route="by mouth", timing="after meals", quantity="21 capsules")]},
                                  tiebreak=False)
        got = out["items"][0]
        self.assertEqual((got["route"], got["timing"], got["quantity"]), ("", "", ""))
        self.assertFalse(got["unclear"])

    def test_detail_both_gave_is_kept(self):
        out, _ = self.run_read({"Google Gemini": [item(route="by mouth")], "Groq": [item(route="By mouth")]},
                               tiebreak=False)
        self.assertEqual(out["items"][0]["route"], "by mouth")

    def test_key_value_only_one_found_goes_to_third(self):
        out, chat = self.run_read({"Google Gemini": [item(duration="")], "Groq": [item(duration="7 days")],
                                   "Mistral": [item(duration="7 days")]})
        self.assertEqual(out["items"][0]["duration"], "7 days")
        self.assertFalse(out["items"][0]["unclear"])


class GroqTwoModels(unittest.TestCase):
    def test_groq_backup_without_gemini(self):
        env = {"GROQ_API_KEY": "q", "THIRD_API_KEY": "q", "THIRD_API_URL": "https://api.groq.com/openai/v1",
               "THIRD_MODEL": "meta-llama/llama-4-scout-17b-16e-instruct", "AI_ORDER": "groq,mistral", "AI_VOTE": "off",
               "GEMINI_API_KEY": ""}
        with mock.patch.dict("os.environ", env):
            cfg = ai_reader.settings()
        self.assertEqual(cfg["provider"], "Groq")
        self.assertEqual(cfg["backup"]["model"], "meta-llama/llama-4-scout-17b-16e-instruct")
        self.assertFalse(cfg["vote"])
        self.assertIsNone(cfg["tiebreak"])
