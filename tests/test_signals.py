"""The paid signals (ads, hiring), the area shapes and short error messages. Apify is a fake; nothing leaves the PC.

The item shapes copy what the real tools return, with the names and pages replaced."""
import datetime as dt
import os
import unittest

from helpers import FakeApify, HomeCase

from leadvark import apify, common, geo, settings as settings_mod, signals


def row(name, city="Manchester", website="", facebook=""):
    return {"Business Name": name, "City": city, "Website": website, "Facebook Page": facebook,
            "Google Ads": "", "Facebook Ads": "", "Hiring": ""}


class Hiring(HomeCase):
    def hiring_settings(self, country="GB"):
        return settings_mod.load({
            "offer": {"what": "pest control", "buyers": "restaurants", "problem": "pests"},
            "area": {"country_codes": [country], "language": "en",
                     "areas": [{"name": "Centre", "center": [53.48, -2.24], "radius_km": 3}]},
            "categories": [{"label": "Restaurant", "included_type": "restaurant"}],
            "signals": {"hiring": {"on": True, "job_titles": ["kitchen porter"], "location": "Manchester"}},
            "output": {"kind": "csv"}})

    def test_uk_is_sent_as_uk_and_a_matching_job_fills_the_cell(self):
        # Google says GB; the job tool refuses "gb" (HTTP 400) and wants "uk".
        today = common.today().isoformat()
        client = FakeApify({apify.INDEED_ACTOR: [
            {"employer": {"name": "Example Grill House"}, "location": {"city": "Manchester"},
             "title": "Kitchen  Porter", "datePublished": today, "key": "job-1"}]})
        rows = [row("Example Grill House"), row("Another Cafe")]
        report = {}
        signals.check_hiring(rows, self.hiring_settings(), client, report)
        self.assertEqual(client.runs[0]["input"]["country"], "uk")
        self.assertTrue(rows[0]["Hiring"].startswith("Kitchen Porter - Manchester"))
        self.assertTrue(rows[1]["Hiring"].startswith("No - "))
        self.assertNotIn("warnings", report)

    def test_a_failed_job_title_leaves_rows_without_a_match_blank(self):
        # One title searched, one failed: a matching row still says so, the others stay blank (never "No"), and
        # nothing is saved, so the next run searches both titles again.
        today = common.today().isoformat()
        s = self.hiring_settings()
        s["signals"]["hiring"]["job_titles"] = ["kitchen porter", "line cook"]

        class Half(FakeApify):
            def run(self, actor, payload, max_usd):
                if payload["title"] == "line cook":
                    raise apify.ApifyError("the job search failed (HTTP 500)")
                return [{"employer": {"name": "Example Grill House"}, "location": {"city": "Manchester"},
                         "title": "Kitchen Porter", "datePublished": today, "key": "job-1"}]
        rows = [row("Example Grill House"), row("Another Cafe")]
        report = {}
        signals.check_hiring(rows, s, Half(), report)
        self.assertTrue(rows[0]["Hiring"].startswith("Kitchen Porter"))
        self.assertEqual(rows[1]["Hiring"], "")
        self.assertTrue(any("incomplete" in w for w in report["warnings"]))
        self.assertFalse(os.path.exists(signals.hiring_state_path()))

    def test_country_the_job_tool_does_not_cover_is_named_not_searched(self):
        client = FakeApify()
        rows = [row("Example Grill House", city="Reykjavik")]
        report = {}
        signals.check_hiring(rows, self.hiring_settings("IS"), client, report)
        self.assertEqual(client.runs, [])
        self.assertEqual(rows[0]["Hiring"], "")                       # blank = not checked
        self.assertIn("does not cover country IS", report["warnings"][0])
        self.assertTrue(any("does not cover country IS" in p
                            for p in settings_mod.problems(self.hiring_settings("IS"))))
        self.assertFalse(any("job board" in p for p in settings_mod.problems(self.hiring_settings("GB"))))

    def test_country_names(self):
        self.assertEqual(apify.indeed_country("GB"), "uk")
        self.assertEqual(apify.indeed_country("us"), "us")
        self.assertEqual(apify.indeed_country("IS"), "")


class Ads(unittest.TestCase):
    def test_google_answer_per_domain(self):
        today = dt.date(2026, 12, 16)
        items = [{"startUrl": "https://adstransparency.google.com/?region=GB&domain=www.grill.example",
                  "lastShown": "2026-12-10", "advertiserName": "Grill Ltd"}]
        cells = signals.google_ad_cells(items, ["grill.example", "quiet.example"], today)
        self.assertEqual(cells["grill.example"], "Yes - ad shown 2026-12-10, advertiser Grill Ltd")
        self.assertTrue(cells["quiet.example"].startswith("No - "))

    def test_facebook_page_with_no_answer_stays_blank(self):
        # 4 pages asked, 2 answered: the two silent ones must stay blank (not checked), never "No".
        items = [{"url": "https://www.facebook.com/a", "ad_archive_id": "1", "is_active": True,
                  "start_date_formatted": "2026-11-01"},
                 {"url": "https://www.facebook.com/b", "errorCode": "ADS_NOT_FOUND"}]
        pages = ["https://www.facebook.com/a", "https://www.facebook.com/b", "https://www.facebook.com/c"]
        cells = signals.facebook_ad_cells(items, pages)
        self.assertEqual(cells["https://www.facebook.com/a"], "Yes - running ads, the newest since 2026-11-01")
        self.assertEqual(cells["https://www.facebook.com/b"], "No - the page is not running ads")
        self.assertNotIn("https://www.facebook.com/c", cells)

    def test_pages_crowded_out_by_a_big_advertiser_get_a_second_pass(self):
        # One page's many ads must not use up the run's result count and leave a later page with nothing.
        pages = {"big": "https://www.facebook.com/big", "late": "https://www.facebook.com/late"}

        class Crowded(FakeApify):
            def run(self, actor, actor_input, max_charge_usd):
                super().run(actor, actor_input, max_charge_usd)
                asked = [u["url"] for u in actor_input["urls"]]
                if len(self.runs) == 1:           # the first pass: only the big advertiser answers
                    return [{"url": pages["big"], "ad_archive_id": str(i), "is_active": True,
                             "start_date_formatted": "2026-11-01"} for i in range(19)]
                return [{"url": u, "errorCode": "ADS_NOT_FOUND"} for u in asked]
        client = Crowded()
        rows = [row("Big Plumbing", facebook=pages["big"]), row("Late Plumbing", facebook=pages["late"])]
        settings = settings_mod.load({"area": {"country_codes": ["US"]},
                                      "signals": {"ads": {"on": True, "google": False, "facebook": True}}})
        report = {}
        signals.check_ads(rows, settings, client, report)
        self.assertEqual(len(client.runs), 2)
        self.assertEqual([u["url"] for u in client.runs[1]["input"]["urls"]], [pages["late"]])
        self.assertEqual(rows[1]["Facebook Ads"], "No - the page is not running ads")
        self.assertTrue(rows[0]["Facebook Ads"].startswith("Yes"))
        self.assertNotIn("warnings", report)

    def test_thousands_of_rows_are_checked_in_batches(self):
        n = 2 * signals.ADS_ROWS_PER_RUN + 10
        rows = [row("Shop %d" % i) for i in range(n)]
        for i, r in enumerate(rows):
            r["Website"] = "https://shop-%d.example/" % i
        settings = settings_mod.load({"area": {"country_codes": ["GB"]},
                                      "signals": {"ads": {"on": True, "google": True, "facebook": False}}})
        client = FakeApify()
        signals.check_ads(rows, settings, client, {})
        self.assertEqual([len(r["input"]["domains"]) for r in client.runs],
                         [signals.ADS_ROWS_PER_RUN, signals.ADS_ROWS_PER_RUN, 10])
        self.assertTrue(all(r["Google Ads"].startswith("No") for r in rows))

    def test_a_site_on_a_builder_is_not_called_no_website(self):
        # A shop.blogspot.com row must not say "no website of its own" next to its website.
        rows = [row("Steam Wash"), row("Walk-in Wash")]
        rows[0]["Website"] = "https://example-wash.blogspot.com/"
        settings = settings_mod.load({"area": {"country_codes": ["SA"]},
                                      "signals": {"ads": {"on": True, "google": True, "facebook": False}}})
        signals.check_ads(rows, settings, FakeApify(), {})
        self.assertEqual(rows[0]["Google Ads"], "Not checked - its website is on a shared website builder")
        self.assertEqual(rows[1]["Google Ads"], "Not checked - no website of its own")

    def test_a_page_the_ad_library_will_not_show_says_so(self):
        # PAGE_PRIVATE must say why the cell is not a yes or a no.
        cells = signals.facebook_ad_cells([{"url": "https://www.facebook.com/p1", "errorCode": "PAGE_PRIVATE"}],
                                          ["https://www.facebook.com/p1"])
        self.assertEqual(cells["https://www.facebook.com/p1"],
                         "Not checked - Facebook's Ad Library does not show this page (page private)")


class Geo(unittest.TestCase):
    def test_circle(self):
        c = geo.shape_of({"name": "x", "center": [53.4808, -2.2369], "radius_km": 3}, None)
        self.assertTrue(geo.contains(c, 53.4810, -2.2400))
        self.assertFalse(geo.contains(c, 53.4808, -2.3400))           # about 6.8 km west
        self.assertTrue(geo.touches(c, {"lat": 53.45, "lng": -2.25, "step": 0.05}))
        self.assertFalse(geo.touches(c, {"lat": 53.40, "lng": -2.30, "step": 0.05}))   # wholly south of it

    def test_box_and_the_180th_meridian(self):
        box = geo.shape_of({"name": "x"}, {"low": {"latitude": 1, "longitude": 2},
                                           "high": {"latitude": 3, "longitude": 4}})
        self.assertTrue(geo.contains(box, 2, 3))
        self.assertFalse(geo.contains(box, 2, 5))
        self.assertFalse(geo.touches(box, {"lat": 0, "lng": 5, "step": 0.5}))
        wrap = geo.shape_of({"name": "x"}, {"low": {"latitude": -18, "longitude": 177},
                                            "high": {"latitude": -16, "longitude": -179}})
        self.assertTrue(geo.contains(wrap, -17, 179.5))
        self.assertTrue(geo.contains(wrap, -17, -179.5))
        self.assertFalse(geo.contains(wrap, -17, 170))
        self.assertIsNone(geo.shape_of({"name": "named, box not looked up yet"}, None))


class WebsiteChecks(unittest.TestCase):
    CFG = {"on": True, "checks": [{"label": "no online booking", "lacks": ["termin buchen", "treatwell"]},
                                  {"label": "hiring", "has": ["wir suchen"]}]}

    def site(self, words):
        text = " ".join(["Haarschnitt"] * words).lower()
        return {"website": "https://salon.example", "pages": 1, "https": True, "mobile": True,
                "text": text, "html": "<p>%s</p>" % text}

    def test_a_page_with_no_readable_text_is_not_checked_for_missing_words(self):
        # The live-test page arrived empty (its text comes from JavaScript in the browser): 0 words.
        cell, fired = signals.website_cell(self.site(0), self.CFG)
        self.assertFalse(fired)
        self.assertEqual(cell, "no online booking: not checked (the website's text could not be read)")

    def test_a_readable_page_without_the_words_fires(self):
        cell, fired = signals.website_cell(self.site(signals.MIN_WORDS_FOR_LACKS), self.CFG)
        self.assertTrue(fired)
        self.assertEqual(cell, "no online booking")

    def test_a_word_inside_another_word_is_not_found(self):
        # "book" is inside every "facebook" link in a page's code; a "lacks book" check could never fire.
        cfg = {"on": True, "checks": [{"label": "no online booking", "lacks": ["book"]}]}
        site = self.site(200)
        site["html"] += '<a href="https://www.facebook.com/salon">Facebook</a>'
        self.assertEqual(signals.website_cell(site, cfg), ("no online booking", True))
        site["html"] += '<a href="/booking">Booking</a>'
        self.assertEqual(signals.website_cell(site, cfg), ("None found", False))

    def test_words_in_scripts_without_spaces_are_found_and_counted(self):
        # "\u4e88\u7d04" (booking) must be found inside "\u3054\u4e88\u7d04..." (book here), and a Japanese page must have
        # enough "words" for a lacks check.
        cfg = {"on": True, "checks": [{"label": "no online booking", "lacks": ["\u4e88\u7d04"]}]}
        page = "\u5f53\u5e97\u306f\u5927\u962a\u306e\u5c45\u9152\u5c4b\u3067\u3059\u3002" * 12
        site = {"website": "https://izakaya.example/", "pages": 1, "https": True, "mobile": True,
                "text": page, "html": "<p>%s</p>" % page}
        self.assertEqual(signals.website_cell(site, cfg), ("no online booking", True))   # readable, word absent
        site["text"] += "\u3054\u4e88\u7d04\u306f\u3053\u3061\u3089"
        self.assertEqual(signals.website_cell(site, cfg), ("None found", False))

    def test_arabic_words_are_found_after_their_joined_prefixes(self):
        # "\u0644\u0644\u062d\u062c\u0632" (for booking) must count as "\u062d\u062c\u0632" (booking).
        cfg = {"on": True, "checks": [{"label": "no booking", "lacks": ["\u062d\u062c\u0632"]}]}
        for word in ("\u0644\u0644\u062d\u062c\u0632", "\u0627\u0644\u062d\u062c\u0632", "\u0648\u0628\u0627\u0644\u062d\u062c\u0632",
                     "\u062d\u062c\u0632"):
            site = self.site(60)
            site["text"] += " " + word + " \u0627\u0644\u0622\u0646"
            self.assertEqual(signals.website_cell(site, cfg), ("None found", False), word)
        self.assertEqual(signals.website_cell(self.site(60), cfg), ("no booking", True))   # absent: fires
        self.assertRegex("\u05dc\u05d4\u05d6\u05de\u05e0\u05d4", signals.word_pattern("\u05d4\u05d6\u05de\u05e0\u05d4"))

    def test_a_booking_word_on_the_page_means_no_signal(self):
        site = self.site(200)
        site["text"] += " jetzt termin buchen"
        cell, fired = signals.website_cell(site, self.CFG)
        self.assertFalse(fired)
        self.assertEqual(cell, "None found")


class ErrorText(unittest.TestCase):
    def test_service_message_replaces_raw_json(self):
        body = ('{\n  "error": {\n    "type": "invalid-input",\n    "message": "Input is not valid: Field '
                'input.country must be equal to one of the allowed values: \\"ar\\", \\"au\\"')
        text = str(common.HttpError(400, body))
        self.assertTrue(text.startswith('HTTP 400: Input is not valid: Field input.country'))
        self.assertNotIn("{", text)
        self.assertLess(len(text), 180)
