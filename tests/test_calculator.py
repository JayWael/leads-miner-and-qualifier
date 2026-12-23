"""The volume calculator (leadvark/calculator.py) and Google's price bands (costs.places_cost_beyond_free)."""
import contextlib
import io
import os
import unittest

from helpers import HomeCase

from leadvark import calculator, costs, estimate


class Prices(unittest.TestCase):
    def test_google_bands_follow_the_price_list(self):
        self.assertEqual(costs.places_cost_beyond_free("atmosphere", 1000), 0)
        self.assertEqual(costs.places_cost_beyond_free("atmosphere", 100000), 3960.0)      # 99,000 at $40
        self.assertEqual(costs.places_cost_beyond_free("atmosphere", 101000), 3992.0)      # then $32
        self.assertEqual(costs.places_cost_beyond_free("pro", 5000), 0)
        self.assertEqual(costs.places_cost_beyond_free("ids", 10 ** 6), 0)


class Plan(unittest.TestCase):
    def test_volumes_from_100_to_10000_scale_and_stay_inside_the_schedule(self):
        last = None
        for n in (100, 1000, 5000, 10000):
            p = calculator.plan(n, 22)
            self.assertTrue(p["fits_schedule"], n)
            self.assertLessEqual(p["settings_to_change"]["speed.website_workers"], calculator.MAX_WORKERS)
            self.assertGreaterEqual(p["settings_to_change"]["budgets.places_monthly.atmosphere"],
                                    p["google_searches_per_month"])
            if last:
                self.assertGreater(p["total_usd_per_month"], last["total_usd_per_month"])
            last = p
        self.assertTrue(last["ai_needs_paid_key"])                   # 1,500 calls a day: past the free 500
        self.assertFalse(calculator.plan(100, 22)["ai_needs_paid_key"])
        self.assertEqual(calculator.plan(100, 22)["google_usd_per_month"], 0)

    def test_a_free_estimate_suggests_stops_inside_the_free_amounts(self):
        # 200 a day needs 968 searches a month: the 10% room must stop at the 1,000 free ones, or "$0.00" is untrue.
        p = calculator.plan(200, 22)
        self.assertEqual(p["total_usd_per_month"], 0)
        self.assertLessEqual(p["settings_to_change"]["budgets.places_monthly.atmosphere"], p["google_free_per_month"])
        self.assertEqual(p["google_most_usd_per_month"], 0)
        self.assertNotIn("at most $", calculator.text(p))
        for n in (100, 200, 300, 450):                                # the AI's daily stop too, while it is free
            q = calculator.plan(n, 22)
            if not q["ai_needs_paid_key"]:
                self.assertLessEqual(q["settings_to_change"]["budgets.gemini_daily_calls"],
                                     calculator.GEMINI_FREE_PER_DAY, n)
        # Past the free line the room stays, and the text says the most it can cost.
        paid = calculator.plan(1000, 22)
        self.assertGreater(paid["google_most_usd_per_month"], paid["google_usd_per_month"])
        self.assertIn("at most $%s" % format(paid["google_most_usd_per_month"], ",.2f"), calculator.text(paid))

    def test_a_plan_past_the_google_cloud_limit_says_to_raise_it(self):
        # Onboarding sets Google Cloud's own daily limit to 150 searches; 1,000 leads a day needs more, and without the
        # note the run would stop each day halfway as if Google were down.
        self.assertNotIn("Google Cloud", calculator.text(calculator.plan(200, 22)))
        big = calculator.plan(1000, 22)
        self.assertIn("raise it to at least %d" % big["settings_to_change"]["budgets.places_per_run"],
                      calculator.text(big))
        self.assertIn("Google Cloud", estimate.text(dict(self.SMALL, searches_per_run_budget=300)))
        self.assertNotIn("Google Cloud", estimate.text(dict(self.SMALL, searches_per_run_budget=120)))

    SMALL = {"measured_on": "", "measured_on_leads": 10, "measured_searches": 3, "leads_per_search": 3.3,
             "runs_per_month": 22, "leads_per_month": 220, "google_searches_per_month": 66,
             "google_free_per_month": 1000, "google_budget_per_month": 950, "fits_budget": True,
             "google_cost_beyond_free_usd": 0, "apify_usd_per_month": 0, "apify_cap_usd": 0,
             "apify_free_credit_usd": 5.0, "apify_hiring_usd_per_month": 0, "apify_hiring_is_cap": False,
             "hiring_every_days": 7, "ai_calls_per_day": 5, "ai_screener": "gemini", "gemini_paid": False,
             "checks_on": 0, "checks_usd_per_month": 0, "squares_open_left": None, "searches_per_square": None}

    def test_measured_ratios_replace_the_typical_ones(self):
        typical = calculator.plan(1000, 22)
        mine = calculator.plan(1000, 22, {"leads_per_search": 2.3})
        self.assertAlmostEqual(mine["google_searches_per_day"], 2 * typical["google_searches_per_day"], delta=2)
        self.assertTrue(mine["ratios_measured"])
        self.assertIn("typical numbers", calculator.text(typical))

    def test_paid_checks_only_count_when_turned_on(self):
        s = {"signals": {"review_complaints": {"on": True, "source": "apify", "keywords": ["a", "b"]},
                         "ads": {"on": True, "google": True, "facebook": False},
                         "hiring": {"on": False}}, "budgets": {}}
        p = calculator.plan(1000, 22, None, s)
        self.assertEqual(set(p["apify_usd_per_month"]), {"reviews", "google_ads"})
        self.assertIn("budgets.apify_monthly_usd", p["settings_to_change"])
        self.assertEqual(calculator.plan(1000, 22)["apify_total_usd_per_month"], 0)

    def test_both_screeners_are_priced_and_the_chosen_one_is_in_the_total(self):
        s = {"signals": {"review_complaints": {"on": True, "source": "google", "screener": "jev"}}, "budgets": {}}
        for n in (10, 1000, 10000):
            free, paid = calculator.plan(n, 30), calculator.plan(n, 30, None, s)
            self.assertEqual((free["ai_usd_per_month"], paid["ai_usd_per_month"]),
                             (free["gemini_usd_per_month"], free["jev_usd_per_month"]))
            self.assertEqual(paid["reviews_per_day"], free["reviews_per_day"])
            self.assertGreater(paid["settings_to_change"]["budgets.jev_monthly_usd"], paid["ai_usd_per_month"])
            self.assertNotIn("budgets.gemini_daily_calls", paid["settings_to_change"])
            self.assertIn("Jev", calculator.text(free))              # the other one's price is said too
            self.assertIn("Gemini", calculator.text(paid))
        self.assertLess(paid["ai_usd_per_month"], free["ai_usd_per_month"])      # past the free tier Jev is cheaper
        # A cost below a cent never reads as "$0.00", which would mean free.
        self.assertEqual([calculator.dollars(n) for n in (0, 0.001, 0.2, 1234)],
                         ["nothing", "under $0.01", "about $0.20", "about $1,234.00"])

    def test_the_table_has_a_row_per_volume(self):
        rows = calculator.table().splitlines()
        self.assertEqual(len(rows), 9)              # header, line, 7 volumes
        self.assertTrue(rows[-1].startswith("| 10,000 |"))


class AiTime(unittest.TestCase):
    def test_ai_time_counts_the_answer_as_well_as_the_gap(self):
        from leadvark import screener
        # One request at a time at 20 a minute: the 3-second gap and the 3-second answer overlap, never add up,
        # but the answer sets the floor.
        self.assertEqual(screener.workers_for(20), 1)
        self.assertAlmostEqual(screener.minutes_for(60, 20), 3.0)
        # The calculator's pace for 10,000 leads a day gets several requests in flight, so it is reached.
        p = calculator.plan(10000, 22)
        per_minute = p["settings_to_change"]["budgets.gemini_per_minute"]
        self.assertGreater(screener.workers_for(per_minute), 1)
        self.assertAlmostEqual(p["seconds_by_step"]["ai_screening"],
                               p["ai_calls_per_day"] * 60.0 / per_minute, delta=2)
        # The free tier's gap (4.5 s) is longer than an answer: the gap decides.
        self.assertAlmostEqual(screener.minutes_for(13, None), 13 * screener.MIN_GAP_SECONDS / 60.0)


class Command(HomeCase):
    def test_asking_a_price_before_onboarding_writes_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(estimate.main(leads_per_day=500), 0)
            self.assertEqual(estimate.main(leads_per_day=20000), 1)          # over the 10,000 a day limit
        self.assertIn("500 leads a day", out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.home, "data")))


if __name__ == "__main__":
    unittest.main()
