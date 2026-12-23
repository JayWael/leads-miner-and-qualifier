"""The second screener, Jev (miner/jev.py): what it is asked, what is kept of its answers, and that it can never cost
more than the user's budget. No network: only the request itself is faked."""
import hashlib
import json
import threading
import time
import unittest

from helpers import HomeCase, SETTINGS

from miner import common, costs, jev, preflight, reviews, screener, settings as settings_mod

LEVELS = {"clear": "They saw a pest.", "hint": "They hint at one.", "no": "Not about pests."}
MOUSE = "Nice room. A mouse ran over the bread basket. We left."


def says(answer, sentence="1", cost=0.00002):
    return {"answers": {"answer": {"type": "choice", "choice": answer},
                        "sentence": {"type": "choice", "choice": sentence}},
            "usage": {"input_tokens": 480, "cost": cost}}


class Jev(HomeCase):
    def setUp(self):
        super().setUp()
        self.sent, self.lock = [], threading.Lock()
        self.patch(time, "sleep", lambda s: None)

    def service(self, answer):
        """`answer(body)` gives the answer or raises, as OpenRouter would."""
        def http(url, body=None, headers=None, retries=3, timeout=60, on_answer=None):
            with self.lock:
                self.sent.append({"url": url, "body": body, "headers": headers})
            got = answer(body)
            if on_answer:
                on_answer()
            return got
        self.patch(common, "http_json", http)

    def ask(self, texts, usd=1.0):
        scr = jev.JevScreener("a-key", usd)
        return scr, scr.screen([{"id": "r%d" % i, "text": t} for i, t in enumerate(texts)], "pests seen", LEVELS)

    def test_one_review_a_request_and_the_quote_is_our_own_sentence(self):
        self.service(lambda body: says("clear", "2") if "mouse" in body["state"] else says("no", "1"))
        scr, out = self.ask([MOUSE, "Great pasta. Lovely staff."])
        self.assertEqual(out, {"r0": {"answer": "clear", "quote": "A mouse ran over the bread basket."},
                               "r1": {"answer": "no", "quote": ""}})
        self.assertEqual((scr.calls, costs.jev_calls(), len(self.sent)), (2, 2, 2))
        self.assertAlmostEqual(costs.jev_spent(), 0.00004)
        body = next(s["body"] for s in self.sent if "mouse" in s["body"]["state"])
        self.assertEqual((body["model"], body["state"]), (jev.MODEL, "Review: " + MOUSE))
        self.assertEqual(body["questions"]["answer"]["criteria"], LEVELS)           # the user's own answers
        self.assertIn("pests seen", body["questions"]["answer"]["instructions"])
        self.assertEqual(list(body["questions"]["sentence"]["criteria"].values()), screener.sentences(MOUSE))

    def test_a_review_of_one_sentence_is_its_own_quote(self):
        self.service(lambda body: {"answers": {"answer": {"choice": "clear"}}, "usage": {"cost": 0.00001}})
        _, out = self.ask(["Mice everywhere"])
        self.assertEqual(out["r0"], {"answer": "clear", "quote": "Mice everywhere"})
        self.assertNotIn("sentence", self.sent[0]["body"]["questions"])

    def test_more_sentences_than_jev_takes(self):
        self.service(lambda body: says("clear", "255"))
        _, out = self.ask([" ".join("Sentence number %d." % i for i in range(1, 400))])
        self.assertEqual(out["r0"]["quote"], "Sentence number 255.")
        self.assertEqual(len(self.sent[0]["body"]["questions"]["sentence"]["criteria"]), 255)

    def test_the_budget_is_never_passed_also_side_by_side(self):
        self.service(lambda body: says("no", cost=0.0001))
        with self.assertRaises(screener.ScreenerUnavailable) as caught:
            self.ask(["We saw it, number %d. Bad." % i for i in range(200)], usd=0.002)
        self.assertLessEqual(costs.jev_spent(), 0.002)
        self.assertGreater(len(caught.exception.partial), 5)                       # what was paid for is kept
        self.assertEqual(len(caught.exception.partial), len(self.sent))
        self.assertIn("Jev budget for this month ($0.00)", str(caught.exception))

    def test_without_a_budget_or_a_key_nothing_is_sent(self):
        self.service(lambda body: says("no"))
        with self.assertRaises(screener.ScreenerUnavailable):
            self.ask([MOUSE], usd=0)
        with self.assertRaises(screener.ScreenerUnavailable):
            jev.JevScreener("", 5).screen([{"id": "a", "text": MOUSE}], "pests", LEVELS)
        self.assertEqual(self.sent, [])

    def test_no_credit_stops_at_once_and_says_so(self):
        def refuse(body):
            raise common.HttpError(402, '{"error":{"message":"Insufficient credits"}}')
        self.service(refuse)
        with self.assertRaises(screener.ScreenerUnavailable) as caught:
            self.ask([MOUSE] * 100)
        self.assertLessEqual(len(self.sent), jev.WORKERS)
        self.assertIn("credit", str(caught.exception))
        self.assertEqual((costs.jev_spent(), costs.jev_calls()), (0, 0))            # an error answer is not billed

    def test_an_unreadable_answer_costs_that_review_only(self):
        self.service(lambda body: says("perhaps") if "odd" in body["state"] else says("clear", "2"))
        with self.assertRaises(screener.BatchFailed) as caught:
            self.ask([MOUSE, "An odd one. Really.", MOUSE])
        self.assertEqual(set(caught.exception.partial), {"r0", "r2"})
        self.assertEqual(sum("odd" in s["body"]["state"] for s in self.sent), 2)    # asked once more, then left

    def test_what_an_unclear_answer_cost_is_counted_at_the_most_it_can_be(self):
        def slow(body):
            exc = common.HttpError(0, "timed out")
            exc.maybe_sent = True
            raise exc
        for answer in (lambda body: says("clear", "2", cost=None), lambda body: says("clear", "2", cost=float("nan")),
                       lambda body: dict(says("clear", "2"), usage="free"), slow):
            before, tries = costs.jev_spent(), len(self.sent)
            self.service(answer)
            try:
                self.ask([MOUSE])
            except screener.ScreenerUnavailable:
                pass
            each = (costs.jev_spent() - before) / (len(self.sent) - tries)
            self.assertGreater(each, 0.00001)
            self.assertLess(each, 0.001)

    def test_a_spending_record_from_before_jev(self):
        costs.save({"version": 1, "places": {}, "apify": {}, "gemini": {}})
        self.assertEqual((costs.jev_spent(), costs.jev_calls()), (0, 0))
        costs.add_jev(0.0000123)
        costs.add_jev(0.0000123)
        self.assertAlmostEqual(costs.jev_spent(), 0.0000246, places=9)              # not rounded away

    def test_switching_the_screener_asks_again_and_geminis_saved_answers_stay_valid(self):
        cfg = {"problem": "pests", "levels": LEVELS, "screener": "gemini"}
        before = json.dumps(["pests", LEVELS, screener.sentences(MOUSE)], sort_keys=True, ensure_ascii=False)
        self.assertEqual(reviews.screen_key(MOUSE, cfg),
                         hashlib.sha1(before.encode("utf-8"), usedforsecurity=False).hexdigest()[:24])
        self.assertNotEqual(reviews.screen_key(MOUSE, cfg), reviews.screen_key(MOUSE, dict(cfg, screener="jev")))


class Choice(HomeCase):
    def settings(self, name, usd=0.0):
        raw = json.loads(json.dumps(SETTINGS))
        raw["signals"]["review_complaints"]["screener"] = name
        raw.setdefault("budgets", {})["jev_monthly_usd"] = usd
        return settings_mod.load(raw)

    def test_the_settings_choose_and_gemini_is_the_default(self):
        self.assertIs(type(screener.make(settings_mod.load(SETTINGS))), screener.Screener)
        self.assertIs(type(screener.make(self.settings("jev", 1))), jev.JevScreener)

    def test_jev_needs_a_budget_the_user_named(self):
        self.assertEqual(settings_mod.problems(self.settings("jev", 1)), [])
        self.assertIn("jev_monthly_usd", " ".join(settings_mod.problems(self.settings("jev"))))
        self.assertIn("must be gemini or jev", " ".join(settings_mod.problems(self.settings("gpt"))))

    def service(self, answer):
        def http(url, body=None, headers=None, retries=3, timeout=60):
            if isinstance(answer, int):
                raise common.HttpError(answer, "no")
            return {"data": answer}
        self.patch(common, "http_json", http)

    def test_the_check_names_the_chosen_screeners_key(self):
        name = "OpenRouter key (AI screener Jev)"
        self.write_settings(self.settings("jev", 1))
        found = {n: state for n, state, _ in preflight.checks()}
        self.assertEqual((found[name], "Gemini key (AI screener)" in found), ("MISSING", False))
        self.write_key("openrouter")
        for answer, state, words in ((dict(limit_remaining=None), "READY", "no spending limit"),
                                     (dict(limit_remaining=0.75), "READY", "$0.75 left"),
                                     (dict(limit_remaining=0), "BROKEN", "used up"),
                                     (401, "BROKEN", "did not accept"), (500, "BROKEN", "HTTP 500")):
            self.service(answer)
            got = {n: (st, note) for n, st, note in preflight.checks()}[name]
            self.assertEqual(got[0], state)
            self.assertIn(words, got[1])


if __name__ == "__main__":
    unittest.main()
