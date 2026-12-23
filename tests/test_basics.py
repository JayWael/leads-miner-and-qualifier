"""Normalisers, filters, costs and settings: the small pieces everything else stands on."""
import contextlib
import io
import os
import socket
import subprocess
import unittest

from helpers import HomeCase, places_fixture, TODAY

from leadvark import common, costs, filters, known, leadnorm, settings as settings_mod, sweep


class Normalisers(unittest.TestCase):
    def test_phone_international_keeps_plus_and_digits(self):
        self.assertEqual(leadnorm.phone_international("+44 161 496 0101"), "+441614960101")
        self.assertEqual(leadnorm.phone_international("0161 496 0101"), "")      # no country code: not usable
        self.assertEqual(leadnorm.phone_international("+12"), "")

    def test_name_key_ignores_case_suffixes_and_accents(self):
        self.assertEqual(leadnorm.name_key("The Café Rouge Ltd."), leadnorm.name_key("cafe rouge"))

    def test_identities_strongest_first(self):
        ids = leadnorm.identities("ChIJx", "+44 161 496 0101", "Harbour Lane Bistro", "12 Harbour Lane")
        self.assertEqual(ids[0], "id:ChIJx")
        self.assertEqual(ids[1], "tel:+441614960101")
        self.assertTrue(ids[2].startswith("ns:harbour lane bistro|"))

    def test_bare_domain_gets_a_scheme(self):
        self.assertEqual(leadnorm.normalise_url("harbourlane.example"), "https://harbourlane.example")
        self.assertEqual(leadnorm.host_of("https://www.HarbourLane.example/menu"), "harbourlane.example")

    def test_only_web_addresses_are_kept(self):
        # Python's opener also reads file:// addresses, which are files on the user's PC.
        for bad in ("file:///C:/Users/me/gemini-key.txt", "FILE:///x", "ftp://files.example/", "javascript:alert(1)"):
            self.assertEqual(leadnorm.normalise_url(bad), "", bad)
        self.assertEqual(leadnorm.normalise_url("harbourlane.example:8080/menu"), "https://harbourlane.example:8080/menu")
        # The scheme is lower-cased, and the rest kept: "HTTP://shop.example" must not become "http://hop.example".
        self.assertEqual(leadnorm.normalise_url("HTTP://harbourlane.example"), "http://harbourlane.example")
        self.assertEqual(leadnorm.normalise_url("HTTPS://Shop.example/Path"), "https://Shop.example/Path")

    def test_an_address_made_of_search_words_is_flagged(self):
        # Spam listings put a long run of keywords where the street should be.
        spam = {"name": "Example Car Wash", "street": "mobile car wash city, car polishing city, steam car cleaning, " * 3}
        self.assertEqual(filters.flags(spam, {}),
                         ["the address is a list of search words (a sign of a spam listing; check before calling)"])
        real = {"name": "Garage", "street": "12 Example Road, Al Rabwah District, Riyadh 12345, Saudi Arabia"}
        self.assertEqual(filters.flags(real, {}), [])

    def test_east_asian_branches_are_one_chain(self):
        names = ["\u3058\u3083\u3093\u307c\u7e3d\u672c\u5e97 \u30b8\u30e3\u30f3\u30dc\u9152\u5834 %s" % b
                 for b in ("\u5343\u65e5\u524d\u5e97", "\u4eac\u6a4b\u99c5\u524d\u5e97", "\u9577\u5c45\u5e97")]
        places = {"p%d" % i: {"name": n} for i, n in enumerate(names + ["\uc2a4\ud0c0 \uac15\ub0a8\uc810"])}
        chains = filters.chain_counts(places)
        self.assertEqual(filters.chain_size(places["p0"], chains), 3)
        self.assertEqual(filters.chain_size(places["p3"], chains), 1)
        self.assertEqual(leadnorm.chain_name("\u7518\u516b\u672c\u5e97"), "\u7518\u516b\u672c\u5e97")   # the name itself
        self.assertEqual(leadnorm.chain_name("Main Street Store"), "main street store")

    def test_the_user_agent_names_leadvark_and_nothing_else(self):
        # The standard form for a program: it says what it is and never pretends to be a browser. Its name is the
        # one robots.txt rules are matched against.
        self.assertRegex(common.USER_AGENT,
                         r"^Mozilla/5\.0 \(compatible; Leadvark/\d+\.\d+\.\d+\)$")
        self.assertIn(common.ROBOTS_NAME + "/", common.USER_AGENT)

    def test_private_network_addresses_are_never_fetched(self):
        # A listing's website is written by whoever controls the listing; it must not reach the user's router.
        def resolve_to(ip):
            return lambda host, port: [(2, 1, 6, "", (ip, 0))]
        old = common._resolve
        try:
            for ip in ("192.168.1.1", "10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "fd00::1", "100.64.0.1"):
                common._resolve = resolve_to(ip)
                with self.assertRaises(common.HttpError, msg=ip) as caught:
                    common.public_only("http://router.example/apply.cgi")
                self.assertTrue(getattr(caught.exception, "private", False), ip)
            common._resolve = resolve_to("93.184.216.34")
            common.public_only("https://shop.example/")                     # a public address passes
            common._resolve = lambda host, port: (_ for _ in ()).throw(socket.gaierror(11001, "no such name"))
            common.public_only("https://gone.example/")                     # unknown name: the fetch reports it
        finally:
            common._resolve = old

    def test_a_redirect_is_checked_like_the_first_address(self):
        handler = common._SafeRedirects()
        old = common._resolve
        try:
            common._resolve = lambda host, port: [(2, 1, 6, "", ("192.168.0.1", 0))]
            with self.assertRaises(common.HttpError):
                handler.redirect_request(None, None, 302, "Found", {}, "http://inside.example/")
            with self.assertRaises(common.HttpError):
                handler.redirect_request(None, None, 302, "Found", {}, "ftp://files.example/")
        finally:
            common._resolve = old

    def test_pages_are_read_in_the_encoding_they_declare(self):
        # A Shift_JIS page that declares its encoding only in <meta> must not be read as UTF-8.
        text = "\u5927\u962a\u5e02\u4e2d\u592e\u533a \u3055\u304f\u3089\u4ead"
        page = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=Shift_JIS"></head>%s'
        self.assertIn(text, common.decode_page((page % text).encode("cp932")))
        self.assertIn(text, common.decode_page(("<meta charset='EUC-JP'>%s" % text).encode("euc_jp")))
        self.assertEqual(common.decode_page("caf\u00e9".encode("utf-8")), "caf\u00e9")             # no label: UTF-8
        self.assertEqual(common.decode_page("caf\u00e9".encode("cp1252"), "iso-8859-1"), "caf\u00e9")
        self.assertEqual(common.decode_page(b"<meta charset=nonsense>ok"), "<meta charset=nonsense>ok")

    def test_tracking_tags_are_dropped_from_web_addresses(self):
        # Listings carry "?utm_source=MyBusiness&utm_medium=...&utm_term=..." on the website address.
        strip = leadnorm.strip_tracking
        self.assertEqual(strip("https://clinic.example/?utm_source=MyBusiness&utm_medium=Goya&utm_term=clinica+dental"),
                         "https://clinic.example/")
        self.assertEqual(strip("https://clinic.example/?page_id=12&gclid=abc&fbclid=x#citas"),
                         "https://clinic.example/?page_id=12#citas")
        self.assertEqual(strip("https://clinic.example/madrid/"), "https://clinic.example/madrid/")
        self.assertEqual(strip(""), "")

    def test_the_opener_refuses_anything_but_the_web(self):
        from leadvark import common
        with self.assertRaises(common.HttpError):
            common.http_text("file:///C:/Windows/win.ini")
        with self.assertRaises(common.HttpError):
            common.http_json("file:///C:/Windows/win.ini", {"a": 1}, retries=1)

    def test_invisible_characters_removed(self):
        self.assertEqual(leadnorm.clean_text("Harbour\u200b Lane\u00ad"), "Harbour Lane")


class Hours(unittest.TestCase):
    def test_open_24_7(self):
        self.assertEqual(filters.open_hours_per_week([{"open": {"day": 0, "hour": 0, "minute": 0}}]), 168.0)

    def test_six_days_noon_to_ten(self):
        periods = [{"open": {"day": d, "hour": 12}, "close": {"day": d, "hour": 22}} for d in range(1, 7)]
        self.assertEqual(filters.closed_hours_per_week(periods), 108.0)

    def test_week_wrap_saturday_night(self):
        periods = [{"open": {"day": 6, "hour": 20}, "close": {"day": 0, "hour": 2}}]
        self.assertEqual(filters.open_hours_per_week(periods), 6.0)

    def test_unknown_hours_are_blank_not_zero(self):
        self.assertIsNone(filters.closed_hours_per_week([]))


class Filters(HomeCase):
    def records(self):
        cat = {"label": "Restaurant", "included_type": "restaurant", "query": "restaurant"}
        sq = sweep.make_sq(53.4, -2.3, 0.1)
        return [sweep.to_record(p, sq, cat, TODAY) for p in places_fixture()]

    def test_record_mapping(self):
        recs = self.records()
        r = recs[0]
        self.assertEqual(r["phone_intl"], "+441614960101")
        self.assertEqual(r["city"], "Manchester")       # UK addresses carry the town as postal_town
        self.assertEqual(r["country"], "GB")
        self.assertEqual(r["street"], "12 Harbour Lane")
        self.assertEqual(len(r["google_reviews"]), 2)
        self.assertEqual(r["google_reviews"][0]["published"], "2026-11-20")
        self.assertTrue(recs[1]["service_area"])
        self.assertEqual(recs[1]["street"], "")         # a service-area business has no shop address

    def test_verdicts(self):
        s = self.settings()
        recs = self.records()
        k = known.Known()
        chains = filters.chain_counts({r["place_id"]: r for r in recs})
        self.assertEqual(filters.verdict(recs[0], s, k, chains), "")
        self.assertEqual(filters.verdict(recs[1], s, k, chains), "")
        self.assertTrue(filters.verdict(recs[2], s, k, chains).startswith("outside your countries"))
        self.assertTrue(filters.verdict(recs[3], s, k, chains).startswith("not operating"))
        k.add("already in your CSV file", phone="+44 161 496 0101")
        self.assertTrue(filters.verdict(recs[0], s, k, chains).startswith("already known"))

    def test_skipped_name_words_match_whole_words(self):
        s = self.settings(leads__skip_name_words=["inn"])
        r = self.records()[0]
        r["name"] = "Winning Smiles Dental"
        self.assertEqual(filters.verdict(r, s, known.Known(), {}), "")
        r["name"] = "The Railway Inn"
        self.assertIn("name contains", filters.verdict(r, s, known.Known(), {}))

    def test_a_file_held_open_for_a_moment_is_replaced_on_a_retry(self):
        import os
        calls = []
        real = os.replace

        def busy_once(src, dst):
            calls.append(src)
            if len(calls) == 1:
                raise PermissionError("in use")
            real(src, dst)
        self.patch(common.time, "sleep", lambda s: None)
        self.patch(os, "replace", busy_once)
        path = common.data_dir("x.json")
        common.save_json(path, {"a": 1})
        self.assertEqual(common.load_json(path, {}), {"a": 1})
        self.assertEqual(len(calls), 2)

    def test_chain_rule_and_flag(self):
        s = self.settings()
        r = self.records()[0]
        self.assertTrue(filters.verdict(r, s, known.Known(), {leadnorm.name_key(r["name"]): 3}).startswith("chain"))
        self.assertIn("same name or website at another place (a small chain?)",
                      filters.flags(r, {leadnorm.name_key(r["name"]): 2}))

    def test_branches_with_different_names_but_one_website_are_a_chain(self):
        # Branches named "Example Fitness Lyon 3 Vendome" and "... Lyon 2" escape the name rule; the website catches them.
        s = self.settings()
        sites = ["https://www.big-club.example/clubs/lyon-3/?utm_source=gmb", "https://big-club.example/clubs/lyon-2/",
                 "https://clubs.big-club.example/villeurbanne/"]
        recs = {str(i): {"name": "Salle de sport - BIG Club Lyon %d" % i, "website": w} for i, w in enumerate(sites)}
        chains = filters.chain_counts(recs)
        self.assertEqual(filters.verdict(dict(self.records()[0], **recs["0"]), s, known.Known(), chains),
                         "chain (3 places with this name or website)")
        two = filters.chain_counts({k: recs[k] for k in ("0", "1")})
        self.assertIn("same name or website at another place (a small chain?)", filters.flags(recs["0"], two))

    def test_unrelated_businesses_on_one_site_builder_are_not_a_chain(self):
        # Only "the" and "and" count again when a name is compared with a site's brand, not "company".
        recs = {str(i): {"name": "%s Roofing Company" % n, "website": "https://%sroofing.company.example/" % n.lower()}
                for i, n in enumerate(("Oak", "Elm", "Ash"))}
        self.assertNotIn("chain", filters.verdict(dict(self.records()[0], **recs["0"]), self.settings(), known.Known(),
                                                  filters.chain_counts(recs)))

    def test_a_branch_page_on_the_brands_own_site_is_flagged_and_taken_last(self):
        s = self.settings()
        r = self.records()[0]
        for name, site in (("Simon L\u00e9velt koffie & thee", "https://www.simonlevelt.nl/winkels/nieuwegein"),
                           ("WE Fashion Nieuwegein - Passage", "https://www.wefashion.com/nl_NL/winkels/nieuwegein-55/"),
                           ("H&M", "https://www2.hm.com/nl_nl/store-locator/netherlands/nieuwegein"),
                           ("The Lane Rathmines", "https://www.thelane.example/about/stores/84/rathmines.html"),
                           ("Harbour & Lane", "https://harbourandlane.example/winkel-zoeken/utrecht/plein"),
                           ("Bright Smile Dental Rathmines", "https://brightsmile.example/locations/rathmines/")):
            r.update(name=name, website=site)
            self.assertTrue(filters.branch_page(r), name)
            self.assertEqual(filters.verdict(r, s, known.Known(), {}), "", name)     # kept: maybe two shops only
            self.assertIn("a list of the brand's stores (a chain?)", " ".join(filters.flags(r, {})))
        for name, site in (("Amani Mode", "https://www.passage-nieuwegein.example/winkels/amani-mode"),  # a centre
                           ("Harbour Lane Bistro", "https://harbourlane.example/store/gift-cards"),      # web shop
                           ("Harbour Lane Bistro", "https://harbourlane.example/locations/"),            # the list only
                           ("Harbour Lane Bistro", "https://harbourlane.example/stores/index.html"),
                           ("Harbour Lane Studios", "https://harbourlanestudios.example/studios/studio-a"),
                           ("Harbour Lane Golf", "https://harbourlanegolf.example/clubs/drivers"),
                           ("Harbour Lane Salon", "https://harbourlanesalon.example/salons/book-now"),
                           ("Harbour Lane Hotel", "https://harbourlanehotel.example/restaurants/the-grill"),
                           ("Harbour Lane Bistro", "https://harbourlane.example/")):
            r.update(name=name, website=site)
            self.assertFalse(filters.branch_page(r), site)
        cfg = self.settings()
        brand = {"place_id": "brand", "category_key": "restaurant", "hint": 0, "reviews": 900, "branch": True}
        indie = {"place_id": "indie", "category_key": "restaurant", "hint": 0, "reviews": 40, "branch": False}
        self.assertEqual([e["place_id"] for e in sweep.mixed([brand, indie], cfg)], ["indie", "brand"])

    def test_shops_sharing_an_unknown_booking_site_are_not_a_chain(self):
        # Leadvark cannot list every booking platform: a shared website counts only when the name carries it.
        s = self.settings()
        recs = {str(i): {"name": "Salon %s" % n, "website": "https://www.bookingplace.example/salon-%s" % n}
                for i, n in enumerate(("marie", "julie", "anna", "lea"))}
        chains = filters.chain_counts(recs)
        self.assertEqual(filters.verdict(dict(self.records()[0], **recs["0"]), s, known.Known(), chains), "")
        self.assertEqual(filters.flags(recs["0"], chains), [])

    def test_the_website_name_is_read_from_the_host(self):
        for host, brand in (("clubs.fitexample.com", "fitexample"), ("sunny-sportexample.fr", "sunny"),
                            ("www.the-pipe-example.co.uk", "thepipeexample"), ("brisk-example.fr", "brisk")):
            self.assertEqual(leadnorm.site_brand(host), brand)

    def test_a_shared_builder_or_facebook_site_is_not_a_chain(self):
        # Many small businesses only have a Facebook page or a site on a builder's shared domain.
        s = self.settings()
        for site in ("https://www.facebook.com/somepage", "https://a.wixsite.com/one"):
            recs = {str(i): {"name": "Shop %d" % i, "website": site} for i in range(4)}
            chains = filters.chain_counts(recs)
            self.assertEqual(filters.verdict(dict(self.records()[0], name="Shop 0", website=site), s, known.Known(),
                                             chains), "")


class OfflineGuard(unittest.TestCase):
    def test_the_tests_cannot_reach_the_internet_and_every_attempt_is_listed(self):
        import helpers
        before = len(helpers.BLOCKED)
        with self.assertRaises(socket.gaierror):
            socket.getaddrinfo("example.com", 443)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(OSError):
                s.connect(("203.0.113.7", 443))                # a raw address needs no lookup
        finally:
            s.close()
        self.assertEqual(len(helpers.BLOCKED), before + 2)
        del helpers.BLOCKED[before:]                            # these two were on purpose


class Costs(HomeCase):
    def test_budget_counts_down(self):
        b = {"places_monthly": {"atmosphere": 10, "enterprise": 0}, "apify_monthly_usd": 1.0}
        self.assertEqual(costs.places_left("atmosphere", b), 10)
        costs.add_places("atmosphere", 4)
        self.assertEqual(costs.places_left("atmosphere", b), 6)
        self.assertEqual(costs.places_left("enterprise", b), 0)
        self.assertGreater(costs.places_left("ids", b), 10 ** 6)                  # IDs-only is free and unlimited

    def test_a_damaged_ledger_is_read_from_its_copy_never_as_nothing_spent(self):
        b = {"places_monthly": {"atmosphere": 10}}
        costs.add_places("atmosphere", 4)
        path = common.data_dir("costs.json")
        with open(path, "wb") as fh:
            fh.write(b"\x00" * 64)                            # what a power cut can leave behind
        self.assertEqual(costs.places_left("atmosphere", b), 6)        # read from costs.json.bak
        with open(path + ".bak", "wb") as fh:
            fh.write(b"")
        with self.assertRaises(costs.Damaged) as caught:
            costs.places_left("atmosphere", b)
        self.assertIn("spends nothing", str(caught.exception))
        # `run` and `status` say so in that sentence, not in a crash report.
        from leadvark import __main__ as cli, run
        self.write_settings()
        self.write_key("places")
        self.assertIn("spends nothing", run.run()["stopped"])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["status"]), 1)
        self.assertIn("spends nothing", said.getvalue())

    def test_cost_beyond_free(self):
        self.assertEqual(costs.places_cost_beyond_free("atmosphere", 900), 0)
        self.assertAlmostEqual(costs.places_cost_beyond_free("atmosphere", 2000), 40.0, places=2)

    def test_apify_room(self):
        b = {"apify_monthly_usd": 2.0}
        costs.add_apify(0.5)
        self.assertAlmostEqual(costs.apify_room(b), 1.5, places=4)


class Settings(HomeCase):
    def test_defaults_fill_and_levels_name_the_problem(self):
        s = self.settings()
        self.assertEqual(settings_mod.problems(s), [])
        self.assertIn("pests", s["signals"]["review_complaints"]["levels"]["clear"])

    def test_problems_in_plain_english(self):
        s = settings_mod.load({})
        probs = settings_mod.problems(s)
        self.assertTrue(any("country_codes" in p for p in probs))
        self.assertTrue(any("categories" in p for p in probs))

    def test_example_settings_are_valid(self):
        import json
        import os
        from helpers import REPO
        with open(os.path.join(REPO, "settings.example.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
        raw.pop("_read_me", None)
        self.assertEqual(settings_mod.problems(settings_mod.load(raw)), [])


if __name__ == "__main__":
    unittest.main()


class SetupCommands(HomeCase):
    """The commands onboarding runs answer in a sentence, whatever state they find."""

    def said(self, *args):
        from leadvark import __main__ as cli
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(list(args))
        return code, out.getvalue()

    def test_a_damaged_spending_record_is_a_plain_message_from_every_command(self):
        self.write_settings()
        self.write_key("places")
        for name in ("costs.json", "costs.json.bak"):
            with open(common.data_dir(name), "w", encoding="utf-8") as fh:
                fh.write("{half")

        def answers(url, body=None, on_answer=None, **kw):    # `check` asks Google first, then counts the search
            if on_answer:
                on_answer()
            return {"places": [{"id": "p1"}]}
        self.patch(common, "http_json", answers)
        for command in (("status",), ("check",), ("try-area", "Leeds"), ("try-category", "--area", "Leeds")):
            code, text = self.said(*command)
            self.assertEqual(code, 1, command)
            self.assertIn("costs.json", text)

    def test_a_damaged_sheet_file_is_made_again_by_the_command_the_run_names(self):
        path = os.path.join(self.home, "sheet.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('{"token": "abc')
        self.assertEqual(self.said("sheet-setup", "--no-open")[0], 0)
        self.assertTrue(common.load_json(path, {})["token"])
        self.assertTrue(os.path.exists(path + ".damaged"))

    def test_the_calculator_works_with_a_half_written_settings_file(self):
        with open(os.path.join(self.home, "settings.json"), "w", encoding="utf-8") as fh:
            fh.write('{"offer": ')
        code, text = self.said("estimate", "--leads-per-day", "100")
        self.assertEqual(code, 0)
        self.assertIn("a month", text)

    def test_a_silent_task_scheduler_is_said_so(self):
        def hang(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd, 120)
        self.patch(subprocess, "run", hang)
        for action in ("show", "remove"):
            code, text = self.said("schedule", action)
            self.assertEqual(code, 1)
            self.assertIn("did not answer", text)

    def test_a_website_check_without_its_label_or_words_is_named_before_a_run(self):
        good = {"label": "no booking", "lacks": ["book online"]}
        for bad in ({"lacks": ["x"]}, {"label": "no words"}, {"label": "text", "has": "word"}, "x",
                    {"label": "number", "has": ["24/7", 24]}, {"label": 7, "has": ["x"]}, {"label": "a", "lacks": [""]}):
            s = self.settings(signals__website__checks=[good, bad])
            self.assertTrue([p for p in settings_mod.problems(s) if "website.checks" in p], bad)
        self.assertFalse(settings_mod.problems(self.settings(signals__website__checks=[good])))


class OnboardTools(HomeCase):
    def test_try_area_prints_googles_centre(self):
        # A "3 km around <place>" area must use Google's centre, not one typed from memory.
        import contextlib
        import io
        import json
        from leadvark import common, onboard, places
        self.patch(common, "read_key", lambda name: "test-key-not-real")
        self.patch(places, "area_viewport", lambda *a, **k: {
            "viewport": {"low": {"latitude": 53.48, "longitude": -2.24},
                         "high": {"latitude": 53.482, "longitude": -2.236}},
            "matched": "Piccadilly Gardens, Manchester", "types": ["park"]})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(onboard.try_area("Piccadilly Gardens"), 0)
        self.assertEqual(json.loads(buf.getvalue())["center"], [53.481, -2.238])

    def test_try_category_widens_the_square_for_thin_trades(self):
        # Trades that visit customers are sparse: none in a small square, several in a wider one. "Found nothing"
        # would send the user off to change a category that was right.
        import contextlib
        import io
        import json
        from leadvark import common, onboard, places
        self.write_settings()
        self.patch(common, "read_key", lambda name: "test-key-not-real")
        self.patch(places, "area_viewport", lambda *a, **k: {
            "viewport": {"low": {"latitude": 30.1, "longitude": -97.9}, "high": {"latitude": 30.5, "longitude": -97.5}},
            "matched": "Austin, TX", "types": ["locality"]})
        sizes = []

        def search_box(key, box, cat, s, mask_name, max_pages):
            sizes.append(round(box["step"] * 111.32, 1))
            n = {1.5: 0, 5.0: 2, 15.0: 7}[sizes[-1]]
            return [{"displayName": {"text": "Plumber %d" % i}} for i in range(n)], 1
        self.patch(places, "search_box", search_box)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(onboard.try_category("Austin, TX", "plumber", "plumber"), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(sizes, [1.5, 5.0, 15.0])
        self.assertEqual(out["found_first_page"], 7)
        self.assertTrue(out["requests"].startswith("4 "))             # the area lookup counts too
        self.assertIn("does not mean the category is wrong", out["note"])
