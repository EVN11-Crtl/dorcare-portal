import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import ai_reader
from test_portal import HealthChatTest, ai_running, answer


class ChatVoiceTest(HealthChatTest):
    def test_a_repeated_reply_is_asked_again_in_new_words(self):
        same = "Pahuway ug inom og tubig. Unsa pa ang imong gibati sa imong ulo karon?"
        fresh = "Salamat sa dugang nga detalye. Gikan sa kahapon ba ang kasakit, o karon lang nagsugod?"
        with ai_running(), mock.patch.object(ai_reader._http, "post",
                                             side_effect=[answer(same), answer(same), answer(fresh)]) as post:
            self.send("Labad akong ulo")
            self.send("Nagsige gihapon ang labad")
        page = self.page()
        self.assertEqual(page.count("Unsa pa ang imong gibati sa imong ulo karon"), 1)
        self.assertIn("Gikan sa kahapon ba ang kasakit", page)
        self.assertEqual(post.call_count, 3)
        temps = [c.kwargs["json"]["temperature"] for c in post.call_args_list]
        self.assertEqual(temps, [0.5, 0.5, 0.7])
        self.assertIn("Do not repeat anything you already said", post.call_args.kwargs["json"]["messages"][0]["content"])

    def test_a_reply_that_keeps_repeating_becomes_a_new_question(self):
        same = "Pahuway ug inom og tubig. Unsa pa ang imong gibati sa imong ulo karon?"
        with ai_running(), mock.patch.object(ai_reader._http, "post", return_value=answer(same)):
            self.send("Labad akong ulo")
            self.send("Wala gihapon")
        self.assertEqual(self.page().count("Unsa pa ang imong gibati sa imong ulo karon"), 1)
        self.assertIn("unsa pa ang bag-o nimong gibati", self.page())

    def test_similarity(self):
        self.assertTrue(__import__("chat").repeats("Rest and drink water today", ["drink water and rest today"]))
        self.assertFalse(__import__("chat").repeats("How long has it lasted", ["drink water and rest today"]))
