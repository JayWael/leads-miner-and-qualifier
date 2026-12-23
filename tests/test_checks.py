"""The AI checks (leadvark/checks.py): what Jev is asked, what each answer does to a lead, and that without an answer the
rules decide exactly as they do without Jev. No network: Jev, Google and the websites are fakes."""
import copy
import io
import json
import os
import threading
import time
import unittest
from contextlib import redirect_stdout

from helpers import REPO, HomeCase, SETTINGS, FakeScreener, fake_fetch, places_fixture

from leadvark import (calculator, checks, common, costs, db, estimate, jev, output, places, preflight, run, screener,
                   settings as settings_mod, sweep, try_check, website)

BUSINESS, KIND, SITE, EMAIL = "looking for businesses", "which kind it is", "whose website", "whose it is"
COST = 0.00001
GROUPS = {"name": "Groups", "on": True, "looks_at": "website", "question": "Does this place take group bookings?",
          "answers": {"no": "Nothing here speaks of groups. Not when a group menu is offered.",
                      "yes": "It takes group bookings. Not when it only takes tables of a few people."},
          "do": {"yes": "sign"}, "words": ["group"]}


class ChecksCase(HomeCase):
    """`self.says` = [(part of the question, part of the text it is about, how the answer's sentence starts, how sure)]: the
    first that fits is the fake Jev's answer. Any other question gets its first answer, which changes nothing."""

    def setUp(self):
        super().setUp()
        self.says, self.sent, self.down, self.lock = [], [], None, threading.Lock()
        self.patch(time, "sleep", lambda s: None)
        self.patch(common, "http_json", self.service)
        self.write_key("openrouter")

    def service(self, url, body=None, headers=None, retries=3, timeout=60):
        assert url == jev.ENDPOINT, url
        with self.lock:
            self.sent.append(body)
        if self.down:
            raise self.down
        out = {}
        for i, q in body["questions"].items():
            number, sure = "1", 0.95
            for question, about, answer, how_sure in self.says:
                if question in q["instructions"] and about in body["state"]:
                    number, sure = next(n for n, text in q["criteria"].items() if text.startswith(answer)), how_sure
                    break
            out[i] = {"type": "choice", "choice": number, "confidence": sure}
        return {"answers": out, "usage": {"input_tokens": 300, "cost": COST}}

    def raw(self, on=("business",), own=(), **offer):
        raw = copy.deepcopy(SETTINGS)
        raw["checks"] = dict({n: True for n in on}, own=copy.deepcopy(list(own)))
        raw["offer"].update(offer)
        raw["budgets"] = {"jev_monthly_usd": 1.0}
        return raw

    def checks(self, *args, **kw):
        return checks.make(settings_mod.load(self.raw(*args, **kw)))

    def asked(self, question):
        """The texts Jev was asked this question about."""
        return [b["state"] for b in self.sent if any(question in q["instructions"] for q in b["questions"].values())]


class Settings(ChecksCase):
    def test_nothing_is_on_until_the_user_says_so_and_then_nothing_changes(self):
        s = settings_mod.load(copy.deepcopy(SETTINGS))
        self.assertIsNone(checks.make(s))
        self.assertFalse(settings_mod.uses_jev(s))
        self.assertEqual(settings_mod.problems(s), [])
        # The stored verdicts of somebody who updates and switches nothing on stay valid: nothing is checked again.
        without = copy.deepcopy(s)
        del without["checks"]
        key = sweep.rules_key(s, [])
        for on in (("website",), ("category", "email")):                     # these leave nobody out
            self.assertEqual(sweep.rules_key(settings_mod.load(self.raw(on)), []), key)
        self.assertEqual(sweep.rules_key(settings_mod.load(self.raw((), [GROUPS])), []), key)

    def test_another_question_gives_the_places_left_out_a_new_chance(self):
        def key(**kw):
            return sweep.rules_key(settings_mod.load(self.raw(**kw)), [])
        out = dict(GROUPS, do={"yes": "leave_out"})
        keys = [key(on=()), key(), key(not_buyers="cafes"), key(buyers="busy restaurants"), key(own=[out]),
                key(own=[dict(out, sure=0.9)]), key(own=[dict(out, question="Does it take big groups?")])]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(key(own=[dict(out, on=False)]), key())

    def test_a_check_with_a_mistake_is_named_in_plain_words(self):
        def says(**change):
            return " | ".join(settings_mod.problems(settings_mod.load(self.raw((), [dict(GROUPS, **change)]))))
        self.assertEqual(says(), "")
        for change, words in (({"name": ""}, "short name"), ({"name": "Email"}, "short name"),
                              ({"looks_at": "menu"}, "listing or website"), ({"question": " "}, "needs a question"),
                              ({"answers": {"yes": "Yes."}}, "2 to 20 answers"), ({"answers": ["yes", "no"]}, "2 to 20 answers"),
                              ({"do": {"maybe": "sign"}}, "sign, note or leave_out"), ({"do": {}}, "sign, note or leave_out"),
                              ({"do": {"yes": "drop"}}, "sign, note or leave_out"), ({"sure": 70}, "above 0, up to 1"),
                              ({"sure": True}, "above 0, up to 1"), ({"words": "group"}, "a list of words")):
            self.assertIn(words, says(**change), change)
        twice = settings_mod.load(self.raw((), [GROUPS, GROUPS]))
        self.assertIn("no other check has", " ".join(settings_mod.problems(twice)))
        self.assertIn("must be a list", " ".join(checks.problems({"checks": {"own": {"name": "x"}}})))

    def test_the_example_in_the_guide_works_as_it_stands(self):
        with open(os.path.join(REPO, "docs", "IDEAL-CUSTOMER.md"), encoding="utf-8") as fh:
            example = json.loads("{%s}" % fh.read().split("```json")[1].split("```")[0])
        s = settings_mod.load(dict(self.raw(()), checks={"own": [dict(c, on=True) for c in example["checks"]["own"]]}))
        self.assertEqual(settings_mod.problems(s), [])
        self.assertTrue(checks.make(s).needs_spares)

    def test_a_check_needs_a_budget_and_the_key(self):
        raw = self.raw()
        raw["budgets"]["jev_monthly_usd"] = 0
        self.assertIn("budgets.jev_monthly_usd", " ".join(settings_mod.problems(settings_mod.load(raw))))
        os.remove(os.path.join(self.home, common.KEY_FILES["openrouter"]))
        self.write_settings(self.raw())
        self.assertEqual({n: state for n, state, _ in preflight.checks()}["OpenRouter key (Jev)"], "MISSING")


class Questions(ChecksCase):
    rec = {"place_id": "p1", "name": "Harbour Lane Bistro", "street": "12 Harbour Lane", "city": "Manchester", "country": "GB",
           "phone_intl": "+44 161 496 0101", "types": ["restaurant", "establishment"], "primary_type": "restaurant",
           "category": "Restaurant", "website": "https://harbourlane.example/?utm_source=google", "rating": 4.1, "reviews": 212}

    def test_the_users_own_words_are_in_the_question_and_no_trade_is_built_in(self):
        ask = self.checks(buyers="busy restaurants with their own kitchen.", not_buyers="cafes and food trucks")
        ask.turn_down(self.rec)
        q = self.sent[0]["questions"]["1"]
        self.assertIn("busy restaurants with their own kitchen. This place", q["instructions"])
        self.assertTrue(any("cafes and food trucks. Not when" in t for t in q["criteria"].values()))
        self.assertEqual(self.sent[0]["state"], "Name: Harbour Lane Bistro\nPlace: 12 Harbour Lane, Manchester, GB\n"
                         "Google files it as: restaurant\nWebsite: harbourlane.example")
        everything = json.dumps([checks.FITS_OPTIONS, checks.SITE_OPTIONS, checks.EMAIL_OPTIONS, checks.KIND_OPTION])
        self.assertNotRegex(everything.lower(), r"restaurant|gym|hotel|salon|dentist|repair")

    def test_a_place_is_left_out_only_above_the_measured_bar(self):
        for answer, sure, why in (("It is a branch of", 0.7, "looks like a branch of a big chain (AI check)"),
                                  ("It is a branch of", 0.69, ""), ("It is run by", 0.9, "looks like a public body's place (AI check)"),
                                  ("Its main business is something else", 0.9, "looks like another kind of business (AI check)"),
                                  ("It is one of the places", 0.6, "looks like a kind you do not want (AI check)"),
                                  ("It is one of the places", 0.59, ""), ("It is one of those kinds", 1.0, "")):
            self.says = [(BUSINESS, "", answer, sure)]
            self.assertEqual(self.checks(not_buyers="cafes").turn_down(self.rec), why)

    def test_chains_are_welcome_when_the_settings_say_so(self):
        raw = self.raw()
        raw["leads"]["chain_min_places"] = 0
        q = checks.business_question(settings_mod.load(raw))
        self.assertNotIn("chain", q.options)
        self.assertIn("whoever owns it", q.options["fits"])

    def test_the_category_changes_only_on_a_sure_answer(self):
        raw = self.raw(("category",))
        ask = checks.make(settings_mod.load(raw))
        self.assertEqual(ask.category(self.rec), "Restaurant")
        self.assertEqual(self.sent, [])                                     # one category: nothing to choose between
        raw["categories"].append({"label": "Cocktail bar", "included_type": "bar", "query": "cocktail bar"})
        for sure, label in ((0.9, "Cocktail bar"), (0.69, "Restaurant")):
            self.says = [(KIND, "Website title: Cocktails by the canal", "Its main business is: Cocktail bar", sure)]
            ask = checks.make(settings_mod.load(raw))
            self.assertEqual(ask.category(self.rec, ("Cocktails by the canal", "")), label)

    def test_an_answer_that_was_not_on_the_list_is_no_answer(self):
        ask = self.checks()
        for odd in ({"choice": "9", "confidence": 0.9}, {"choice": "chain", "confidence": 0.9}, {"choice": "2"},
                    {"choice": "2", "confidence": 7}, None):
            self.patch(common, "http_json", lambda *a, odd=odd, **kw: {"answers": {"1": odd}, "usage": {"cost": COST}})
            self.assertEqual(ask.turn_down(self.rec), "")
        self.assertEqual(ask.unanswered, 5)
        self.assertIn("could not be read", ask.problem)

    def test_only_the_parts_around_the_words_are_shown(self):
        text = "menu " * 200 + "we love groups of ten " + "wine " * 200 + "group menu 30 pounds " + "x " * 2000
        part = checks.passages(text, ["group"])
        self.assertIn("we love groups of ten", part)
        self.assertIn(" ... ", part)
        self.assertLessEqual(len(part), checks.OWN_TEXT)
        self.assertEqual(checks.passages("a regroup is no group booking".replace("group ", "x "), ["group"]), "")
        self.assertEqual(checks.own_state(self.rec, dict(GROUPS), text="lovely wine"), "")


    def test_where_a_button_leads_is_shown_and_counts_as_a_word(self):
        page = """<h2>Reservas</h2><a class="b" href="https://widget.bookings.example/4e64?x=1"><span>Reservas</span></a>
            <a href="#"><b>Reservar Mesa</b></a><a href="#menu">Menu</a><a href="mailto:reservas@h.example"><i></i>E-mail reservas</a>
            <a href="/reservas/">Reservar</a><a href="tel:+351">Ligar</a>
            <a href="https://maps.app.goo.gl/x">Mapa</a><iframe src="//tables.example/w"></iframe><a href="https://x]/">Odd</a>
            <script src="https://cdn.bookings.example/w.js"></script><a href="https://www.facebook.com/h"></a>"""
        links = website.links_in(page, "https://h.example/")
        self.assertEqual(links, [
            '"Reservas" leads to widget.bookings.example/4e64', '"Reservar Mesa" is a button that does something on the page itself',
            '"Menu" jumps to another part of the same page', '"E-mail reservas" writes an email',
            '"Reservar" leads to this website\'s own page /reservas/', '"Ligar" calls a phone number', '"Mapa" opens a map',
            "the page shows a window from tables.example/w", "the page loads a program from cdn.bookings.example/w.js"])
        check = dict(GROUPS, words=["bookings.example"])
        self.assertIn('Links and buttons there: "Reservas" leads to widget.bookings.example/4e64; the page loads',
                      checks.own_state(self.rec, check, text="nothing here", links=links))
        self.assertEqual(checks.links_with(links, ["face"]), [])
        start = time.monotonic()
        website.links_in("<a href='/x'>word " * 20000, "https://h.example/")            # every tag left open
        self.assertLess(time.monotonic() - start, 20)


class Websites(ChecksCase):
    rec = Questions.rec
    url = "https://harbourlane.example/"

    def read(self, html, on, own=(), **rec):
        ask = self.checks(on, own)
        site = website.read_site(dict(self.rec, website=self.url, **rec), fetch=fake_fetch({self.url: (self.url, html)}), check_mx=False, ask=ask)
        return site

    def test_a_page_with_the_phone_number_asks_nobody(self):
        site = self.read("<title>Harbour Lane</title><p>Harbour Lane, Manchester. Call 0161 496 0101</p>", ("website",))
        self.assertEqual((site["website"], self.asked(SITE), site["pages"]), (self.url, [], 1))

    def test_a_page_the_rules_keep_is_let_go_on_a_sure_answer(self):
        page = "<title>Best places to eat in Manchester</title><p>Harbour Lane Bistro, Manchester. 212 opinions.</p>"
        self.assertTrue(self.read(page, ())["website"])
        for sure, kept in ((0.7, False), (0.69, True)):
            self.says = [(SITE, "Page title: Best places to eat", "It is a directory", sure)]
            site = self.read(page, ("website",))
            self.assertEqual(bool(site["website"]), kept)
        self.assertIn("names the business's town (Manchester): yes", self.asked(SITE)[0])
        self.says = [(SITE, "", "It is a directory", 0.9)]
        site = self.read(page, ("website",))
        self.assertEqual((site["website"], site["pages"]), ("", 0))
        self.assertIn("(AI check)", site["dropped"])

    def test_a_page_the_rules_let_go_is_kept_only_when_jev_is_very_sure(self):
        page = "<title>Harbour Lane Bistro</title><p>Reservations: 0161 222 3344. A bistro by the canal.</p>"
        self.assertFalse(self.read(page, ())["website"])                    # another number, no town: let go
        for sure, kept in ((0.9, True), (0.89, False)):
            self.says = [(SITE, "", "It is this business's own website", sure)]
            self.assertEqual(bool(self.read(page, ("website",))["website"]), kept)
        self.says = [(SITE, "", "The page does not show", 1.0)]
        self.assertFalse(self.read(page, ("website",))["website"])

    def test_the_businesss_own_address_wins_and_another_companys_is_left_out(self):
        page = ("<title>Harbour Lane</title><p>Call 0161 496 0101. <a href='mailto:office@biggroup.example'>head office</a> "
                "<a href='mailto:hello@harbourlane.example'>us</a></p>")
        self.assertEqual(self.read(page, ())["email"], "hello@harbourlane.example")     # its own domain goes first
        self.says = [(EMAIL, "The email: hello@", "It is the head office", 0.9), (EMAIL, "The email: office@", "It is this business's own", 0.9)]
        site = self.read(page, ("email",))
        self.assertEqual((site["email"], site["notes"]), ("office@biggroup.example", []))
        self.says = [(EMAIL, "The email: hello@", "It is the head office", 0.9), (EMAIL, "The email: office@", "It belongs to another business", 0.9)]
        site = self.read(page, ("email",))                                  # nothing better: used, and it says what it is
        self.assertEqual(site["email"], "hello@harbourlane.example")
        self.assertIn("looks like the head office's address (AI check)", site["email_source"])
        self.says = [(EMAIL, "", "It belongs to whoever", 0.9)]
        site = self.read(page, ("email",))
        self.assertEqual(site["email"], "")
        self.assertIn("looks like another company's", site["notes"][0])
        self.says = [(EMAIL, "", "It belongs to whoever", 0.69)]       # not sure: the rules decide
        self.assertEqual(self.read(page, ("email",))["email"], "hello@harbourlane.example")


class FakeGoogle:
    """Twelve restaurants in one square, 'Diner 0' to 'Diner 11', each with its own phone and website; then nothing."""

    def __init__(self):
        self.calls, self.no_website = 0, ()

    def __call__(self, key, box, category, settings, mask_name="atmosphere", max_pages=3):
        self.calls += 1
        costs.add_places(places.SKU_OF_MASK[mask_name], 1)
        if self.calls > 1:
            return [], 1
        out = []
        for i in range(12):
            p = copy.deepcopy(places_fixture()[0])
            p.update(id="ChIJdiner%02d" % i, displayName={"text": "%s Diner %d" % ("BigBurger" if i % 3 == 0 else "Family", i)},
                     internationalPhoneNumber="+44 161 496 07%02d" % i, nationalPhoneNumber="0161 496 07%02d" % i,
                     websiteUri="https://diner%d.example/" % i)
            if i in self.no_website:
                p["websiteUri"] = "https://www.facebook.com/diner%d" % i if i % 2 else ""
            for part in p["addressComponents"]:
                if "street_number" in part["types"]:
                    part.update(longText=str(100 + i), shortText=str(100 + i))
            out.append(p)
        return out, 1


class WholeRun(ChecksCase):
    def setUp(self):
        super().setUp()
        self.write_key("places")
        self.google = FakeGoogle()
        self.patch(places, "search_box", self.google)
        self.patch(screener, "Screener", lambda key, cap, **kw: FakeScreener())
        self.patch(website, "allowed_by_robots", lambda url, cache: True)
        self.patch(website, "mx_status", lambda domain, cache=None: "ok")
        pages = {}
        for i in range(12):
            url = "https://diner%d.example/" % i
            pages[url] = (url, "<title>Diner %d</title><p>Manchester, call 0161 496 07%02d. %s</p>" % (
                i, i, "Ask for our group menu." if i % 2 else "Book online with our booking form."))
        self.patch(website, "_fetch", fake_fetch(pages))

    def run_it(self, count, *args, **kw):
        return run.run(count=count, raw_settings=self.raw(*args, **kw))

    def test_misfits_are_replaced_so_the_run_still_brings_the_number_asked_for(self):
        self.says = [(BUSINESS, "BigBurger", "It is a branch of", 0.95)]
        rec = self.run_it(6)
        self.assertEqual((rec["built"], rec["written"]), (6, 6), rec["report"])
        self.assertFalse([p for p in rec["left_out_by_ai"] if "BigBurger" not in p["name"]])
        self.assertTrue(rec["left_out_by_ai"])
        self.assertIn("looks like a branch of a big chain", rec["report"])
        with open(output.CsvOutput().path, encoding="utf-8-sig") as fh:
            self.assertNotIn("BigBurger", fh.read())
        self.assertEqual(rec["ai_checks"]["requests"], costs.jev_calls())
        asked = len(self.asked(BUSINESS))
        rec = self.run_it(6)                                 # the two family diners left; nobody is asked about twice
        self.assertEqual(rec["written"], 2, rec["report"])
        self.assertLessEqual(len(self.asked(BUSINESS)), 12)
        self.assertGreater(len(self.asked(BUSINESS)), asked)
        before = len(self.sent)
        self.run_it(6)
        self.assertEqual(len(self.sent), before)

    def test_a_changed_question_asks_again_about_the_places_left_out(self):
        self.says = [(BUSINESS, "BigBurger", "It is a branch of", 0.95)]
        self.run_it(12)
        self.says = []
        self.assertEqual(self.run_it(12)["written"], 0)
        rec = self.run_it(12, buyers="restaurants, big brands too")
        self.assertEqual(rec["written"], 4, rec["report"])

    def test_a_check_that_reads_the_website_leaves_out_and_the_seat_is_filled(self):
        self.says = [("group bookings", "group menu", "It takes group bookings", 0.9)]
        rec = self.run_it(4, (), [dict(GROUPS, do={"yes": "leave_out"})])
        self.assertEqual(rec["written"], 4, rec["report"])
        self.assertTrue(rec["left_out_by_ai"])
        self.assertTrue(all(p["why"] == "Groups: yes (AI check)" for p in rec["left_out_by_ai"]))
        self.assertTrue(all("group menu" in state for state in self.asked("group bookings")))   # the words are the free filter
        reasons = {r for _, r in db.verdicts([sweep.category_key(settings_mod.load(self.raw())["categories"][0])])}
        self.assertIn("Groups: yes (AI check)", reasons)

    def test_a_sign_counts_and_a_note_is_a_note(self):
        self.says = [("group bookings", "group menu", "It takes group bookings", 0.9)]
        for does, column in (("sign", "Website Signals"), ("note", "Flags")):
            with self.subTest(does):
                rec = run.run(count=12, raw_settings=self.raw((), [dict(GROUPS, do={"yes": does})]), dry_run=True)
                rows = {r["Business Name"]: r for r in rec["preview"]}
                plain = {r["Business Name"]: r for r in run.run(count=12, raw_settings=self.raw(()), dry_run=True)["preview"]}
                hit, other = rows["Family Diner 1"], rows["Family Diner 2"]
                self.assertIn("Groups: yes (AI check)", hit[column])
                self.assertNotIn("AI check", " ".join(str(v) for v in other.values()))
                self.assertEqual(int(hit["Signals Found"]) - int(plain["Family Diner 1"]["Signals Found"]), int(does == "sign"))
                self.assertEqual(rec["ai_checks"]["own_answers"]["Groups"], {"yes": 6})

    def test_with_jev_down_the_run_is_the_one_without_jev(self):
        every = ("business", "category", "website", "email")
        plain = run.run(count=12, raw_settings=self.raw(()), dry_run=True)["preview"]
        for exc in (common.HttpError(503, "down"), common.HttpError(401, "no"), common.HttpError(0, "no answer")):
            with self.subTest(exc.code):
                self.sent, self.down = [], exc
                rec = run.run(count=12, raw_settings=self.raw(every, [GROUPS]), dry_run=True)
                self.assertEqual(rec["preview"], plain)
                self.assertIn("Warning: the AI checks gave no answer to", rec["report"])
                self.assertLessEqual(len(self.sent), (checks.Checks.MAX_MISSED + jev.WORKERS) * len(checks.Checks.waits))

    def test_the_budget_holds_and_the_rules_go_on_without_jev(self):
        # Room for a few of the 12 questions, also when they go out one by one: on a busy PC they do, and then no money is
        # held back for others in flight, so a bigger budget would be enough for all of them.
        raw = self.raw()
        raw["budgets"]["jev_monthly_usd"] = 0.00013
        rec = run.run(count=12, raw_settings=raw)
        self.assertEqual(rec["written"], 12, rec["report"])
        self.assertLessEqual(costs.jev_spent(), 0.00013)
        self.assertIn("used up", rec["report"])
        self.assertIn(rec["ai_checks"]["requests"], range(1, 12))

    def test_a_check_is_tried_and_compared_on_the_same_businesses(self):
        def tried(name, **kw):
            out = io.StringIO()
            with redirect_stdout(out):
                code = try_check.main(name, **kw)
            return code, out.getvalue()
        self.write_settings(self.raw((), [dict(GROUPS, on=False)]))
        code, said = tried("groups")
        self.assertEqual(code, 1)
        self.assertIn("run a dry run first", said)
        run.run(count=5, raw_settings=self.raw(()), dry_run=True)           # finds the twelve
        self.says = [("group bookings", "Family Diner 1\n", "It takes group bookings", 0.95),
                     ("group bookings", "", "Nothing here", 0.8)]
        code, said = tried("GROUPS", count=10)
        self.assertEqual(code, 0, said)
        self.assertIn('fill in "should_be"', said)
        path = try_check.file_of("Groups")
        data = common.load_json(path, {})
        self.assertEqual(len(data["places"]), 10)
        for p in data["places"]:
            p["should_be"] = "yes" if p["answer"] else ""
        common.save_json(path, data)
        self.patch(website, "read_site", None)                              # the texts are kept: no site is read again
        code, said = tried("Groups")
        hits = sum(1 for p in data["places"] if p["answer"])
        self.assertIn("Jev and you agree on 1 of %d" % hits, said)
        self.assertIn("0.9: right 1 of the %d there are, wrong 0" % hits, said)
        self.assertEqual([p["place_id"] for p in common.load_json(path, {})["places"]], [p["place_id"] for p in data["places"]])
        code, said = tried("business", left_out=True)
        self.assertEqual(code, 1)                                           # nobody was left out
        self.assertFalse(os.path.exists(output.CsvOutput().path))           # and nothing reached the list
        code, said = tried("something else")
        self.assertIn("There are: business, Groups", said)

    def test_a_website_check_is_tried_where_there_is_a_website_and_named_until_it_was(self):
        self.google.no_website = range(1, 9)                                # one with none at all, one with a Facebook page, ...
        raw = self.raw((), [GROUPS])
        run.run(count=5, raw_settings=raw, dry_run=True)
        self.write_settings(raw)
        self.patch(places, "probe_key", lambda *a: (True, ""))
        self.patch(jev, "check_key", lambda *a: (True, ""))

        def note():
            return {n: text for n, _, text in preflight.checks()}["AI checks"]
        self.assertIn("not tried on real businesses yet: Groups", note())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(try_check.main("Groups"), 0)
        tried = common.load_json(try_check.file_of("Groups"), {})["places"]
        self.assertTrue(tried)
        self.assertTrue(all("diner" in p["website"] and "facebook" not in p["website"] for p in tried), tried)
        self.assertNotIn("not tried", note())


class Costs(ChecksCase):
    def test_the_calculator_counts_the_checks_in_the_total_and_in_the_budget(self):
        s = settings_mod.load(self.raw(("business", "email"), [GROUPS]))
        with_checks = calculator.plan(1000, 30, {}, s)
        without = calculator.plan(1000, 30, {}, settings_mod.load(self.raw(())))
        each = calculator.CHECK_USD_PER_LEAD["business"] + calculator.CHECK_USD_PER_LEAD["email"] + calculator.OWN_CHECK_USD_PER_LEAD
        self.assertAlmostEqual(with_checks["checks_usd_per_month"], each * 30000, places=3)
        self.assertAlmostEqual(with_checks["total_usd_per_month"] - without["total_usd_per_month"], each * 30000, places=1)
        self.assertGreaterEqual(with_checks["settings_to_change"]["budgets.jev_monthly_usd"], each * 30000)
        self.assertNotIn("budgets.jev_monthly_usd", without["settings_to_change"])
        self.assertIn("AI checks (Jev): the 3 you switched on", calculator.text(with_checks))
        self.assertNotIn("AI checks", calculator.text(without))

    def test_searches_that_also_found_spare_places_do_not_make_a_lead_look_dearer(self):
        rec = {"built": 10, "spare_places": 10, "discovery": {"candidates_found": 20, "requests_this_run": {"atmosphere": 4}}}
        self.assertEqual(estimate.searches_used(rec), 2)
        self.assertEqual(estimate.measured_ratios(rec)["leads_per_search"], 5)
        self.assertEqual(estimate.searches_used(dict(rec, spare_places=0)), 4)


if __name__ == "__main__":
    unittest.main()
