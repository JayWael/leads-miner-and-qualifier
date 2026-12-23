"""The review signal and the AI screener, with fakes for Gemini and Apify (no network, no cost)."""
import itertools
import json
import os
import unittest

from helpers import FakeApify, FakeScreener, HomeCase

from leadvark import apify, common, db, reviews, screener


def rec(pid, texts, rating=2):
    return {"place_id": pid, "name": pid, "google_reviews": [
        {"text": t, "rating": rating, "when": "3 weeks ago", "published": "2026-11-20"}
        for t in texts]}


class ReviewSignal(HomeCase):
    def test_counts_quotes_and_blank_vs_zero(self):
        s = self.settings()
        recs = [rec("p1", ["Food was fine. Then we saw a mouse near our table."]),
                rec("p2", ["Lovely staff, great risotto."]),             # no keyword: never sent to the AI
                rec("p3", [])]                                             # Google showed no reviews
        scr = FakeScreener()
        report = {}
        reviews.apply(recs, s, scr, None, report)
        self.assertEqual(recs[0]["review_signal"], 1)
        self.assertEqual(recs[0]["review_quote"],
                         '"Then we saw a mouse near our table." (Google review, 2026-11-20)')
        self.assertEqual(recs[1]["review_signal"], 0)                     # checked, none found
        self.assertEqual(recs[2]["review_signal"], 0)
        self.assertEqual(scr.seen, ["Food was fine. Then we saw a mouse near our table."])
        self.assertEqual(report["review_signal"]["with_signal"], 1)

    def test_star_filter(self):
        s = self.settings()
        recs = [rec("p1", ["A mouse ran past, but the chef caught it, five stars for the show!"], rating=5)]
        scr = FakeScreener()
        reviews.apply(recs, s, scr, None, {})
        self.assertEqual(scr.seen, [])                                     # 5 stars is not in [1, 2, 3, 4]
        self.assertEqual(recs[0]["review_signal"], 0)

    def test_hint_is_not_counted_by_default(self):
        s = self.settings()
        recs = [rec("p1", ["Some bug bites after sitting outside. Food ok."])]
        reviews.apply(recs, s, FakeScreener(), None, {})
        self.assertEqual(recs[0]["review_signal"], 0)

    def test_ai_unavailable_leaves_cells_blank(self):
        s = self.settings()
        recs = [rec("p1", ["We saw a mouse."]), rec("p2", ["Lovely staff."])]
        report = {}
        reviews.apply(recs, s, FakeScreener(fail=True), None, report)
        self.assertIsNone(recs[0]["review_signal"])                        # not checked, never "0"
        self.assertEqual(recs[1]["review_signal"], 0)                      # nothing needed the AI: truly checked
        self.assertTrue(any("AI screening not done" in w for w in report["warnings"]))

    def test_a_review_is_screened_once_and_keeps_its_answer(self):
        # A borderline review must keep its first answer: screened again, it may come out differently.
        s = self.settings()
        first = FakeScreener()
        reviews.apply([rec("p1", ["Food was fine. Then we saw a mouse near our table."])], s, first, None, {})
        self.assertEqual(first.calls, 1)
        again = FakeScreener()
        recs = [rec("p1", ["Food was fine. Then we saw a mouse near our table."])]
        report = {}
        reviews.apply(recs, s, again, None, report)
        self.assertEqual(again.calls, 0)                                   # answered from data/screened.json
        self.assertEqual(recs[0]["review_signal"], 1)
        self.assertEqual(recs[0]["review_quote"], '"Then we saw a mouse near our table." (Google review, 2026-11-20)')
        self.assertEqual(report["review_signal"]["reviews_screened"], 1)
        changed = FakeScreener()                                           # a new problem asks again
        reviews.apply([rec("p1", ["Food was fine. Then we saw a mouse near our table."])],
                      self.settings(signals__review_complaints__problem="rats"), changed, None, {})
        self.assertEqual(changed.calls, 1)

    def test_when_the_ai_fails_places_answered_before_stay_checked(self):
        s = self.settings()
        reviews.apply([rec("p1", ["We saw a mouse."])], s, FakeScreener(), None, {})
        recs = [rec("p1", ["We saw a mouse."]), rec("p2", ["A mouse again."])]
        reviews.apply(recs, s, FakeScreener(fail=True), None, {})
        self.assertEqual(recs[0]["review_signal"], 1)
        self.assertIsNone(recs[1]["review_signal"])

    def test_answers_that_came_back_before_a_failure_are_used_and_kept(self):
        s = self.settings()

        class HalfWay(FakeScreener):
            def screen(self, reviews_, problem, levels, on_batch=None):
                done = FakeScreener().screen(reviews_[:1], problem, levels)
                raise screener.ScreenerUnavailable("Gemini did not answer: timed out", partial=done)
        recs = [rec("p1", ["We saw a mouse."]), rec("p2", ["A mouse again."])]
        reviews.apply(recs, s, HalfWay(), None, {})
        self.assertEqual(recs[0]["review_signal"], 1)                     # its batch came back: checked
        self.assertIsNone(recs[1]["review_signal"])                       # never answered: not checked
        self.assertEqual(db.screened_count(), 1)

    def test_old_answers_are_dropped(self):
        s = self.settings()
        db.screened_put({"old": {"answer": "no", "quote": ""}}, "2020-01-01", "2000-01-01")
        reviews.apply([rec("p1", ["We saw a mouse."])], s, FakeScreener(), None, {})
        self.assertEqual(db.screened_get(["old"]), {})
        self.assertEqual(db.screened_count(), 1)

    def test_apify_failure_is_never_read_as_none_found(self):
        s = self.settings(signals__review_complaints__source="apify")

        class Broken(FakeApify):
            def can_spend(self, usd):
                return False, "your Apify cap for this month leaves $0.00"
        recs = [rec("p1", [])]
        report = {}
        reviews.apply(recs, s, FakeScreener(), Broken(), report)
        self.assertIsNone(recs[0]["review_signal"])
        self.assertTrue(any("Apify review search not run" in w for w in report["warnings"]))


class ApifyWaves(HomeCase):
    def test_refused_pass_waits_for_a_second_wave(self):
        cfg = self.settings(signals__review_complaints__source="apify")["signals"]["review_complaints"]
        cfg["keywords"] = ["mouse", "rat"]

        class Client:
            def __init__(self):
                self.started = []

            def can_spend(self, usd):
                return True, ""

            def start(self, actor, payload, cap):
                self.started.append(payload["searchKeyword"])
                if payload["searchKeyword"] == "rat" and self.started.count("rat") == 1:
                    raise common.HttpError(402, "memory limit")
                return {"id": payload["searchKeyword"]}

            def wait(self, run):
                return run

            def finish(self, actor, run):
                return [{"review_id": run["id"], "place_id": "p1", "content": "Saw a %s." % run["id"],
                         "rating": 2, "reviewed_at": "2 months ago",
                         "scraped_at": "2026-12-16T10:00:00Z"}]
        c = Client()
        report = {}
        got = reviews.apify_reviews(["p1"], cfg, "en", c, report)
        self.assertEqual(c.started, ["mouse", "rat", "rat"])
        self.assertEqual(sorted(r["text"] for r in got["p1"]), ["Saw a mouse.", "Saw a rat."])
        self.assertEqual(report["apify_review_errors"], [])
        # Read back from the cache the second time: no new paid run.
        c2 = Client()
        reviews.apify_reviews(["p1"], cfg, "en", c2, {})
        self.assertEqual(c2.started, [])


    def test_a_failed_word_leaves_places_without_a_match_blank(self):
        # One word's search failed (HTTP 500): a place with no match from the other words is "not checked", never 0,
        # nothing is cached, and the report says so.
        s = self.settings(signals__review_complaints__source="apify")
        s["signals"]["review_complaints"]["keywords"] = ["mouse", "rat"]

        class Client:
            def can_spend(self, usd):
                return True, ""

            def start(self, actor, payload, cap):
                if payload["searchKeyword"] == "rat":
                    raise common.HttpError(500, "server error")
                return {"id": payload["searchKeyword"]}

            def wait(self, run):
                return run

            def finish(self, actor, run):
                return [{"review_id": "r1", "place_id": "p1", "content": "We saw a mouse in the kitchen.",
                         "rating": 1, "reviewed_at": "", "scraped_at": ""}]
        recs = [rec("p1", []), rec("p2", [])]
        report = {}
        reviews.apply(recs, s, FakeScreener(), Client(), report)
        self.assertEqual(recs[0]["review_signal"], 1)          # a match found by the word that worked still counts
        self.assertIsNone(recs[1]["review_signal"])            # no match, but "rat" was never searched: blank
        self.assertTrue(any("incomplete" in w for w in report["warnings"]))
        cache = common.data_dir("apify_cache")
        self.assertFalse(os.path.isdir(cache) and os.listdir(cache))                  # nothing cached


    def test_thousands_of_places_are_searched_in_batches_and_a_failed_batch_stays_blank(self):
        s = self.settings(signals__review_complaints__source="apify")
        s["signals"]["review_complaints"]["keywords"] = ["mouse"]
        n = 2 * reviews.PLACES_PER_APIFY_RUN + 50

        class Client:
            def __init__(self):
                self.sizes = []

            def can_spend(self, usd):
                return True, ""

            def start(self, actor, payload, cap):
                self.sizes.append(len(payload["place_ids"]))
                if len(self.sizes) == 2:
                    raise common.HttpError(500, "server error")
                return {"id": str(len(self.sizes)), "ids": payload["place_ids"]}

            def wait(self, run):
                return run

            def finish(self, actor, run):
                return [{"review_id": "r" + run["ids"][0], "place_id": run["ids"][0],
                         "content": "We saw a mouse.", "rating": 1, "reviewed_at": "", "scraped_at": ""}]
        c = Client()
        recs = [rec("p%04d" % i, []) for i in range(n)]
        report = {}
        reviews.apply(recs, s, FakeScreener(), c, report)
        self.assertEqual(c.sizes, [reviews.PLACES_PER_APIFY_RUN, reviews.PLACES_PER_APIFY_RUN, 50])
        first, second, third = (recs[0], recs[reviews.PLACES_PER_APIFY_RUN + 1], recs[-1])
        self.assertEqual(first["review_signal"], 1)
        self.assertEqual(recs[1]["review_signal"], 0)                   # searched, no match: checked
        self.assertIsNone(second["review_signal"])                      # its batch failed: not checked
        self.assertEqual(third["review_signal"], 0)
        self.assertTrue(any("not run for 200 places" in w for w in report["warnings"]))


class Screener(HomeCase):
    def test_quote_is_our_own_sentence_and_daily_limit_moves_to_next_model(self):
        calls = []

        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            calls.append(url)
            if "flash-lite" in url:
                raise common.HttpError(429, "Quota exceeded for metric GenerateRequestsPerDay")
            answer = [{"id": "r1", "answer": "clear", "sentence": 2}, {"id": "r2", "answer": "no", "sentence": 9}]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}
        self.patch(common, "http_json", fake_http)
        self.patch(screener.time, "sleep", lambda s: None)
        scr = screener.Screener("test-key-not-real", daily_cap=50)
        out = scr.screen([{"id": "r1", "text": "Nice room. A cockroach crawled over the bread basket."},
                          {"id": "r2", "text": "Great pasta."}], "pests", {"clear": "x", "hint": "y", "no": "z"})
        self.assertEqual(out["r1"], {"answer": "clear", "quote": "A cockroach crawled over the bread basket."})
        self.assertEqual(out["r2"]["quote"], "")                          # a sentence number that does not exist
        self.assertIn("gemini-flash-latest", calls[-1])
        self.assertIn("gemini-flash-lite-latest", scr.done_for_today)

    def test_paces_requests_and_waits_out_a_per_minute_limit(self):
        # The free tier allows 15 requests a minute. Requests must go out MIN_GAP_SECONDS apart, and a
        # per-minute 429 must be waited out on Flash-Lite, never passed on to Flash (20 requests a DAY).
        clock = {"t": 1000.0}
        sent = []

        def fake_sleep(s):
            clock["t"] += s

        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            sent.append((url, clock["t"]))
            clock["t"] += 1.0                                         # Gemini answers in about a second
            if len(sent) == 2:
                raise common.HttpError(429, "Quota exceeded for metric GenerateRequestsPerMinute")
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            answer = [{"id": i, "answer": "no", "sentence": 0} for i in ids]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}
        self.patch(common, "http_json", fake_http)
        self.patch(screener.time, "sleep", fake_sleep)
        self.patch(screener.time, "monotonic", lambda: clock["t"])
        scr = screener.Screener("test-key-not-real", daily_cap=50)
        revs = [{"id": "r%d" % i, "text": "Lovely food. Clean tables."} for i in range(3 * screener.BATCH)]
        out = scr.screen(revs, "pests", {"clear": "x", "no": "z"})
        self.assertEqual(len(out), len(revs))                         # every review answered
        self.assertTrue(all("flash-lite" in url for url, _ in sent))  # Flash was never used
        starts = [t for _, t in sent]
        for a, b in zip(starts, starts[1:]):
            self.assertGreaterEqual(b - a, screener.MIN_GAP_SECONDS)
        self.assertGreater(sum(screener.RETRY_WAITS), 60)              # the waits outlast one minute window

    def test_a_paid_key_sends_batches_side_by_side_and_counts_every_call(self):
        import threading
        in_flight, most, lock = [0], [0], threading.Lock()

        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            with lock:
                in_flight[0] += 1
                most[0] = max(most[0], in_flight[0])
            __import__("time").sleep(0.05)
            with lock:
                in_flight[0] -= 1
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"id": i, "answer": "no", "sentence": 0} for i in ids])}]}}]}
        self.patch(common, "http_json", fake_http)
        scr = screener.Screener("test-key-not-real", daily_cap=0, per_minute=6000)
        self.assertEqual(scr.workers, screener.MAX_WORKERS)
        revs = [{"id": "r%d" % i, "text": "Fine."} for i in range(10 * screener.BATCH)]
        out = scr.screen(revs, "pests", {"clear": "x", "no": "z"})
        self.assertEqual(len(out), len(revs))
        self.assertGreater(most[0], 1)                                  # several at once
        self.assertEqual(scr.calls, 10)
        from leadvark import costs
        self.assertEqual(costs.gemini_calls_today(), 10)                # no call lost between threads

    def test_a_failure_keeps_the_batches_already_answered(self):
        # A timeout on the third batch must not throw away the two answered ones.
        sent = []

        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            sent.append(url)
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            if "r%d" % (2 * screener.BATCH) in ids:
                raise common.HttpError(0, "TimeoutError: The read operation timed out")
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"id": i, "answer": "no", "sentence": 0} for i in ids])}]}}]}
        self.patch(common, "http_json", fake_http)
        self.patch(screener.time, "sleep", lambda s: None)
        revs = [{"id": "r%d" % i, "text": "Lovely food. Clean tables."} for i in range(3 * screener.BATCH)]
        with self.assertRaises(screener.ScreenerUnavailable) as caught:
            screener.Screener("test-key-not-real", daily_cap=50).screen(revs, "pests", {"clear": "x", "no": "z"})
        self.assertEqual(len(caught.exception.partial), 2 * screener.BATCH)

    def test_one_unreadable_batch_does_not_stop_the_others_and_each_batch_is_handed_over(self):
        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            if "r%d" % screener.BATCH in ids:
                return {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}   # batch 2, always
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"id": i, "answer": "no", "sentence": 0} for i in ids])}]}}]}
        self.patch(common, "http_json", fake_http)
        self.patch(screener.time, "sleep", lambda s: None)
        revs = [{"id": "r%d" % i, "text": "Lovely food. Clean tables."} for i in range(5 * screener.BATCH)]
        handed = []
        with self.assertRaises(screener.ScreenerUnavailable) as caught:
            screener.Screener("test-key-not-real", daily_cap=100).screen(
                revs, "pests", {"clear": "x", "no": "z"}, on_batch=lambda got: handed.append(len(got)))
        self.assertEqual(len(caught.exception.partial), 4 * screener.BATCH)     # batches 1, 3, 4 and 5
        self.assertEqual(handed, [screener.BATCH] * 4)

    def test_answers_are_saved_batch_by_batch(self):
        s = self.settings()
        saved_counts = []

        class Slow(FakeScreener):
            def screen(self, reviews_, problem, levels, on_batch=None):
                first = FakeScreener().screen(reviews_[:1], problem, levels)
                on_batch(first)
                saved_counts.append(db.screened_count())        # saved before the step ends
                return dict(first, **FakeScreener().screen(reviews_[1:], problem, levels))
        recs = [rec("p1", ["We saw a mouse."]), rec("p2", ["A mouse again."])]
        reviews.apply(recs, s, Slow(), None, {})
        self.assertEqual(saved_counts, [1])
        self.assertEqual(db.screened_count(), 2)

    def test_answers_saved_on_the_way_count_when_a_later_batch_fails_oddly(self):
        s = self.settings()

        class Breaks(FakeScreener):
            def screen(self, reviews_, problem, levels, on_batch=None):
                on_batch(FakeScreener().screen(reviews_[:1], problem, levels))
                err = __import__("http.client").client.IncompleteRead(b"half an answ")
                raise err                                  # its "partial" is bytes, not answers
        recs = [rec("p1", ["We saw a mouse."]), rec("p2", ["A mouse again."])]
        report = {}
        reviews.apply(recs, s, Breaks(), None, report)
        out = report["review_signal"]
        self.assertEqual(recs[0]["review_signal"], 1)                  # the batch saved on the way counts
        self.assertIsNone(recs[1]["review_signal"])                    # the failed one is "not checked"
        self.assertEqual((out["checked"], out["not_checked"]), (1, 1))
        self.assertTrue(any("AI screening not done" in w for w in report["warnings"]))

    def test_batches_side_by_side_never_pass_the_daily_cap_together(self):
        import threading
        gate = threading.Event()

        def fake_http(url, body=None, headers=None, retries=3, timeout=60, method=None):
            gate.wait(2)                                   # every worker is in flight before any call is counted
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"id": i, "answer": "no", "sentence": 0} for i in ids])}]}}]}
        self.patch(common, "http_json", fake_http)
        self.patch(screener.time, "sleep", lambda s: None)
        scr = screener.Screener("test-key-not-real", daily_cap=3, per_minute=6000)
        threading.Timer(0.3, gate.set).start()
        revs = [{"id": "r%d" % i, "text": "Fine."} for i in range(10 * screener.BATCH)]
        with self.assertRaises(screener.ScreenerUnavailable):
            scr.screen(revs, "pests", {"clear": "x", "no": "z"})
        from leadvark import costs
        self.assertEqual(costs.gemini_calls_today(), 3)

    def test_side_by_side_batches_stop_soon_when_the_ai_is_down(self):
        sent = []

        def down(url, body=None, headers=None, retries=3, timeout=60, method=None):
            sent.append(1)
            raise common.HttpError(503, "The model is overloaded")
        self.patch(common, "http_json", down)
        self.patch(screener.time, "sleep", lambda s: None)
        scr = screener.Screener("test-key-not-real", daily_cap=0, per_minute=6000)
        revs = [{"id": "r%d" % i, "text": "Fine."} for i in range(200 * screener.BATCH)]
        with self.assertRaises(screener.ScreenerUnavailable):
            scr.screen(revs, "pests", {"clear": "x", "no": "z"})
        # Without the stop: 200 batches x 2 models x 3 tries = 1,200 requests. With it, only the batches already
        # in flight finish their tries.
        self.assertLess(len(sent), 6 * scr.workers * 2)

    def test_side_by_side_batches_skip_a_bad_one_and_stop_after_many(self):
        def unreadable(url, body=None, headers=None, retries=3, timeout=60, method=None):
            return {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        self.patch(common, "http_json", unreadable)
        self.patch(screener.time, "sleep", lambda s: None)
        scr = screener.Screener("test-key-not-real", daily_cap=0, per_minute=6000)
        revs = [{"id": "r%d" % i, "text": "Fine."} for i in range(200 * screener.BATCH)]
        with self.assertRaises(screener.ScreenerUnavailable) as caught:
            scr.screen(revs, "pests", {"clear": "x", "no": "z"})
        self.assertIsInstance(caught.exception, screener.BatchFailed)
        self.assertLess(scr.calls, 200 * 6)                   # stopped well before every batch was tried

    def test_side_by_side_an_unforeseen_error_costs_one_batch_and_a_failed_save_stops_sending(self):
        sent = []

        def odd(url, body=None, headers=None, retries=3, timeout=60, method=None):
            sent.append(1)
            if len(sent) == 3:
                raise TimeoutError("read timed out")            # an error the screener never planned for
            return {"candidates": [{"content": {"parts": [{"text": '["not a dict"]'}]}}]}
        self.patch(common, "http_json", odd)
        self.patch(screener.time, "sleep", lambda s: None)
        scr = screener.Screener("test-key-not-real", daily_cap=0, per_minute=6000)
        revs = [{"id": "r%d" % i, "text": "Fine."} for i in range(50 * screener.BATCH)]
        with self.assertRaises(screener.BatchFailed):
            scr.screen(revs, "pests", {"clear": "x", "no": "z"})      # odd answers: skipped, then the stop
        self.assertLess(len(sent), 50)
        sent.clear()
        nth = itertools.count()

        def fine(url, body=None, headers=None, retries=3, timeout=60, method=None):
            sent.append(1)
            if next(nth):                       # the first answer comes at once, the others after the stop: so a slow PC
                scr._stop.wait(2)               # changes nothing here (answers at a fixed speed let more out on one)
            ids = [line.split()[2].rstrip(":") for line in body["contents"][0]["parts"][0]["text"].splitlines()
                   if line.startswith("Review id ")]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(
                [{"id": i, "answer": "no", "sentence": 0} for i in ids])}]}}]}
        self.patch(common, "http_json", fine)

        def disk_full(got):
            raise OSError(28, "No space left on device")
        scr = screener.Screener("test-key-not-real", daily_cap=0, per_minute=6000)
        with self.assertRaises(OSError):
            scr.screen(revs, "pests", {"clear": "x", "no": "z"}, on_batch=disk_full)
        self.assertLessEqual(len(sent), scr.workers + 1)                # not all 50 batches

    def test_sentences_split_in_scripts_without_spaces(self):
        self.assertEqual(screener.sentences("\u5e97\u54e1\u3055\u3093\u306f\u89aa\u5207\u3067\u3057\u305f\u3002"
                                            "\u30e1\u30cb\u30e5\u30fc\u304c\u65e5\u672c\u8a9e\u3060\u3051\u3067"
                                            "\u3057\u305f\uff01"),
                         ["\u5e97\u54e1\u3055\u3093\u306f\u89aa\u5207\u3067\u3057\u305f\u3002",
                          "\u30e1\u30cb\u30e5\u30fc\u304c\u65e5\u672c\u8a9e\u3060\u3051\u3067\u3057\u305f"
                          "\uff01"])
        self.assertEqual(len(screener.sentences("\u0645\u0637\u0639\u0645 \u0631\u0627\u0626\u0639\u061f "
                                                "\u0644\u0645 \u0646\u0641\u0647\u0645 \u0634\u064a\u0626\u0627.")), 2)
        self.assertEqual(screener.sentences("Rated 3.5 stars. Slow phone."), ["Rated 3.5 stars.", "Slow phone."])
        # No space after "!!": a rant and the phone complaint must still be two sentences.
        self.assertEqual(screener.sentences("Rude staff, never again!!the number never answers. See site.com?id=3"),
                         ["Rude staff, never again!!", "the number never answers.", "See site.com?", "id=3"])
        self.assertEqual(len(screener.sentences("\u0645\u0633\u062a\u062d\u064a\u0644 \u0627\u0631\u062c\u0639!!"
                                                "\u0648\u0631\u0642\u0645 \u062c\u0648\u0627\u0644 \u0645\u0627 \u064a\u0631\u062f")), 2)
        self.assertEqual(len(screener.sentences("\u300c\u7f8e\u5473\u3057\u3044\u3002\u300d\u3068\u8a00\u3063"
                                                "\u305f\u3002\u6b21\u306e\u6587\u3067\u3059\u3002")), 2)

    def test_no_key_is_unavailable(self):
        with self.assertRaises(screener.ScreenerUnavailable):
            screener.Screener("", 50).screen([{"id": "a", "text": "mouse"}], "pests", {"clear": "", "no": ""})


class ApifySpendLocks(HomeCase):
    def test_monthly_cap_blocks_before_any_call(self):
        def no_network(*a, **k):
            raise AssertionError("no call may be made")
        self.patch(common, "http_json", no_network)
        c = apify.Apify("test-token-not-real", {"apify_monthly_usd": 0.0})
        ok, why = c.can_spend(0.05)
        self.assertFalse(ok)
        self.assertIn("cap", why)

    def test_failed_run_raises_and_records_cost(self):
        c = apify.Apify("test-token-not-real", {"apify_monthly_usd": 1.0})
        with self.assertRaises(apify.ApifyError):
            c.finish("x~y", {"id": "r", "status": "FAILED", "usageTotalUsd": 0.02})
        self.assertAlmostEqual(c.spent_this_run(), 0.02)


if __name__ == "__main__":
    unittest.main()
