"""The page on this PC (leadvark/ui.py): what it shows, what it starts, and who may ask it."""
import json
import os
import re
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request

from helpers import SETTINGS, HomeCase

from leadvark import (calculator, common, costs, db, leadnorm, preflight, run as run_mod, schedule, settings as settings_mod,
                   sweep, ui)


def row(name, **cells):
    out = leadnorm.empty_row()
    out.update({"Business Name": name, "Category": "Cafe", "City": "Leeds", "Phone": "0113 496 0101",
                "Phone (international)": "+441134960101", "Website": "https://%s.example/" % name.lower()})
    out.update(cells)
    return out


class UiCase(HomeCase):
    def setUp(self):
        super().setUp()
        self.patch(ui, "JOB", ui.Job())
        ui._RECORDS.clear()

    def write_settings(self, **changes):
        common.save_json(settings_mod.path(), dict(SETTINGS, onboarding_complete=True, **changes))

    def record(self, stamp, **fields):
        dry = "-dry" if fields.get("dry_run") else ""
        rec = {"date": stamp[:10], "dry_run": False, "written": 0}
        common.save_json(common.data_dir("runs", "%s%s.json" % (stamp, dry)), dict(rec, **fields))


class TheScenesOfARun(UiCase):
    def test_every_progress_line_of_a_run_has_its_scene(self):
        """The page knows a step by its progress line, so a line reworded in run.py must not lose its picture."""
        with open(os.path.join(common.REPO, "leadvark", "ui.html"), encoding="utf-8") as fh:
            known = [re.compile(x) for x in re.findall(r"\{is: /(.+?)/, step", fh.read())]
        with open(os.path.join(common.REPO, "leadvark", "run.py"), encoding="utf-8") as fh:
            said = [x % "3 websites" if "%s" in x else x for x in re.findall(r'common\.say\("([^"]+)"', fh.read())]
        self.assertEqual((len(known), len(said)), (5, 5))
        self.assertEqual([[i for i, k in enumerate(known) if k.search(x)] for x in said], [[0], [1], [2], [3], [4]])

    def test_the_scheduled_run_is_shown_while_it_works(self):
        self.write_settings()
        day, going = common.today().isoformat(), []
        self.patch(common, "run_going", lambda: bool(going))
        common.save_json(common.data_dir("daily", "%s.json" % day), {"status": "running", "attempts": []})
        self.assertFalse(ui.state()["job"]["running"])             # the PC went off in the middle: nothing is at work
        going.append(1)
        self.assertEqual(ui.state()["job"]["line"], "Starting")    # no log yet
        log = common.data_dir("daily", "%s.log" % day)
        with open(log, "w", encoding="utf-8") as fh:
            fh.write("Reading the list you already have\nSTOPPED: no internet\nReading the list you already have\n"
                     "Searching Google Maps for new businesses\n")
        os.utime(log, (1, 1))                                      # hours without a new line: 10,000 websites
        job = ui.state()["job"]
        self.assertEqual((job["kind"], job["running"], job["done"], job["line"], job["count"]), (
            "daily", True, ["Reading the list you already have"], "Searching Google Maps for new businesses", 5))

    def test_a_run_from_another_window_is_seen_without_disturbing_it(self):
        self.write_settings()
        self.assertFalse(common.run_going())
        code = "from leadvark import common\nwith common.run_lock():\n    print('at work', flush=True)\n    input()"
        with subprocess.Popen([sys.executable, "-c", code], cwd=common.REPO, stdin=subprocess.PIPE, text=True,
                              stdout=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=common.REPO)) as other:
            other.stdout.readline()
            self.assertTrue(common.run_going())
            self.assertEqual(ui.state()["job"]["kind"], "elsewhere")
            self.assertIn("already going", ui.start_run({"trial": True}))
            other.communicate("\n", timeout=20)
        self.assertFalse(common.run_going())
        with common.run_lock():                                    # and the lock is free for the next run
            self.assertTrue(common.run_going())


class FromTenLeadsADayToTenThousand(UiCase):
    def budgets(self, **changes):
        return dict(settings_mod.DEFAULTS["budgets"], **changes)

    def test_the_limits_claude_sets_for_a_volume_are_enough_for_it(self):
        """What the page says to ask for ("set my limits for 1,000 leads a day") must end its own warning."""
        for n in ui.VOLUMES:
            change = calculator.plan(n, 30)["settings_to_change"]
            self.write_settings(leads=dict(SETTINGS["leads"], per_run=n), budgets=self.budgets(
                places_monthly={"atmosphere": change["budgets.places_monthly.atmosphere"], "enterprise": 0, "pro": 4500},
                places_per_run=change["budgets.places_per_run"],
                gemini_daily_calls=change["budgets.gemini_daily_calls"]))
            now = ui.plans()
            self.assertEqual((now["now"], [p["short"] for p in now["plans"] if p["leads"] == n]), (n, [[]]))

    def test_the_limits_shown_are_the_users_own(self):
        self.write_settings(leads=dict(SETTINGS["leads"], per_run=1234))
        now = ui.plans()
        mine = next(p for p in now["plans"] if p["leads"] == 1234)       # not a step of the slider: added to it
        self.assertEqual((now["limits"]["google"], ui.state()["usage"]["searches_cap"], mine["short"]),
                         (950, 950, ["google", "run"]))
        self.write_settings(leads=dict(SETTINGS["leads"], per_run=1234), budgets=self.budgets(
            places_monthly={"atmosphere": 9000, "enterprise": 500, "pro": 4500}, places_per_run=400))
        now = ui.plans()
        self.assertEqual((now["limits"]["google"], ui.state()["usage"]["searches_cap"]), (9500, 9500))
        self.assertEqual(next(p for p in now["plans"] if p["leads"] == 1234)["short"], [])

    def test_the_page_shows_jevs_budget_when_the_user_chose_jev(self):
        signals = dict(SETTINGS["signals"], review_complaints=dict(SETTINGS["signals"]["review_complaints"],
                                                                   screener="jev"))
        self.write_settings(leads=dict(SETTINGS["leads"], per_run=5000), signals=signals,
                            budgets=self.budgets(jev_monthly_usd=1.0))
        costs.add_jev(0.25)
        now, use = ui.plans(), ui.state()["usage"]
        mine = next(p for p in now["plans"] if p["leads"] == 5000)
        self.assertEqual((now["screener"], now["limits"]["ai"], mine["needs"]["ai"]), ("jev", 1.0, mine["usd"]["jev"]))
        self.assertIn("ai", mine["short"])                          # 5,000 leads a day cost more than this dollar
        self.assertEqual((use["screener"], use["jev"], use["jev_cap"]), ("jev", 0.25, 1.0))
        self.write_key("gemini")
        self.assertFalse(ui.state()["keys"]["ai"])                  # a Gemini key is not the key Jev needs
        self.write_key("openrouter")
        self.assertTrue(ui.state()["keys"]["ai"])

    def test_before_the_setup_the_calculator_has_no_limits_to_compare_with(self):
        now = ui.plans()
        self.assertEqual((now["now"], now["limits"], [p["leads"] for p in now["plans"]]), (0, {}, list(ui.VOLUMES)))

    def test_a_big_day_shows_its_true_number(self):
        self.write_settings(leads=dict(SETTINGS["leads"], per_run=1000))
        kept = [row("Cafe %d" % i) for i in range(run_mod.LEADS_IN_RECORD)]
        self.record("2026-12-22-090000", written=1000, built=1000, leads=kept)
        now = ui.state()
        self.assertEqual((now["days"][0]["added"], len(now["leads"])), (1000, 200))

    def test_one_click_can_ask_for_the_daily_number(self):
        started = []
        self.patch(ui.JOB, "start", lambda kind, count: started.append((kind, count)) or True)
        self.write_settings(leads=dict(SETTINGS["leads"], per_run=1000))
        self.assertEqual(ui.start_run({"count": 1000}), "")
        self.assertIn("from 1 to 1,000", ui.start_run({"count": 1001}))
        self.assertEqual(started, [("run", 1000)])


class TheMapOfTheArea(UiCase):
    """The page draws how much of the area is searched, so it must agree with what the run report says is left."""

    def box(self, name, low, high):
        db.save_area(name, {"viewport": {"low": dict(zip(("latitude", "longitude"), low)),
                                         "high": dict(zip(("latitude", "longitude"), high))}})

    def test_an_area_google_was_not_asked_about_yet_has_no_squares(self):
        self.write_settings(area=dict(SETTINGS["area"], areas=[{"name": "Leeds"}]))
        self.assertEqual(ui.ground(), {"areas": [{"name": "Leeds", "squares": []}], "left": 0})

    def test_the_squares_and_the_number_left_are_leadvarks_own(self):
        self.write_settings(area=dict(SETTINGS["area"], areas=[{"name": "Leeds"}]))
        self.box("Leeds", (53.71, -1.59), (53.88, -1.41))                       # two squares by two
        key, day = sweep.category_key(SETTINGS["categories"][0]), common.today().isoformat()
        one, two = sweep.make_sq(53.7, -1.6, .1), sweep.make_sq(53.8, -1.6, .1)
        found = {"state": "done", "fetched_at": day, "places": 3}
        db.save_squares(key, {sweep.sq_id(one): found, sweep.sq_id(two): dict(found, split=True)})
        now = ui.ground()
        squares = now["areas"][0]["squares"]
        self.assertEqual(now["left"], sweep.squares_open(settings_mod.load()))
        self.assertEqual(sorted((round(q[2], 3), q[4]) for q in squares),
                         [(.05, 1), (.05, 1), (.05, 1), (.05, 1), (.1, 0), (.1, 1), (.1, 1)])

    def test_a_country_is_drawn_in_blocks_that_say_the_same(self):
        self.write_settings(area=dict(SETTINGS["area"], areas=[{"name": "England"}]))
        self.box("England", (50.02, -5.98), (55.98, 1.98))                      # 60 squares by 80
        key, day = sweep.category_key(SETTINGS["categories"][0]), common.today().isoformat()
        found = {"state": "done", "fetched_at": day, "places": 3}
        done = [sweep.make_sq(52 + i / 10, -1 + j / 10, .1) for i in range(5) for j in range(5)]
        db.save_squares(key, {sweep.sq_id(sq): found for sq in done})
        now = ui.ground()
        squares = now["areas"][0]["squares"]
        self.assertEqual(now["left"], sweep.squares_open(settings_mod.load()))
        self.assertLessEqual(len(squares), 1.1 * ui.SQUARES_DRAWN)
        self.assertAlmostEqual(sum(q[2] * q[3] for q in squares), 60 * 80 * .01, 3)          # nothing left out
        self.assertAlmostEqual(sum(q[2] * q[3] * (1 - q[4]) for q in squares), 25 * .01, 2)  # and 25 are searched


class WhatThePageShows(UiCase):
    def test_a_new_user_sees_where_the_setup_stands_and_no_key(self):
        now = ui.state()
        self.assertEqual((now["setup"], now["keys"]), ("new", {"places": False, "ai": False}))
        with open(os.path.join(self.home, "gemini-key.txt"), "w", encoding="utf-8") as fh:
            fh.write("not-a-real-key-1234567890")
        common.save_json(settings_mod.path(), dict(SETTINGS, onboarding_complete=False))
        now = ui.state()
        self.assertEqual((now["setup"], now["keys"]["ai"], now["tried"]), ("halfway", True, False))
        self.assertNotIn("not-a-real-key", json.dumps(now))

    def test_a_typing_mistake_in_the_settings_is_one_plain_sentence(self):
        with open(settings_mod.path(), "w", encoding="utf-8") as fh:
            fh.write("{ not json")
        now = ui.state()
        self.assertEqual(now["setup"], "broken")
        self.assertIn("settings.json could not be read", now["problems"][0])
        self.write_settings(area={"country_codes": [], "language": "en", "areas": []})
        self.assertEqual(ui.state()["setup"], "broken")

    def test_the_newest_leads_come_first_with_their_reasons(self):
        self.write_settings()
        self.record("2026-12-20-090000", written=1, leads=[row("Older")])
        self.record("2026-12-21-090000", written=2, leads=[
            row("Newer", **{"Review Signal": 2, "Review Quote": '"A mouse." (Google review, 2026-11-20)', "Rating": 4.1,
                            "Website Signals": "no online booking; hiring", "Google Ads": "Yes (3 ads)", "Hiring": "No",
                            "Facebook Ads": "No ads found", "Hours Closed / Week": 108}),
            row("Plain", **{"Review Signal": 0, "Website Signals": "None found", "Website": "javascript:alert(1)",
                            "Hours Closed / Week": 20})])
        now = ui.state()
        self.assertEqual([x["name"] for x in now["leads"]], ["Newer", "Plain", "Older"])
        self.assertEqual(now["leads"][0]["reasons"], ["2 reviews about the problem", "No online booking", "Hiring",
                                                      "Runs Google ads", "Closed 108 hours a week"])
        self.assertEqual((now["leads"][1]["reasons"], now["leads"][1]["website"]), ([], ""))
        # Newer: read, matches. Plain: read, none. Older: a blank, which must not be shown as "nothing found".
        self.assertEqual([x["matches"] for x in now["leads"]], [2, 0, None])
        self.assertEqual([(d["date"], d["added"]) for d in now["days"]], [("2026-12-21", 2), ("2026-12-20", 1)])
        self.assertEqual((now["trial"], now["usage"]["searches"]), ([], 0))

    def test_a_trial_is_shown_until_a_real_run_comes_after_it(self):
        self.write_settings()
        self.record("2026-12-20-090000", written=1, leads=[row("Real")])
        self.record("2026-12-21-090000", dry_run=True, preview=[row("Trial")])
        now = ui.state()
        self.assertEqual(([x["name"] for x in now["trial"]], [x["name"] for x in now["leads"]]), (["Trial"], ["Real"]))
        self.assertEqual(len(now["days"]), 1)                            # a trial adds nothing to a day
        self.record("2026-12-21-100000", written=1, leads=[row("After")])
        self.assertEqual(ui.state()["trial"], [])

    def test_a_damaged_record_or_an_odd_one_does_not_stop_the_page(self):
        self.write_settings()
        for name, text in (("2026-12-21-090000.json", "{ half"), ("2026-12-21-080000.json", "[]"),
                           ("2026-12-21-070000.json", '{"date": "2026-12-21", "leads": [5, null], "written": null}')):
            with open(common.data_dir("runs", name), "w", encoding="utf-8") as fh:
                fh.write(text)
        with open(common.data_dir("costs.json"), "w", encoding="utf-8") as fh:
            fh.write("{ half")
        now = ui.state()
        self.assertEqual((now["setup"], now["leads"]), ("done", []))
        self.assertIn("costs.json", now["usage"]["problem"])

    def test_a_real_run_keeps_its_first_leads_for_the_page(self):
        # The field the page reads is written by run.py: both names in one test, so neither changes alone.
        with open(os.path.join(common.REPO, "leadvark", "run.py"), encoding="utf-8") as fh:
            self.assertIn('rec["leads"] = ', fh.read())


class WhatThePageStarts(UiCase):
    def setUp(self):
        super().setUp()
        self.write_settings()

    def fake_run(self, code):
        """Runs `code` as if it were Leadvark, in a real process of its own."""
        real = subprocess.Popen
        self.asked = []
        self.patch(ui.subprocess, "Popen", lambda cmd, **kw: (self.asked.append(cmd[2:]),
                                                               real([sys.executable, "-c", code], **kw))[1])

    def test_a_run_and_its_result(self):
        self.fake_run("import sys; print('Reading 3 websites', file=sys.stderr); print('LEAD RUN x'); "
                      "print('RESULT: 3 new leads added to your CSV file.')")
        self.assertEqual(ui.start_run({"count": 3}), "")
        ui.JOB.proc.wait(20)
        self.assertEqual(self.asked, [["-m", "leadvark", "run", "--count", "3"]])
        now = ui.JOB.state()
        self.assertEqual((now["running"], now["ok"], now["line"]), (False, True, "3 new leads added to your CSV file."))
        self.assertEqual(now, dict(ui.JOB.state(), seconds=0))          # nothing changes: the page is not drawn again

    def test_a_second_run_waits_and_a_stop_is_told(self):
        self.fake_run("import sys, time; print('Screening the reviews', flush=True); time.sleep(1.5); "
                      "print('STOPPED: no Google Places key'); print('RESULT: stopped - see above'); sys.exit(1)")
        self.assertEqual(ui.start_run({"trial": True}), "")
        self.assertEqual(ui.start_run({"count": 3}), "A run is already going.")
        self.assertTrue(ui.JOB.state()["running"])
        ui.JOB.proc.wait(20)
        now = ui.JOB.state()
        self.assertEqual((now["ok"], now["line"], len(self.asked)), (False, "no Google Places key", 1))
        self.assertIn("--dry-run", self.asked[0])

    def test_an_odd_number_starts_nothing(self):
        self.fake_run("pass")
        for count in (0, -1, 101, 1.5, True, "5", None):
            self.assertIn("Choose a number", ui.start_run({"count": count}))
        self.assertEqual(self.asked, [])

    def test_the_list_opens(self):
        opened = []
        self.patch(ui.webbrowser, "open", opened.append)
        if not hasattr(os, "startfile"):
            os.startfile = None
        self.patch(os, "startfile", opened.append)
        self.assertIn("no list yet", ui.open_list({}))
        for name in ("leads.csv", "leads-2.csv", "leads-old.csv"):
            with open(common.data_dir(name), "w", encoding="utf-8") as fh:
                fh.write("x")
        os.utime(common.data_dir("leads.csv"), (1, 1))
        self.assertEqual(ui.open_list({}), "")
        self.assertTrue(opened[0].endswith("leads-2.csv"), opened)      # never a copy the user made
        self.write_settings(output={"kind": "sheet"})
        self.assertEqual((ui.open_list({}), opened[1]), ("", ui.SHEETS_HOME))

    def test_the_daily_switch_and_the_check(self):
        said = []
        self.patch(schedule, "install", lambda: said.append("on") or 0)
        self.patch(schedule, "remove", lambda: said.append("off") or 1)
        self.assertEqual(ui.switch_daily({"on": True}), "")
        self.assertIn("did not accept", ui.switch_daily({"on": False}))
        self.assertEqual(said, ["on", "off"])
        self.patch(preflight, "checks", lambda: [("Google Places key", "READY", "the key works")])
        self.assertEqual(ui.check_setup()[0]["state"], "READY")

        def broken():
            raise SystemExit("settings.json could not be read")
        self.patch(preflight, "checks", broken)
        self.assertEqual(ui.check_setup()[0]["state"], "BROKEN")


class TheTaskAsWindowsKnowsIt(HomeCase):
    def told(self, text, code=0, err=""):
        self.patch(schedule, "_ps", lambda script: subprocess.CompletedProcess([], code, text, err))
        return schedule.state()

    def test_on_off_never_ran_and_no_answer(self):
        on = self.told("state=Ready\nlast=1999-11-30T00:00:00\nnext=2026-12-23T09:00:00\n")
        self.assertEqual((on["on"], on["last"], on["next"]), (True, "", "2026-12-23T09:00:00"))
        self.assertFalse(self.told("state=Disabled\n")["on"])
        gone = self.told("none\n", code=1)
        self.assertEqual((gone["on"], gone["problem"]), (False, ""))
        self.assertIn("did not answer", self.told("", code=1, err="Windows' task scheduler did not answer")["problem"])


class WhoMayAsk(UiCase):
    """The page's server listens on this PC only. Any website open in the same browser can still send it requests."""

    def setUp(self):
        super().setUp()
        self.write_settings()
        self.server = ui.Server(0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.started = []
        self.patch(ui, "ACTIONS", {"/api/run": lambda body: self.started.append(body) or ""})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def ask(self, path, body=None, token=True, **headers):
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        if token:
            headers.setdefault("X-Leadvark", self.server.token)
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8"), resp.headers
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read().decode("utf-8"), exc.headers

    def test_only_this_page_can_read_or_press(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.ask("/api/state")[0], 200)
        for case in ({"token": False}, {"X_Leadvark": "guess"}, {"X_Leadvark": "\u00e9"}, {"Host": "evil.example:%d" % self.port}):
            self.assertEqual(self.ask("/api/state", **case)[0], 403, case)
            self.assertEqual(self.ask("/api/run", b'{"count": 5}', **case)[0], 403, case)
        self.assertEqual(self.ask("/", Host="evil.example")[0], 403)       # nor may it read the word from the page
        self.assertEqual(self.started, [])
        self.assertEqual(self.ask("/api/run", b'{"count": 5}')[0], 200)
        self.assertEqual(self.started, [{"count": 5}])

    def test_odd_requests_get_a_plain_no(self):
        for path, body, code in (("/api/none", None, 404), ("/api/none", b"{}", 404), ("/api/run", b"{ half", 400),
                                 ("/api/run", b"[1]", 400), ("/../settings.json", None, 404)):
            self.assertEqual(self.ask(path, body)[0], code, path)
        self.assertEqual(self.started, [])

    def test_the_page_carries_its_own_rules(self):
        code, page, headers = self.ask("/", token=False)
        self.assertEqual(code, 200)
        self.assertIn(self.server.token, page)
        self.assertNotIn("__", re.sub(r"\w__\w", "", page.replace("__proto__", "")))
        policy = headers["Content-Security-Policy"]
        for part in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
            self.assertIn(part, policy)
        self.assertNotIn("unsafe", policy)
        for bad in ("innerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(bad, page)
        # Nothing is loaded from the internet: the only addresses are the maker's link and the name of the drawing format.
        self.assertEqual(set(re.findall(r"https?://[^\"' ]+", page)), {"http://www.w3.org/2000/svg", "https://www.jaywael.com"})

    def test_the_same_folder_is_recognised_and_another_program_is_not(self):
        self.assertTrue(ui._already_open(self.port))
        self.assertFalse(ui._already_open(1))

    def test_opening_it_twice_opens_the_same_page(self):
        opened = []
        self.patch(ui.webbrowser, "open", opened.append)
        self.patch(ui, "FIRST_PORT", self.port)
        self.assertEqual(ui.main(), 0)
        self.assertEqual(opened, ["http://127.0.0.1:%d/" % self.port])

    def test_it_ends_by_itself_when_nobody_looks(self):
        self.patch(ui, "IDLE_SECONDS", -1)
        self.patch(ui, "FIRST_PORT", 18765)
        self.assertEqual(ui.main(open_browser=False), 0)


class ProgressLines(unittest.TestCase):
    def test_a_window_that_is_gone_does_not_stop_a_run(self):
        code = ("import sys; from leadvark import common; common.say('one'); sys.stderr.close(); common.say('two'); "
                "sys.stderr = None; common.say('three'); print('still here')")
        done = subprocess.run([sys.executable, "-c", code], cwd=common.REPO, capture_output=True, text=True, timeout=60,
                              check=False)
        self.assertEqual((done.stdout.strip(), done.stderr.strip()), ("still here", "one"))


if __name__ == "__main__":
    unittest.main()
