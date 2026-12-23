"""A whole run, offline: the sweep, websites, reviews, validation, the CSV, the ledger, the estimate, the daily
wrapper. Google, Gemini and the websites are fakes; nothing leaves the PC."""
import copy
import csv
import os
import threading
import time
import unittest
from collections import Counter

import leadvark
from helpers import SETTINGS, FakeScreener, HomeCase, fake_fetch, fixture, places_fixture

from leadvark import (common, daily, db, estimate, geo, jev, known, leadnorm, output, places, run, screener,
                   settings as settings_mod, sweep, website)


class FakeGoogle:
    """search_box stand-in: every square returns the fixture places (or `full` = 60 places for one square)."""

    def __init__(self, full_square=None):
        self.calls = []
        self.full_square = full_square

    def __call__(self, key, box, category, settings, mask_name="atmosphere", max_pages=3):
        from leadvark import costs
        self.calls.append((sweep.sq_id(box), mask_name))
        costs.add_places(places.SKU_OF_MASK[mask_name], 1)
        if self.full_square and sweep.sq_id(box) == self.full_square:
            return [dict(places_fixture()[0], id="ChIJfull%02d" % i,
                         internationalPhoneNumber="+44 161 496 07%02d" % i,
                         displayName={"text": "Full Square Diner %d" % i}) for i in range(60)], 3
        return copy.deepcopy(places_fixture()), 1


class WholeRun(HomeCase):
    def setUp(self):
        super().setUp()
        self.write_key("places")
        self.google = FakeGoogle()
        self.patch(places, "search_box", self.google)
        self.screener = FakeScreener()
        self.patch(screener, "Screener", lambda key, cap, **kw: self.screener)
        pages = {"https://harbourlane.example/": ("https://harbourlane.example/", fixture("site_good_home.html")),
                 "https://harbourlane.example/contact-us": ("https://harbourlane.example/contact-us",
                                                            fixture("site_good_contact.html"))}
        self.patch(website, "_fetch", fake_fetch(pages))
        self.patch(website, "allowed_by_robots", lambda url, cache: True)    # robots.txt has its own tests
        self.patch(website, "mx_status", lambda domain, cache=None: "ok")

    def raw(self, **kw):
        raw = copy.deepcopy(SETTINGS)
        raw["leads"].update(kw)
        return raw

    def test_a_dry_run_leaves_a_stopped_runs_list_alone_and_count_is_limited(self):
        common.save_json(run.todays_run_file(), {"place_ids": ["kept-for-resume"]})
        run.run(count=5, dry_run=True, raw_settings=self.raw())
        self.assertEqual(common.load_json(run.todays_run_file(), {})["place_ids"], ["kept-for-resume"])
        before = len(self.google.calls)
        rec = run.run(count=50000, raw_settings=self.raw())
        self.assertIn("--count must be from 1 to 10000", rec["stopped"])
        self.assertEqual(len(self.google.calls), before)                 # nothing searched

    def test_two_listings_of_one_business_cost_one_place_in_the_count(self):
        # Google lists a hotel and the bar inside it on one phone: both pass the free rules. The run must keep one
        # (the busier listing), still deliver the count asked for, and say so honestly.
        def with_twin(key, box, category, s, mask_name="atmosphere", max_pages=3):
            found, pages = self.google(key, box, category, s, mask_name, max_pages)
            bar = dict(copy.deepcopy(found[0]), id="ChIJfixtureBAR", userRatingCount=30,
                       displayName={"text": "The Harbour Lane Bar"})
            return found + [bar], pages
        self.patch(places, "search_box", with_twin)
        rec = run.run(count=2, dry_run=True, raw_settings=self.raw(min_reviews=10))
        self.assertEqual(rec["built"], 2, rec["report"])
        self.assertIn("New leads: 2 found and checked", rec["report"])
        self.assertFalse(any("the same business as" in w for w in rec["warnings"]), rec["warnings"])
        pool = sweep._Pool()
        pool.add([{"place_id": "bar", "category_key": "c", "reviews": 30, "idents": ["tel:+441614960101"]}])
        pool.add([{"place_id": "hotel", "category_key": "c", "reviews": 212, "idents": ["tel:+441614960101"]}])
        pool.add([{"place_id": "bar2", "category_key": "c", "reviews": 5, "idents": ["tel:+441614960101"]}])
        self.assertEqual(list(pool.entries), ["hotel"])
        self.assertEqual(pool.per_cat["c"], 1)

    def test_a_circle_across_the_180_degree_line_is_named_too(self):
        raw = self.raw()
        raw["area"]["areas"] = [{"name": "Taveuni circle", "center": [-16.85, 179.98], "radius_km": 10}]
        rec = run.run(count=5, raw_settings=raw)
        self.assertTrue(any("crosses the 180" in w for w in rec["warnings"]), rec["report"])
        self.assertEqual(self.google.calls, [])

    def test_an_area_across_the_180_degree_line_is_named_not_called_searched(self):
        raw = self.raw()
        raw["area"]["areas"] = [{"name": "Taveuni, Fiji"}]
        self.patch(places, "area_viewport", lambda *a, **k: {
            "viewport": {"low": {"latitude": -17.0, "longitude": 179.8},
                         "high": {"latitude": -16.6, "longitude": -179.8}}, "matched": "Taveuni", "types": []})
        rec = run.run(count=5, raw_settings=raw)
        self.assertTrue(any("crosses the 180" in w for w in rec["warnings"]), rec["report"])

    def test_a_damaged_resume_list_is_searched_again_and_settings_errors_read_plainly(self):
        with open(run.todays_run_file(), "w", encoding="utf-8") as fh:
            fh.write('{"place_ids": ["half')
        rec = run.run(count=5, resume=True, raw_settings=self.raw())
        self.assertEqual(rec["written"], 2, rec["report"])
        self.assertTrue(os.path.exists(run.todays_run_file() + ".damaged"))
        with open(settings_mod.path(), "w", encoding="utf-8") as fh:
            fh.write('{"leads": {"per_run": 5,}}')                # a trailing comma, typed by hand
        with self.assertRaises(SystemExit) as caught:
            settings_mod.load()
        self.assertIn("settings.json could not be read", str(caught.exception))

    def test_a_search_google_cut_short_is_retried_for_the_rest_only(self):
        answered = []

        def first_square_only(key, box, category, s, mask_name="atmosphere", max_pages=3):
            if answered:
                raise places.PlacesError("Google did not answer (HTTP 503): busy")
            answered.append(1)
            return self.google(key, box, category, s, mask_name, max_pages)
        self.patch(places, "search_box", first_square_only)
        raw = self.raw()
        raw["area"]["areas"][0]["radius_km"] = 8                 # several squares, so the failures come after a find
        rec = run.run(count=5, raw_settings=raw)
        self.assertEqual(rec["written"], 2, rec["report"])
        self.assertIn("found 2 of the 5 new places asked for", rec.get("stopped", ""))
        self.assertFalse(any(k in rec["stopped"] for k in daily.NO_RETRY))       # `daily` tries again
        self.assertFalse(common.load_json(run.todays_run_file(), {})["complete"])
        self.patch(places, "search_box", self.google)                             # Google is back
        again = run.run(count=5, resume=True, raw_settings=raw)
        self.assertEqual(again["asked_after_earlier_attempts"], 3)               # the 2 written count toward today
        self.assertNotIn("resumed", again["discovery"].get("stop_reason", ""))   # it searched again
        ids = [k["place_id"] for k in output.CsvOutput().read_keys()]
        self.assertEqual(len(ids), len(set(ids)))                                 # nothing written twice
        self.assertFalse(again.get("stopped"), again["report"])

    def test_dry_run_writes_nothing_then_real_run_writes_and_never_pays_twice(self):
        rec = run.run(count=5, dry_run=True, raw_settings=self.raw())
        self.assertFalse(rec.get("stopped"), rec["report"])
        self.assertEqual(rec["written"], 0)
        self.assertEqual(rec["built"], 2)                 # the Irish cafe and the closed tearoom are filtered out
        self.assertFalse(os.path.exists(output.CsvOutput().path))
        self.assertTrue(rec["preview_file"].endswith(".xlsx"))           # opens right in Excel (output.py)
        self.assertEqual(len(output.ExcelOutput(rec["preview_file"]).read_keys()), 2)
        self.assertEqual(set(rec["preview"][0]), set(leadnorm.COLUMNS))  # Claude reads every column from the record
        self.assertIn("Google searches this run: ", rec["report"])
        self.assertEqual(rec["version"], leadvark.__version__)              # bug reports say which code ran
        # The newest file in data\runs is the run record, never the --resume file.
        newest = sorted(f for f in os.listdir(common.data_dir("runs")) if f.endswith(".json"))[-1]
        self.assertTrue(newest.endswith("-dry.json"), newest)
        searches_after_dry = len(self.google.calls)

        rec = run.run(count=5, raw_settings=self.raw())
        self.assertFalse(rec.get("stopped"), rec["report"])
        self.assertEqual(rec["written"], 2)
        self.assertEqual(len(self.google.calls), searches_after_dry)   # the dry run's finds are reused, not re-bought
        keys = output.CsvOutput().read_keys()
        self.assertEqual({k["place_id"] for k in keys}, {"ChIJfixture0001", "ChIJfixture0002"})
        bistro = [r for r in rec["preview"]] if rec.get("preview") else None
        self.assertIsNone(bistro)                          # a real run has no preview

        # The row itself: review signal, quote, email, website signal, hours.
        import csv
        with open(output.CsvOutput().path, encoding="utf-8-sig", newline="") as fh:
            rows = {r["Place ID"]: r for r in csv.DictReader(fh)}
        b = rows["ChIJfixture0001"]
        self.assertEqual(b["Review Signal"], "1")
        self.assertIn("mouse", b["Review Quote"])
        self.assertEqual(b["Email"], "bookings@harbourlane.example")
        self.assertEqual(b["Hours Closed / Week"], "108.0")
        self.assertEqual(b["Website Signals"], "None found")          # the page says "booking form"
        self.assertEqual(rows["ChIJfixture0002"]["Website Signals"], "No website of its own")
        self.assertIn("visits customers", rows["ChIJfixture0002"]["Flags"])

        # Third run: everything known, nothing new; the report says so honestly.
        rec = run.run(count=5, raw_settings=self.raw())
        self.assertEqual(rec["written"], 0)
        self.assertIn("nothing new to add", rec["report"])

    def test_full_square_splits_into_four(self):
        s = settings_mod.load(self.raw())
        vp = sweep.circle_viewport(s["area"]["areas"][0]["center"], 2)
        first = sorted(sweep.roots_for(vp), key=lambda q: (q["lat"] + 0.05 - 53.4808) ** 2
                       + (q["lng"] + 0.05 + 2.2426) ** 2)[0]
        self.google.full_square = sweep.sq_id(first)
        report = {}
        k = known.load(output.CsvOutput())
        sweep.discover(s, "test-key-not-real", k, 200, report, max_requests=8)
        state = sweep.load_sweep()["squares"][sweep.category_key(s["categories"][0])]
        self.assertTrue(state[sweep.sq_id(first)]["split"])
        for child in sweep.children(first):
            self.assertIn(sweep.sq_id(child), state)

    def test_area_rule_skips_far_places_and_squares_outside(self):
        # Places several km outside a 3 km circle must not become leads, and split squares lying wholly outside the
        # circle must not be searched.
        s = settings_mod.load(self.raw())
        far = dict(places_fixture()[0], id="ChIJfar0001", displayName={"text": "Far Away Grill"},
                   internationalPhoneNumber="+44 161 496 0999", location={"latitude": 53.4808, "longitude": -2.34})
        first = "53.4000,-2.3000,0.1000"
        google = self.google

        def search(key, box, category, settings, mask_name="atmosphere", max_pages=3):
            found, n = google(key, box, category, settings, mask_name, max_pages)
            return found + [far], n
        self.patch(places, "search_box", search)
        google.full_square = first
        report = {}
        got = sweep.discover(s, "test-key-not-real", known.load(output.CsvOutput()), 200, report, max_requests=10)
        self.assertTrue(db.has_place("ChIJfar0001"))                       # kept: widening the area costs nothing
        self.assertNotIn("ChIJfar0001", {r["place_id"] for r in got})
        self.assertEqual(report["not_candidates_by_reason"].get("outside your area"), 1)
        self.assertIn("ChIJfixture0002", {r["place_id"] for r in got})     # visits customers: kept wherever it is
        circle = sweep.area_shapes(s, sweep.load_sweep())[0]
        searched = [sq for sq, _ in google.calls]
        outside = [c for c in sweep.children(sweep.make_sq(53.4, -2.3, 0.1)) if not geo.touches(circle, c)]
        self.assertTrue(outside)                                            # the test means something
        for c in outside:
            self.assertNotIn(sweep.sq_id(c), searched)
        for sq_text in searched:
            lat, lng, step = (float(x) for x in sq_text.split(","))
            self.assertTrue(geo.touches(circle, {"lat": lat, "lng": lng, "step": step}), sq_text)

    def test_every_category_gets_its_share(self):
        # One busy category (restaurants, thousands of reviews each) must not fill every run while the user's other
        # categories (cafes, takeaways) are never searched.
        from leadvark import costs
        raw = self.raw()
        raw["categories"] = [{"label": "Restaurant", "included_type": "restaurant", "query": "restaurant"},
                             {"label": "Cafe", "included_type": "cafe", "query": "cafe"}]
        base = places_fixture()[0]
        asked = []

        def search(key, box, category, settings, mask_name="atmosphere", max_pages=3):
            costs.add_places(places.SKU_OF_MASK[mask_name], 1)
            kind = category["query"]
            asked.append(kind)
            n, reviews, digit = (8, 900, 1) if kind == "restaurant" else (3, 40, 2)
            return [dict(base, id="ChIJ%s%02d" % (kind, i), internationalPhoneNumber="+44 161 496 %d%03d" % (digit, i),
                         displayName={"text": "%s place %d" % (kind.title(), i)}, userRatingCount=reviews - i,
                         websiteUri="https://%s-place-%d.example" % (kind, i))
                    for i in range(n)], 1
        self.patch(places, "search_box", search)
        got = sweep.discover(settings_mod.load(raw), "test-key-not-real", known.load(output.CsvOutput()), 4, {},
                             max_requests=10)
        self.assertIn("cafe", asked)
        self.assertEqual([r["category"] for r in got], ["Restaurant", "Cafe", "Restaurant", "Cafe"])
        self.assertEqual(got[0]["reviews"], 900)                              # busiest first within a category

    def test_a_place_whose_stored_review_matches_goes_first(self):
        # Stored places with the signal must come before new ones without it.
        raw = self.raw()
        raw["categories"] = [{"label": "Cafe", "included_type": "cafe", "query": "cafe"}]
        raw["signals"]["review_complaints"].update(on=True, keywords=["erreichbar"], stars=[1, 2, 3, 4])
        s = settings_mod.load(raw)
        key = sweep.category_key(s["categories"][0])

        def place(name, reviews, *said):
            return {"name": name, "category_key": key, "reviews": reviews, "google_reviews": list(said)}
        recs = [place("Busy, nothing said", 900, {"rating": 2, "text": "Too loud."}),
                place("Quiet, praised", 100, {"rating": 5, "text": "Immer erreichbar, super!"}),   # 5 stars: no
                place("Small, unreachable", 40, {"rating": 1, "text": "Niemand erreichbar, nie wieder."})]
        self.assertEqual([r["name"] for r in sweep.mixed(recs, s)],
                         ["Small, unreachable", "Busy, nothing said", "Quiet, praised"])
        s["signals"]["review_complaints"]["on"] = False                    # the review signal is off: busiest first
        self.assertEqual([r["name"] for r in sweep.mixed(recs, s)][0], "Busy, nothing said")

    def test_a_category_that_runs_out_leaves_room_for_the_others(self):
        raw = self.raw()
        raw["categories"] = [{"label": "Restaurant", "included_type": "restaurant", "query": "restaurant"},
                             {"label": "Cafe", "included_type": "cafe", "query": "cafe"}]
        base = places_fixture()[0]

        def search(key, box, category, settings, mask_name="atmosphere", max_pages=3):
            from leadvark import costs
            costs.add_places(places.SKU_OF_MASK[mask_name], 1)
            if category["query"] == "cafe":
                return [], 1                                                  # no cafes anywhere
            return [dict(base, id="ChIJr%02d" % i, internationalPhoneNumber="+44 161 496 3%03d" % i,
                         displayName={"text": "Diner %d" % i}, userRatingCount=500 - i,
                         websiteUri="https://diner-%d.example" % i) for i in range(8)], 1
        self.patch(places, "search_box", search)
        got = sweep.discover(settings_mod.load(raw), "test-key-not-real", known.load(output.CsvOutput()), 4, {},
                             max_requests=10)
        self.assertEqual([r["category"] for r in got], ["Restaurant"] * 4)

    def test_changed_radius_moves_the_search(self):
        k = known.load(output.CsvOutput())
        sweep.discover(settings_mod.load(self.raw()), "test-key-not-real", k, 1, {}, max_requests=2)
        raw = self.raw()
        raw["area"]["areas"][0]["radius_km"] = 4
        s = settings_mod.load(raw)
        sweep.discover(s, "test-key-not-real", k, 1, {}, max_requests=2)
        self.assertEqual(sweep.load_sweep()["areas"]["Central Manchester"]["viewport"],
                         sweep.circle_viewport(s["area"]["areas"][0]["center"], 4))

    def test_budget_used_up_stops_before_searching(self):
        from leadvark import costs
        costs.add_places("atmosphere", 950)
        rec = run.run(count=5, raw_settings=self.raw())
        self.assertEqual(self.google.calls, [])
        self.assertIn("budget is used up", rec["report"])

    def test_a_full_sheet_stops_before_any_spend_and_a_nearly_full_one_takes_what_fits(self):
        class Sheet(output.CsvOutput):
            label = "Google Sheet"

            def __init__(self, left):
                super().__init__()
                self.left = left

            def rows_left(self):
                return self.left
        rec = run.run(count=5, raw_settings=self.raw(), out=Sheet(0))
        self.assertIn("Google Sheet is full", rec["stopped"])
        self.assertEqual(self.google.calls, [])
        rec = run.run(count=5, raw_settings=self.raw(), out=Sheet(1))
        self.assertLessEqual(rec["written"], 1)
        self.assertTrue(any("room for 1 more" in w for w in rec["warnings"]))
        rec = run.run(count=5, raw_settings=self.raw(), out=Sheet(None))        # a script from before version 2
        self.assertTrue(any("out of date" in w for w in rec["warnings"]))

    def test_unreadable_output_stops_before_any_spend(self):
        class Broken(output.CsvOutput):
            def iter_keys(self):
                raise output.OutputError("the sheet's script did not answer (HTTP 500)")
        rec = run.run(count=5, raw_settings=self.raw(), out=Broken())
        self.assertIn("nothing was spent", rec["stopped"])
        self.assertEqual(self.google.calls, [])

    def test_places_from_a_half_read_square_are_kept(self):
        # Page 1 answered (and was paid for), page 2 failed: page 1's places are kept, the square stays open.
        def half(key, box, cat, s, mask_name=None, max_pages=3):
            err = places.PlacesError("Google is busy (HTTP 503)")
            err.partial = (places_fixture()[:2], 1)
            raise err
        self.patch(places, "search_box", half)
        run.run(count=5, dry_run=True, raw_settings=self.raw())
        self.assertEqual(db.count_places(), 2)
        squares = sweep.load_sweep()["squares"]
        self.assertFalse(any(v.get("state") == "done" for cat in squares.values() for v in cat.values()))

    def test_an_outage_stops_the_search_after_a_few_failures_and_the_day_is_retried(self):
        asked = []

        def down(key, box, cat, s, mask_name=None, max_pages=3):
            asked.append(box)
            raise places.PlacesError("Google did not answer (HTTP 503): busy", counted=True)
        self.patch(places, "search_box", down)
        raw = self.raw()
        raw["area"]["areas"][0]["radius_km"] = 40                # far more squares than the limit
        rec = run.run(count=5, raw_settings=raw)
        self.assertEqual(len(asked), sweep.MAX_FAILURES_IN_A_ROW)
        self.assertIn("did not answer 5 searches in a row", rec["stopped"])
        self.assertFalse(any(k in rec["stopped"] for k in daily.NO_RETRY))     # daily tries again later
        self.assertNotIn("every square", rec["report"])
        # Each failed request went into the month's count, and the report shows the same number.
        self.assertEqual(sum(rec["discovery"]["requests_this_run"].values()), sweep.MAX_FAILURES_IN_A_ROW)

    def test_a_few_unanswered_squares_are_not_called_all_searched(self):
        seen = []

        def flaky(key, box, cat, s, mask_name=None, max_pages=3):
            seen.append(sweep.sq_id(box))
            if seen[-1] == seen[0]:                              # one square never answers; the rest do
                raise places.PlacesError("Google did not answer (HTTP 503): busy", counted=True)
            return [], 1
        self.patch(places, "search_box", flaky)
        raw = self.raw()
        raw["area"]["areas"][0]["radius_km"] = 15
        rec = run.run(count=5, raw_settings=raw)
        self.assertGreater(len(set(seen)), 1)
        self.assertIn("1 square could not be searched this time", rec.get("stopped", ""), rec["report"])
        self.assertNotIn("every square in reach has been searched", rec["report"])

    def test_a_day_that_met_an_outage_searches_again_at_its_next_firing(self):
        # Firing 1: Google down, the run stops; firing 2 (resume): Google back, it must search, not reuse nothing.
        import contextlib
        import io
        from leadvark import selftest
        self.patch(selftest, "run_checks", lambda need_settings=True: [])
        state = {"down": True, "calls": 0}

        def search(key, box, cat, s, mask_name=None, max_pages=3):
            state["calls"] += 1
            if state["down"]:
                raise places.PlacesError("Google did not answer (HTTP 503): busy", counted=True)
            return self.google(key, box, cat, s, mask_name, max_pages)
        self.patch(places, "search_box", search)
        raw = self.raw()
        raw["area"]["areas"][0]["radius_km"] = 40
        self.write_settings(raw)
        with contextlib.redirect_stdout(io.StringIO()):
            daily.main()
        self.assertEqual(common.load_json(daily.record_path(), {})["status"], "retry")
        self.assertEqual(common.load_json(run.todays_run_file(), {})["place_ids"], [])     # nothing to reuse
        state.update(down=False, calls=0)
        with contextlib.redirect_stdout(io.StringIO()):
            daily.main()
        self.assertGreater(state["calls"], 0)                                 # it searched again
        self.assertGreater(common.load_json(daily.record_path(), {})["attempts"][-1]["written"], 0)

    def test_fatal_google_error_stops_the_run(self):
        def refused(*a, **k):
            raise places.PlacesError("Google refused the request (HTTP 403): API not enabled", fatal=True)
        self.patch(places, "search_box", refused)
        rec = run.run(count=5, raw_settings=self.raw())
        self.assertIn("could not run", rec["stopped"])

    def test_estimate_from_the_dry_run(self):
        run.run(count=5, dry_run=True, raw_settings=self.raw())
        path, rec = estimate.latest_record()
        e = estimate.estimate(rec, settings_mod.load(self.raw()))
        self.assertEqual(e["measured_on_leads"], 2)
        self.assertGreater(e["google_searches_per_month"], 0)
        self.assertIn("small sample", estimate.text(e))

    def city(self, count=8):
        """Settings with enough different businesses for several runs on one day, and Google's answers for them."""
        def search(*a, **k):
            found, pages = self.google(*a, **k)
            return [dict(copy.deepcopy(found[0]), id="ChIJfixture%02d" % i, websiteUri="",
                         displayName={"text": name + " Bistro"}, nationalPhoneNumber="0161 555 01%02d" % i,
                         internationalPhoneNumber="+44 161 555 01%02d" % i,
                         formattedAddress="%d Quay Street, Leeds" % (i + 1)) for i, name in enumerate(self.NAMES)], pages
        self.patch(places, "search_box", search)
        raw = self.raw()
        raw["leads"]["per_run"] = count
        self.write_settings(raw)
        return raw

    NAMES = ["%s%s" % (a, b) for a in ("Amber", "Birch", "Cedar", "Dover", "Ember", "Flint", "Grove", "Hazel")
             for b in ("ley", "ton", "wick", "ford", "mere")]

    def stop(self, where, times=1):
        """The next `times` runs stop: "check" = before the search, "line" = after it, "write" = 1 row in."""
        def wrap(owner, name, stopped):
            real, left = getattr(owner, name), [times]

            def once(*a, **k):
                left[0] -= 1
                return stopped(real, *a, **k) if left[0] >= 0 else real(*a, **k)
            self.patch(owner, name, once)

        def unreadable(_real, out):
            raise output.OutputError("the file did not answer")

        def part(real, out, rows):
            real(out, rows[:1])
            exc = output.OutputError("the disk is full")
            exc.appended = 1
            raise exc
        {"check": lambda: wrap(known, "load", unreadable), "write": lambda: wrap(output.CsvOutput, "append", part),
         "line": lambda: wrap(run, "read_sites", lambda real, c, t, s, ask: ([None] * len(c), 1, False))}[where]()

    def fire(self):
        import contextlib
        import io
        from leadvark import selftest
        self.patch(selftest, "run_checks", lambda need_settings=True: [])
        with contextlib.redirect_stdout(io.StringIO()):
            daily.main()
        rec = common.load_json(daily.record_path(), {})
        return rec["status"], sum(a["written"] for a in rec["attempts"])

    def test_resume_goes_on_with_the_run_that_stopped_and_its_own_number(self):
        for where, searched in (("line", False), ("write", False), ("check", True)):
            with self.subTest(where=where):
                self.reset_home()
                self.write_key("places")
                self.city(8)
                self.assertEqual(run.run()["written"], 8)          # a finished run in the morning is not the one meant
                self.stop(where)
                first = run.run(count=3)
                self.assertTrue(first["stopped"])
                before = len(self.google.calls)
                again = run.run(resume=True)
                self.assertEqual((first["written"] + again["written"], again.get("stopped")), (3, None))
                if not searched:
                    self.assertEqual(len(self.google.calls), before)
                self.assertEqual(run.run(resume=True)["written"], 0)       # finished: nothing left to go on with

    def test_the_daily_number_holds_whatever_is_typed_by_hand_in_between(self):
        def hand(count, where=""):
            def typed():
                if where:
                    self.stop(where)
                return run.run(count=count)
            return typed
        for before, first, between in ((None, "write", hand(5)), (None, "write", hand(5, "check")),
                                       (None, "line", hand(12, "line")), (hand(12, "line"), "check", None),
                                       (hand(3, "write"), "check", None), (hand(12), "line", None),
                                       (None, "line", lambda: run.run(resume=True)), (None, "write", None),
                                       (None, "check", lambda: self.stop("write") or run.run(resume=True)),
                                       (None, "check", hand(12, "write"))):
            with self.subTest(before=bool(before), first=first, between=bool(between)):
                self.reset_home()
                self.write_key("places")
                self.city(8)
                if before:
                    before()
                self.stop(first)
                self.assertEqual(self.fire()[0], "retry")
                by_hand = between() if between else None
                status, written = self.fire()
                resumed = by_hand["written"] if by_hand and by_hand["resume"] else 0
                self.assertEqual((status, written + resumed), ("finished", 8))
                with open(output.CsvOutput().path, encoding="utf-8-sig", newline="") as fh:
                    ids = [r["Place ID"] for r in csv.DictReader(fh)]
                self.assertEqual(len(set(ids)), len(ids))

    def test_todays_run_file_held_by_another_program_does_not_stop_a_run(self):
        real, held = common.save_json, []

        def save(path, data):
            if path == run.todays_run_file() and not data["place_ids"]:
                held.append(path)
                raise PermissionError(13, "in use")
            return real(path, data)
        self.patch(common, "save_json", save)
        self.assertGreater(run.run(count=2, raw_settings=self.raw())["written"], 0)
        self.assertTrue(held)

    def test_an_odd_resume_file_means_a_new_run(self):
        for odd in (["x"], {"place_ids": ["x"]}, {"asked": "many"}):
            common.save_json(run.todays_run_file(), odd)
            self.assertEqual(run.run(resume=True, dry_run=True, raw_settings=self.raw())["asked"],
                             self.raw()["leads"]["per_run"])

    def test_a_dropped_connection_names_the_command_that_fits(self):
        real = run.read_sites
        self.patch(run, "read_sites", lambda cands, towns, s, ask: ([None] * len(cands), 1, False))
        dry = run.run(count=2, dry_run=True, raw_settings=self.raw())["stopped"]
        self.assertIn("run the dry run again", dry)                      # it saved no list to resume
        self.assertNotIn("--resume", dry)
        self.assertIn("--resume", run.run(count=2, raw_settings=self.raw())["stopped"])
        # A line that came back but never held: the leads are written, and the report says what is missing.
        self.patch(run, "read_sites", lambda cands, towns, s, ask: (real(cands, towns, s)[0], 3, True))
        rec = run.run(count=2, raw_settings=self.raw())
        self.assertGreater(rec["written"], 0)
        self.assertIn("3 websites could not be read", " ".join(rec["warnings"]))

    def test_a_dry_run_while_the_last_preview_is_open_in_excel(self):
        real = os.remove

        def locked(path):
            if str(path).endswith("-dry-run-preview.xlsx"):
                raise PermissionError(13, "open in Excel")
            real(path)
        first = run.run(count=2, dry_run=True, raw_settings=self.raw())
        self.patch(os, "remove", locked)
        second = run.run(count=2, dry_run=True, raw_settings=self.raw())
        self.assertNotEqual(first["preview_file"], second["preview_file"])
        self.assertTrue(os.path.exists(second["preview_file"]))

    def test_a_resumed_run_reports_the_month_not_zero(self):
        # After a stopped run, --resume must still report the month's searches and the squares left.
        first = run.run(count=5, dry_run=True, raw_settings=self.raw())
        month = first["discovery"]["places_requests_this_month"]["atmosphere"]
        self.assertGreater(month, 0)
        rec = run.run(count=5, resume=True, raw_settings=self.raw())
        self.assertIn("This month: %d with reviews" % month, rec["report"])
        self.assertNotIn("still open in your areas: ?", rec["report"])


class OneRunAtATime(HomeCase):
    def setUp(self):
        super().setUp()
        self.write_key("places")
        self.google = FakeGoogle()
        self.patch(places, "search_box", self.google)

    raw = WholeRun.raw

    def hold_lock_elsewhere(self):
        """The run lock as another process would hold it: a second handle on the same file (Windows locks are
        per handle, so this process's own lock cannot get it either)."""
        lock = common.file_lock(common.data_dir("run.lock"))
        lock.__enter__()
        self.addCleanup(lock.__exit__, None, None, None)

    @unittest.skipUnless(os.name == "nt", "Windows byte-range locks are per handle; elsewhere per process")
    def test_a_second_run_stops_at_once_and_spends_nothing(self):
        self.hold_lock_elsewhere()
        rec = run.run(count=5, raw_settings=self.raw())
        self.assertIn("another Leadvark run is going on", rec["stopped"])
        self.assertEqual(self.google.calls, [])

    @unittest.skipUnless(os.name == "nt", "Windows byte-range locks are per handle; elsewhere per process")
    def test_daily_waits_for_its_turn(self):
        self.write_settings(self.raw())
        self.hold_lock_elsewhere()
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(daily.main(), 0)
        self.assertIn("A run is going on right now", buf.getvalue())
        self.assertFalse(os.path.exists(daily.record_path()))

    def test_daily_and_its_run_share_one_lock(self):
        with common.run_lock():
            with common.run_lock():                # nested in one process: counted, not refused
                pass
        with common.run_lock():                    # and freed afterwards
            pass

    def test_the_billing_clock_is_us_pacific(self):
        import datetime as dt
        utc = dt.timezone.utc
        # 07:30 UTC on 1 January is still 31 December in California (UTC-8).
        self.assertEqual(common.billing_today(dt.datetime(2027, 1, 1, 7, 30, tzinfo=utc)), dt.date(2026, 12, 31))
        self.assertEqual(common.billing_today(dt.datetime(2027, 1, 1, 8, 30, tzinfo=utc)), dt.date(2027, 1, 1))
        # Summer time (UTC-7): 06:30 UTC on 1 July is 30 June; 07:30 UTC is 1 July.
        self.assertEqual(common.billing_today(dt.datetime(2027, 7, 1, 6, 30, tzinfo=utc)), dt.date(2027, 6, 30))
        self.assertEqual(common.billing_today(dt.datetime(2027, 7, 1, 7, 30, tzinfo=utc)), dt.date(2027, 7, 1))
        # The changes: 14 March 2027 10:00 UTC (2 a.m. PST) and 7 November 2027 09:00 UTC (2 a.m. PDT).
        self.assertEqual(common.billing_today(dt.datetime(2027, 3, 14, 9, 59, tzinfo=utc)), dt.date(2027, 3, 14))
        self.assertEqual(common.billing_today(dt.datetime(2027, 11, 7, 7, 30, tzinfo=utc)), dt.date(2027, 11, 7))
        self.assertEqual(common.billing_today(dt.datetime(2027, 11, 7, 7, 59, tzinfo=utc)).isoformat(), "2027-11-07")


class ReadSites(HomeCase):
    """run.read_sites against a line that drops: a failure the site did not prove counts only the second time, and a
    drop only pauses the reading."""

    def setUp(self):
        super().setUp()
        self.patch(time, "sleep", lambda seconds: None)
        self.patch(website, "allowed_by_robots", lambda url, cache: True)
        self.patch(website, "name_gone", lambda host: False)
        self.asked = Counter()                                # how often each site was asked for its page
        self.lock = threading.Lock()

    def read(self, names, fetch, online, workers=4):
        """(sites, how many missed, online?). `fetch(name, nth time)` -> page text, or None for no answer."""
        def page(url):
            name = url.split("//")[1].split(".")[0]
            with self.lock:
                if "/contact" not in url:
                    self.asked[name] += 1
                text = fetch(name + ("/contact" if "/contact" in url else ""), self.asked[name])
            return (url, "<html><body>%s</body></html>" % text) if text else (None, "")
        self.patch(website, "_fetch", page)
        self.patch(common, "online", online)
        s = self.settings()
        s["speed"]["website_workers"] = workers
        return run.read_sites([{"place_id": n, "name": n, "website": "https://%s.example/" % n, "city": "Leeds"}
                               for n in names], [], s)

    def test_a_drop_too_short_for_any_check_to_see_loses_nothing(self):
        # The line drops for a moment: every site fails its first reading, and each "is this PC online?" says yes.
        names = ["shop%d" % i for i in range(60)]
        sites, missed, online = self.read(names + ["dead"], lambda n, nth: None if n == "dead" or nth == 1 else
                                          "Bar " + n, lambda: True)
        self.assertEqual((missed, online), (0, True))
        self.assertEqual([x["pages"] for x in sites], [1] * 60 + [0])
        self.assertEqual(sites[-1]["dropped"], "website did not answer")
        self.assertEqual(self.asked["dead"], 2)               # believed the second time, not asked for ever

    def test_a_big_run_on_a_line_that_keeps_dropping_reads_every_site(self):
        # One site in ten is dead. The line drops every 1,500 readings and comes back after three checks: the pass
        # pauses and goes on, and nothing read is read again.
        state = {"asks": 0, "down": 0, "drops": 0}

        def fetch(name, _nth):                                # `read` holds the lock
            state["asks"] += 1
            if state["asks"] % 1500 == 0:
                state.update(down=3, drops=state["drops"] + 1)
            return None if state["down"] or int(name[4:]) % 10 == 0 else "Bar"

        def online():
            with self.lock:
                state["down"] = max(0, state["down"] - 1)
                return not state["down"]
        sites, missed, line = self.read(["shop%d" % i for i in range(10000)], fetch, online, workers=16)
        self.assertEqual((missed, line), (0, True))
        self.assertEqual([i for i, x in enumerate(sites) if x["pages"] != (1 if i % 10 else 0)], [])
        self.assertGreaterEqual(state["drops"], 7)
        self.assertLess(state["asks"], 11500)                 # 10,000 + the 1,000 dead ones again + the drops' few

    def test_a_line_that_stays_dead_is_noticed_at_once_and_stops_the_run(self):
        # On a silent line each site costs up to a minute: 10,000 of them would take until Windows stops the task.
        _sites, missed, online = self.read(["shop%d" % i for i in range(500)], lambda n, nth: None, lambda: False)
        self.assertEqual((missed, online), (500, False))
        self.assertLess(sum(self.asked.values()), 20)

    def test_a_failure_with_this_pc_offline_does_not_count(self):
        checks = iter([False, True, True, False, True, True])  # after reading 1, the wait, after 2, after 3, the wait
        sites, missed, online = self.read(["shop"], lambda n, nth: "Bar" if nth == 4 else None, lambda: next(checks))
        self.assertEqual((missed, online, sites[0]["pages"], self.asked["shop"]), (0, True, 1, 4))

    def test_a_line_that_never_holds_costs_the_websites_not_the_leads(self):
        answers = iter([False, True] * 50)
        sites, missed, online = self.read(["good", "bad", "worse"], lambda n, nth: "Bar" if n == "good" else None,
                                          lambda: next(answers), workers=1)
        self.assertEqual((missed, online), (2, True))
        self.assertEqual(sites[0]["pages"], 1)
        for site in sites[1:]:
            self.assertIn("connection kept dropping", site["dropped"])
            self.assertTrue(site["website"])

    def test_a_second_visit_never_replaces_a_better_first_one(self):
        # The home page was read, its contact page did not answer; the second time nothing answers.
        home = "Bar in Leeds <a href='/contact'>Contact</a>"
        sites, _missed, _online = self.read(["shop"], lambda n, nth: home if n == "shop" and nth == 1 else None,
                                            lambda: True)
        self.assertEqual((self.asked["shop"], sites[0]["pages"], sites[0]["dropped"]), (2, 1, ""))

    def test_a_site_cut_off_by_the_time_limit_is_read_again(self):
        def slow(_name, nth):
            if nth == 1:
                threading.Event().wait(1.5)                   # time.sleep takes no time in this class
            return "Harbour Lane"
        self.patch(run, "SITE_HARD_SECONDS", 0.2)
        self.patch(self, "lock", threading.Semaphore(9))      # the slow visit must not hold up the second one
        sites, missed, _online = self.read(["harbour"], slow, lambda: True)
        self.assertEqual((missed, sites[0]["pages"]), (0, 1))

    def test_sites_cut_off_on_a_silent_line_are_not_believed(self):
        # Nothing is refused, so every reading and every "is this PC online?" outlasts the time limit: no reader ever
        # says the line is down. The run asks once itself, and the line is back at its third question.
        asked, main = [], threading.current_thread()

        def online():
            if threading.current_thread() is main:
                asked.append(1)
            elif len(asked) < 3:
                threading.Event().wait(1)
            return len(asked) >= 3

        def silent(_name, _nth):
            if len(asked) < 3:
                threading.Event().wait(1)
                return None
            return "Harbour Lane"
        self.patch(run, "SITE_HARD_SECONDS", 0.2)
        self.patch(self, "lock", threading.Semaphore(99))
        sites, missed, line = self.read(["shop%d" % i for i in range(6)], silent, online, workers=8)
        self.assertEqual((missed, line, [x["pages"] for x in sites]), (0, True, [1] * 6))
        self.assertEqual(set(self.asked.values()), {2})       # it waited for the line, and only then read again

    def test_leads_that_need_no_visit_keep_their_usual_row_on_a_line_that_never_holds(self):
        self.patch(website, "_fetch", lambda url: (None, ""))
        self.patch(common, "online", lambda: False)
        self.patch(common, "wait_until_online", lambda seconds: True)
        dead = [("Dead %d" % i, "https://dead%d.example/" % i) for i in range(run.IDLE_PASSES + 2)]    # one a pass
        cands = [{"place_id": n, "name": n, "website": w} for n, w in dead + [
            ("None", ""), ("Face", "https://www.facebook.com/facebar"), ("Listed", "https://www.yelp.com/biz/listed")]]
        s = self.settings()
        s["speed"]["website_workers"] = 1
        sites, missed, _line = run.read_sites(cands, [], s)
        self.assertEqual(missed, len(dead))
        self.assertIn("connection kept dropping", sites[0]["dropped"])
        for cand, site in list(zip(cands, sites))[len(dead):]:
            usual = run.read_and_check_site(cand, [], s)
            self.assertEqual({k: site[k] for k in usual}, usual)

    def test_reading_goes_on_as_long_as_something_counts(self):
        # Every other pass meets a drop after a few sites: many more passes than IDLE_PASSES, and nothing is given up.
        n = [0]

        def online():
            n[0] += 1
            return n[0] % 4 != 0
        self.patch(common, "wait_until_online", lambda seconds: True)
        names = ["dead%d" % i for i in range(60)]
        sites, missed, line = self.read(names, lambda name, nth: None, online, workers=1)
        self.assertEqual((missed, line), (0, True))
        self.assertEqual({x["dropped"] for x in sites}, {"website did not answer"})

    def test_behind_a_vpn_that_gives_every_name_a_private_address_this_pc_counts_as_online(self):
        import email.message
        import urllib.error
        self.patch(common, "_resolve", lambda host, port: [(2, 1, 6, "", ("198.18.0.7", 0))])

        def google_says(error):
            def page(req, timeout):
                raise error
            self.patch(common, "_open", page)
            return common.online()
        for code, online in ((404, True), (503, False)):      # 503: an office proxy whose own line is down
            self.assertEqual(online, google_says(urllib.error.HTTPError(
                common.ONLINE_PAGE, code, "", email.message.Message(), None)))
        self.assertFalse(google_says(urllib.error.URLError("certificate verify failed")))    # a router answered

    def test_the_wait_for_the_connection_goes_by_the_clock(self):
        # One check can take long (its limit counts for each address of the name): 300 seconds stay 300 seconds.
        now, checks = [0.0], []

        def slow_no():
            checks.append(1)
            now[0] += 60
            return False
        self.patch(common, "online", slow_no)
        self.patch(time, "monotonic", lambda: now[0])
        self.assertFalse(common.wait_until_online(300))
        self.assertEqual(len(checks), 5)


class OneBadSite(HomeCase):
    def test_an_error_while_reading_one_site_leaves_it_unread(self):
        def broken(*a, **k):
            raise ValueError("Invalid IPv6 URL")
        self.patch(run.website, "read_site", broken)
        site = run.read_and_check_site({"website": "https://x.example/"}, [], self.settings())
        self.assertEqual(site["website"], "https://x.example/")
        self.assertIn("could not be read (ValueError)", site["dropped"])
        self.assertEqual(site["html"], "")

    def test_an_error_in_the_word_checks_blanks_that_cell_only(self):
        def broken(*a, **k):
            raise AttributeError("'int' object has no attribute 'lower'")
        self.patch(run.website, "read_site", lambda c, **kw: dict(
            website.unread_site(c, ""), pages=1, email="info@x.example"))
        self.patch(run.signals, "website_cell", broken)
        site = run.read_and_check_site({"website": "https://x.example/"}, [], self.settings())
        self.assertEqual((site["email"], site["website_cell"]), ("info@x.example", ("", False)))


class BuildRow(HomeCase):
    def test_the_website_cell_has_no_tracking_tags(self):
        rec = {"name": "Clinic", "place_id": "p1", "reviews": 30}
        site = {"website": "https://clinic.example/?utm_source=gmb&utm_medium=organic", "email": "",
                "email_source": ""}
        row = run.build_row(rec, site)
        self.assertEqual(row["Website"], "https://clinic.example/")


class ReportText(unittest.TestCase):
    def test_every_kind_of_search_is_counted_in_both_numbers(self):
        # "searches this run: 10 (this month: 9 ...)" would leave the area lookup out of the second number.
        rec = {"date": "2026-12-16", "dry_run": True, "asked": 10, "built": 10,
               "discovery": {"requests_this_run": {"pro": 1, "atmosphere": 9},
                             "places_requests_this_month": {"atmosphere": 9, "enterprise": 0, "pro": 8}}}
        line = [x for x in run.report_text(rec).splitlines() if x.startswith("Google searches")][0]
        self.assertEqual(line, "Google searches this run: 10 (9 with reviews, 1 for the area outline). This month: "
                               "9 with reviews, 0 without (1,000 free each), 8 area lookups and setup tests "
                               "(5,000 free)")

    def test_warnings_past_the_first_eight_are_counted_not_dropped(self):
        rec = {"date": "2026-12-17", "asked": 1, "built": 1, "written": 1, "held_back": 0, "discovery": {},
               "warnings": ["problem %d" % i for i in range(11)]}
        lines = run.report_text(rec).splitlines()
        self.assertEqual(sum(1 for line in lines if line.startswith("Warning: problem")), 8)
        self.assertIn("Warning: 3 more in the run record (data\\runs)", lines)

    def test_a_tiny_apify_cost_is_not_shown_as_zero(self):
        rec = {"date": "2026-12-17", "asked": 1, "built": 1, "written": 1, "held_back": 0, "discovery": {},
               "apify_usd": 0.002, "ai_calls": 0}
        self.assertIn("Apify under $0.01", run.report_text(rec))
        self.assertIn("Apify $0.00;", run.report_text(dict(rec, apify_usd=0)))

    def test_a_dry_run_says_what_it_found_not_what_it_wrote(self):
        # "0 written (asked for 10)" reads like a failure next to "10 leads found and checked".
        rec = {"date": "2026-12-17", "dry_run": True, "asked": 10, "built": 10, "written": 0, "held_back": 0,
               "discovery": {}}
        self.assertIn("New leads: 10 found and checked, 0 held back for bad data (asked for 10)",
                      run.report_text(rec).splitlines())

    def test_counts_in_words(self):
        self.assertEqual([common.count(1, "Google search"), common.count(6, "Google search"), common.count(0, "lead"),
                          common.count(1, "new lead")], ["1 Google search", "6 Google searches", "0 leads", "1 new lead"])

    def test_one_is_said_in_the_singular(self):
        # Not "AI screener 1 calls".
        rec = {"date": "2026-12-17", "dry_run": True, "asked": 1, "built": 1, "ai_calls": 1, "preview_file": "p.xlsx",
               "discovery": {}}
        text = run.report_text(rec)
        self.assertIn("AI screener 1 call (Gemini, free tier)", text)
        self.assertIn("RESULT (dry run): 1 lead found and checked", text)
        rec.update(dry_run=False, written=1, output_label="Excel file")
        self.assertIn("RESULT: 1 new lead added to your Excel file.", run.report_text(rec))
        # A pace above the free tier's limit is never called "free", and Jev's price is said.
        for plan in (screener.Screener("k", per_minute=16).plan(), jev.JevScreener("k", 1).plan()):
            rec["ai_plan"] = plan
            self.assertIn("AI screener 1 call (%s)" % plan, run.report_text(rec))
        self.assertEqual([screener.Screener("k", per_minute=n).plan() for n in (None, 15, 16)],
                         ["Gemini, free tier", "Gemini, free tier", "Gemini, paid key"])
        self.assertEqual(jev.JevScreener("k", 1).plan(), "Jev, under $0.01")


class Daily(HomeCase):
    def setUp(self):
        super().setUp()
        import contextlib
        import io
        quiet = contextlib.redirect_stdout(io.StringIO())          # daily.main prints its outcome
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.write_settings()
        from leadvark import selftest
        self.patch(selftest, "run_checks", lambda need_settings=True: [])
        self.results = []
        self.patch(run, "run", lambda **k: self.results.pop(0))

    def result(self, stopped="", written=0):
        return {"started_at": common.now_iso(), "written": written, "stopped": stopped, "seconds": 1,
                "report": "LEAD RUN\nRESULT: test"}

    def test_a_damaged_daily_record_means_no_run_today_never_a_second_one(self):
        path = daily.record_path()
        common.save_json(path, {"date": "x"})
        with open(path, "wb") as fh:
            fh.write(b"\x00" * 40)                           # what a power cut can leave
        self.assertEqual(daily.main(), 1)                      # run.run was not called (self.results is empty)
        rec = common.load_json(path, {})
        self.assertEqual(rec["status"], "failed")
        self.assertIn("nothing is bought twice", rec["reason"])
        self.assertTrue(os.path.exists(path + ".damaged"))
        self.assertEqual(daily.main(), 0)                      # later firings today do nothing

    def test_network_stop_is_resumed_then_finishes_once(self):
        self.results = [self.result(stopped="Google did not answer (HTTP 0)"), self.result(written=3)]
        self.assertEqual(daily.main(), 0)
        self.assertEqual(common.load_json(daily.record_path(), {})["status"], "retry")
        daily.main()
        rec = common.load_json(daily.record_path(), {})
        self.assertEqual(rec["status"], "finished")
        self.assertEqual(len(rec["attempts"]), 2)
        self.assertEqual(daily.main(), 0)                  # a third firing does nothing
        self.assertEqual(len(common.load_json(daily.record_path(), {})["attempts"]), 2)

    def test_the_email_counts_the_whole_day_not_the_last_attempt(self):
        sent = []
        self.patch(daily, "send_email", lambda s, subject, body, rec: sent.append(subject))
        self.results = [self.result(stopped="Google did not answer", written=4), self.result(written=8)]
        daily.main()
        daily.main()
        self.assertTrue(sent[0].startswith("12 new leads added - "), sent)
        attempts = [{"written": 0}, {"written": 0}]
        # The sheet took the rows, but its answer was lost: the attempt says 0, the retry finds them.
        self.assertTrue(daily.subject("d", {"written": 0, "written_earlier": 5}, attempts, True).startswith("5 new"))
        self.assertIn("did not finish", daily.subject("d", {"written": 3}, attempts, False))
        self.assertTrue(daily.subject("d", {"written": 0}, attempts, False).startswith("No new leads"))

    def test_force_after_a_finished_day_is_a_new_run(self):
        seen = []
        self.patch(run, "run", lambda resume, **k: seen.append(resume) or (
            self.result(stopped="Google did not answer") if len(seen) == 1 else self.result(written=1)))
        for force in (False, False, True):
            daily.main(force=force)
        self.assertEqual(seen, [False, True, False])

    def test_crash_mid_run_is_resumed_not_restarted(self):
        common.save_json(daily.record_path(), {"date": "x", "status": "running", "attempts": []})
        seen = []
        self.patch(run, "run", lambda resume, **k: seen.append(resume) or self.result(written=1))
        daily.main()
        self.assertEqual(seen, [True])

    def test_prints_the_report_and_the_email(self):
        # Onboarding's first real run is `leadvark daily` by hand, so the user sees the report and the email go out.
        import contextlib
        import copy as copy_mod
        import io
        from helpers import SETTINGS
        raw = copy_mod.deepcopy(SETTINGS)
        raw["output"] = {"kind": "sheet", "daily_email": True}
        self.write_settings(raw)
        sent = []

        class FakeSheet:
            def email(self, subject, body, to):
                sent.append(subject)
        self.patch(output, "make", lambda s: FakeSheet())
        self.results = [self.result(written=3)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            daily.main()
        self.assertEqual(sent, ["3 new leads added - %s" % common.today().isoformat()])
        self.assertIn("RESULT: test", buf.getvalue())
        self.assertIn("Daily email sent at", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            daily.main()                                   # a second call the same day says why it does nothing
        self.assertIn("already finished", buf.getvalue())

    def test_a_run_past_midnight_is_filed_under_the_day_it_started(self):
        # Saved under the NEW day, the record would make that day's run say "already finished".
        import datetime as dt
        days = iter([dt.date(2026, 12, 16)] + [dt.date(2026, 12, 17)] * 50)
        self.patch(common, "today", lambda: next(days))
        self.results = [self.result(written=2)]
        daily.main()
        self.assertEqual(common.load_json(daily.record_path("2026-12-16"), {})["status"], "finished")
        self.assertFalse(os.path.exists(daily.record_path("2026-12-17")))

    def test_a_crash_is_recorded_counted_and_ends_the_day_after_three(self):
        def crash(**_k):
            raise RuntimeError("something unexpected")
        self.patch(run, "run", crash)
        statuses = []
        for _ in range(4):
            daily.main()
            statuses.append(common.load_json(daily.record_path(), {})["status"])
        rec = common.load_json(daily.record_path(), {})
        self.assertEqual(statuses, ["retry", "retry", "failed", "failed"])
        self.assertEqual(len(rec["attempts"]), 3)
        self.assertIn("RuntimeError: something unexpected", rec["attempts"][0]["stopped"])
        self.assertIn("Traceback", rec["crash"])

    def test_without_a_console_the_output_goes_to_a_log_file(self):
        import sys
        out, err = sys.stdout, sys.stderr
        try:
            sys.stdout = sys.stderr = None                  # what pythonw gives the Windows task
            daily._log_without_console("2026-12-16")
            print("hello from the task")
            sys.stdout.flush()
            log = sys.stdout
        finally:
            sys.stdout, sys.stderr = out, err
        log.close()
        with open(common.data_dir("daily", "2026-12-16.log"), encoding="utf-8") as fh:
            self.assertIn("hello from the task", fh.read())

    def test_an_attempt_that_never_finished_counts(self):
        common.save_json(daily.record_path(), {"date": "x", "status": "running", "attempts": []})
        self.results = [self.result(stopped="Google did not answer (HTTP 0)")]
        daily.main()
        rec = common.load_json(daily.record_path(), {})
        self.assertEqual(len(rec["attempts"]), 2)
        self.assertIn("did not finish", rec["attempts"][0]["stopped"])

    def test_settings_problem_is_not_retried(self):
        self.results = [self.result(stopped="settings.json is not complete: area.areas is empty")]
        self.assertEqual(daily.main(), 1)
        self.assertEqual(common.load_json(daily.record_path(), {})["status"], "failed")



class Estimate(HomeCase):
    def record(self, runs):
        return {"built": 10, "apify_runs": runs, "ai_calls": 3,
                "discovery": {"requests_this_run": {"atmosphere": 3}, "squares_searched": 1, "squares_open_left": 4}}

    def test_job_search_is_weekly_not_per_lead(self):
        from leadvark import apify
        s = self.settings(leads__per_run=10, schedule={"days": ["MON", "TUE", "WED", "THU", "FRI"], "time": "09:00"},
                          signals__hiring={"on": True, "job_titles": ["porter", "chef", "kitchen assistant"]})
        e = estimate.estimate(self.record([{"actor": apify.REVIEWS_ACTOR, "usd": 0.02},
                                           {"actor": apify.INDEED_ACTOR, "usd": 0.03}]), s)
        self.assertAlmostEqual(e["apify_leads_usd_per_month"], 0.44, places=2)     # 0.002 a lead x 220 leads
        self.assertEqual((e["runs_per_month"], e["leads_per_month"]), (22, 220))    # whole runs, so they add up
        self.assertAlmostEqual(e["apify_hiring_usd_per_month"], 0.13, places=2)    # 0.03 x 4.3 weekly searches
        self.assertFalse(e["apify_hiring_is_cap"])
        self.assertIn("one search per job title every 7 days)", estimate.text(e))

    def test_a_cap_below_the_estimate_says_what_happens(self):
        # "$1.83 a month. Your cap: $1.00." alone leaves the user to work out the consequence.
        e = {"measured_on": "", "measured_on_leads": 10, "measured_searches": 3, "leads_per_search": 3.3,
             "runs_per_month": 22, "leads_per_month": 220, "google_searches_per_month": 66,
             "google_free_per_month": 1000, "google_budget_per_month": 950, "fits_budget": True,
             "google_cost_beyond_free_usd": 0, "apify_usd_per_month": 2.0, "apify_cap_usd": 1.0,
             "apify_free_credit_usd": 5.0, "apify_hiring_usd_per_month": 0, "apify_hiring_is_cap": False,
             "hiring_every_days": 7, "ai_calls_per_day": 5, "ai_screener": "gemini", "gemini_paid": False,
             "checks_on": 0, "squares_open_left": None, "searches_per_square": None}
        self.assertIn("around day 15 of the month", estimate.text(e))
        e["apify_cap_usd"] = 2.0
        self.assertNotIn("Your cap is lower", estimate.text(e))

    def test_one_ai_call_is_said_in_the_singular(self):
        # A run with no review to screen must not print "about 1 calls a day".
        rec = dict(self.record([]), ai_calls=0)
        e = estimate.estimate(rec, self.settings(leads__per_run=10))
        self.assertEqual(e["ai_calls_per_day"], 1)
        self.assertIn("about 1 call a day.", estimate.text(e))

    def test_unmeasured_job_search_uses_its_cap_and_says_so(self):
        # When the dry run's job search failed, its cost must not go missing from the estimate.
        from leadvark import apify
        s = self.settings(leads__per_run=10, schedule={"days": ["MON", "TUE", "WED", "THU", "FRI"], "time": "09:00"},
                          signals__hiring={"on": True, "job_titles": ["porter", "chef", "kitchen assistant"]})
        e = estimate.estimate(self.record([{"actor": apify.REVIEWS_ACTOR, "usd": 0.02}]), s)
        self.assertTrue(e["apify_hiring_is_cap"])
        self.assertAlmostEqual(e["apify_hiring_usd_per_month"], 3 * apify.indeed_max_charge(50) * 30.4 / 7, places=2)
        self.assertIn("the most it can charge", estimate.text(e))

    def test_repeated_dry_run_does_not_hide_the_costs(self):
        # A dry run repeated after a settings change reuses the first one's places and reviews; the estimate must
        # not then say "about 0 Google searches a month".
        from leadvark import apify
        runs = common.data_dir("runs")
        os.makedirs(runs, exist_ok=True)
        fresh = dict(self.record([{"actor": apify.REVIEWS_ACTOR, "usd": 0.025}]), started_at="2026-12-16T19:15:14")
        jobs = dict(self.record([{"actor": apify.INDEED_ACTOR, "usd": 0.003}]), started_at="2026-12-16T22:05:43")
        jobs["discovery"] = {"requests_this_run": {}}
        reused = dict(self.record([{"actor": apify.GOOGLE_ADS_ACTOR, "usd": 0.0001}]), started_at="2026-12-16T22:10:17")
        reused["discovery"] = {"requests_this_run": {}}
        for name, rec in (("2026-12-16-191514-dry", fresh), ("2026-12-16-220543-dry", jobs),
                          ("2026-12-16-221017-dry", reused)):
            common.save_json(os.path.join(runs, name + ".json"), rec)
        s = self.settings(leads__per_run=10, schedule={"days": ["MON", "TUE", "WED", "THU", "FRI"], "time": "09:00"},
                          signals__hiring={"on": True, "job_titles": ["porter", "chef", "kitchen assistant"]})
        path, rec = estimate.latest_record()
        self.assertTrue(path.endswith("191514-dry.json"))
        e = estimate.estimate(rec, s, estimate.jobs_record())
        self.assertGreater(e["google_searches_per_month"], 0)
        self.assertAlmostEqual(e["apify_leads_usd_per_month"], 0.55, places=2)     # 220 leads a month
        self.assertFalse(e["apify_hiring_is_cap"])
        self.assertNotIn("None", estimate.text(e))
        self.assertIn("of 2026-12-16 19:15", estimate.text(e))

    def test_no_search_measured_says_so(self):
        rec = self.record([])
        rec["discovery"] = {"requests_this_run": {}}
        text = estimate.text(estimate.estimate(rec, self.settings()))
        self.assertIn("not measured", text)
        self.assertNotIn("None", text)

    def test_estimate_shows_todays_open_squares(self):
        import contextlib
        import io
        self.write_settings()
        runs = common.data_dir("runs")
        os.makedirs(runs, exist_ok=True)
        rec = self.record([])                                   # measured when 4 squares were open
        common.save_json(os.path.join(runs, "2026-12-16-191514-dry.json"), rec)
        self.patch(sweep, "squares_open", lambda s, *a: 7)     # the map today
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            estimate.main()
        self.assertIn("unsearched in your areas: 7 ", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
