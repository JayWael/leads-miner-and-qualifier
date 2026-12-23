"""The thin layers between Leadvark and the outside: Google Places, the Windows scheduler, the sheet setup and the
pre-run check. No test here makes a network call or touches the real task scheduler: each fakes the one function
that would.

WHY THESE TESTS EXIST
---------------------
Each of these modules decides something costly:
whether a refused Google request stops the run or burns square after square, whether the daily task starts at all,
whether the secret token reaches the script. A mistake in any of them is invisible until a real run.
"""
import contextlib
import io
import os
import unittest

from helpers import HomeCase

from leadvark import common, costs, output as output_mod, places, preflight, schedule, sheet_setup


class FakeHttp:
    """Stands in for common.http_json: answers from a list, one answer (or HttpError) per request."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, body=None, headers=None, **kw):
        self.calls.append({"url": url, "body": body, "headers": headers or {}})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Places(HomeCase):
    def http(self, *answers):
        fake = FakeHttp(answers)
        self.patch(common, "http_json", fake)
        return fake

    def test_a_request_is_counted_under_the_price_type_of_its_field_mask(self):
        fake = self.http({"places": []})
        places.search("k", {"textQuery": "cafe"}, "viewport")
        self.assertEqual(fake.calls[0]["headers"]["X-Goog-FieldMask"], places.MASKS["viewport"])
        self.assertEqual(costs.places_used("pro"), 1)          # the area lookup is billed as Pro

    def test_a_used_up_day_stops_the_search_for_today(self):
        self.http(common.HttpError(429, '{"error": {"message": "Quota exceeded for quota metric per day"}}'))
        with self.assertRaises(places.PlacesError) as ctx:
            places.search("k", {}, "atmosphere")
        self.assertTrue(ctx.exception.daily_cap)
        self.assertFalse(ctx.exception.fatal)
        self.assertEqual(costs.places_used("atmosphere"), 1)   # Google may count a refused request

    def test_a_refused_key_stops_the_run(self):
        self.http(common.HttpError(403, '{"error": {"message": "API key not valid"}}'))
        with self.assertRaises(places.PlacesError) as ctx:
            places.search("k", {}, "atmosphere")
        self.assertTrue(ctx.exception.fatal)

    def test_a_network_failure_is_neither_fatal_nor_counted(self):
        self.http(common.HttpError(0, "TimeoutError: timed out"))
        with self.assertRaises(places.PlacesError) as ctx:
            places.search("k", {}, "atmosphere")
        self.assertFalse(ctx.exception.fatal or ctx.exception.daily_cap)
        self.assertEqual(costs.places_used("atmosphere"), 0)

    def test_the_key_test_uses_the_free_ids_only_search(self):
        fake = self.http({"places": [{"id": "x"}]})
        ok, _ = places.probe_key("k", "DE")
        self.assertTrue(ok)
        self.assertEqual(fake.calls[0]["headers"]["X-Goog-FieldMask"], places.MASKS["ids"])
        self.assertEqual(fake.calls[0]["body"]["regionCode"], "DE")

    def test_an_area_google_does_not_know_is_a_clear_error(self):
        self.http({"places": [{"id": "x", "displayName": {"text": "Nowhere"}}]})   # no viewport
        with self.assertRaises(places.PlacesError):
            places.area_viewport("k", "Nowhere Town")

    def test_a_failed_later_page_keeps_the_pages_already_paid_for(self):
        self.patch(__import__("time"), "sleep", lambda s: None)
        answers = [{"places": [{"id": "a"}], "nextPageToken": "t1"}]

        def search(key, body, mask_name, tally):
            if answers:
                tally.append("atmosphere")
                return answers.pop(0)
            raise places.PlacesError("Google is busy (HTTP 503)")
        self.patch(places, "search", search)
        s = self.settings()
        with self.assertRaises(places.PlacesError) as caught:
            places.search_box("k", {"lat": 53.4, "lng": -2.3, "step": 0.1}, s["categories"][0], s)
        got, paid = caught.exception.partial
        self.assertEqual(([p["id"] for p in got], paid), (["a"], 1))

    def test_a_square_search_pages_at_most_three_times(self):
        self.patch(__import__("time"), "sleep", lambda s: None)
        fake = self.http({"places": [{"id": "a"}], "nextPageToken": "t1"},
                         {"places": [{"id": "b"}], "nextPageToken": "t2"},
                         {"places": [{"id": "c"}], "nextPageToken": "t3"})
        s = self.settings(leads__include_service_area=True)
        found, requests = places.search_box("k", {"lat": 53.4, "lng": -2.3, "step": 0.1},
                                            s["categories"][0], s)
        self.assertEqual([p["id"] for p in found], ["a", "b", "c"])
        self.assertEqual(requests, 3)
        first, last = fake.calls[0]["body"], fake.calls[2]["body"]
        self.assertEqual(first["includedType"], "restaurant")
        self.assertTrue(first["includePureServiceAreaBusinesses"])
        self.assertEqual(first["regionCode"], "GB")
        rect = first["locationRestriction"]["rectangle"]
        self.assertAlmostEqual(rect["high"]["latitude"] - rect["low"]["latitude"], 0.1)
        self.assertEqual(last["pageToken"], "t2")
        self.assertNotIn("pageToken", first)


class Schedule(HomeCase):
    def setUp(self):
        super().setUp()
        self.scripts = []

        class Done:
            returncode, stdout, stderr = 0, "ok", ""
        self.patch(schedule, "_ps", lambda script: (self.scripts.append(script), Done())[1])
        self.write_settings(dict(__import__("helpers").SETTINGS, schedule={"days": ["mon", "Wed", "FRIDAY"],
                                                                           "time": "08:30"}))

    def test_the_task_runs_pythonw_on_the_chosen_days(self):
        self.patch(schedule, "pythonw", lambda: r"C:\Users\O'Brien\leads\.venv\Scripts\pythonw.exe")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(schedule.install(), 0)
        script = self.scripts[0]
        self.assertIn("-DaysOfWeek Monday,Wednesday,Friday", script)
        self.assertIn("-At '08:30'", script)
        self.assertIn(r"'C:\Users\O''Brien\leads\.venv\Scripts\pythonw.exe'", script)   # quote doubled, not broken
        self.assertIn("-Argument '-m leadvark daily'", script)
        self.assertIn("-MultipleInstances IgnoreNew", script)

    def test_the_task_from_before_the_new_name_goes_away(self):
        # Left alone, it would start a command that no longer exists, beside the new task.
        self.patch(schedule, "pythonw", lambda: "C:\\leads\\pythonw.exe")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual((schedule.install(), schedule.remove()), (0, 0))
        for script in self.scripts:
            self.assertIn("Get-ScheduledTask -TaskName '%s'" % schedule.OLD_TASK, script)
            self.assertIn("-TaskName '%s'" % schedule.TASK, script)

    def test_no_environment_means_no_task(self):
        self.patch(schedule, "pythonw", lambda: "")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(schedule.install(), 1)
        self.assertEqual(self.scripts, [])


class SheetSetup(HomeCase):
    def quiet(self, fn, *args, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn(*args, **kw)

    def test_the_token_goes_into_the_copy_and_nowhere_else(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sheet_setup.make_copy(no_open=True), 0)
        token = common.load_json(output_mod.sheet_config_path(), {})["token"]
        with open(sheet_setup.local_copy_path(), encoding="utf-8") as fh:
            copy = fh.read()
        self.assertIn("var TOKEN = '%s';" % token, copy)
        self.assertIn("PASTE-TOKEN-HERE", copy)        # the shipped "not set up yet" check inside doPost stays
        with open(os.path.join(common.REPO, "apps-script", "Code.gs"), encoding="utf-8") as fh:
            self.assertNotIn(token, fh.read())

    def test_a_second_run_keeps_the_same_token(self):
        self.quiet(sheet_setup.make_copy, no_open=True)
        first = common.load_json(output_mod.sheet_config_path(), {})["token"]
        self.quiet(sheet_setup.make_copy, no_open=True)
        self.assertEqual(common.load_json(output_mod.sheet_config_path(), {})["token"], first)

    def test_only_a_web_app_address_is_saved(self):
        self.quiet(sheet_setup.make_copy, no_open=True)
        self.assertEqual(self.quiet(sheet_setup.save_url, "https://example.com/exec"), 1)
        self.assertNotIn("url", common.load_json(output_mod.sheet_config_path(), {}))

    def test_a_working_address_is_saved_and_tested(self):
        self.quiet(sheet_setup.make_copy, no_open=True)
        self.patch(output_mod.SheetOutput, "ping", lambda self: {"header_ok": True, "rows": 1})
        url = "https://script.google.com/macros/s/abc/exec"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sheet_setup.save_url(url), 0)
        self.assertEqual(common.load_json(output_mod.sheet_config_path(), {})["url"], url)
        self.assertIn("it has 1 lead row.", out.getvalue())


class Preflight(HomeCase):
    def test_states_without_keys(self):
        self.write_settings()
        found = {name: (state, note) for name, state, note in preflight.checks()}
        self.assertEqual(found["python packages"][0], "READY")
        self.assertEqual(found["Google Places key"][0], "MISSING")
        self.assertEqual(found["Gemini key (AI screener)"][0], "MISSING")
        self.assertEqual(found["Apify key"], ("READY", "not used by your settings"))

    def test_a_refused_places_key_is_broken_not_missing(self):
        self.write_settings()
        self.write_key("places")
        self.patch(places, "probe_key", lambda key, region="": (False, "Google refused the request (HTTP 403)"))
        found = {name: state for name, state, _ in preflight.checks()}
        self.assertEqual(found["Google Places key"], "BROKEN")

    def test_an_old_sheet_script_asks_for_an_update(self):
        import copy
        from helpers import SETTINGS
        raw = copy.deepcopy(SETTINGS)
        raw["output"] = {"kind": "sheet"}
        self.write_settings(raw)
        common.save_json(output_mod.sheet_config_path(), {"url": "https://script.google.com/macros/s/x/exec",
                                                          "token": "t"})
        self.patch(output_mod.SheetOutput, "ping", lambda self: {"ok": True, "header_ok": True, "rows": 3})
        state, note = {n: (st, no) for n, st, no in preflight.checks()}["Google Sheet"]
        self.assertEqual(state, "UPDATE")
        self.assertIn("version 1, Leadvark's is %s" % sheet_setup.script_version(), note)
        self.patch(output_mod.SheetOutput, "ping",
                   lambda self: {"ok": True, "header_ok": True, "rows": 3, "version": sheet_setup.script_version()})
        self.assertEqual({n: st for n, st, _ in preflight.checks()}["Google Sheet"], "READY")

    def test_a_missing_excel_package_is_reported(self):
        self.write_settings()
        real = preflight.importlib.util.find_spec
        self.patch(preflight.importlib.util, "find_spec", lambda m: None if m == "openpyxl" else real(m))
        found = {name: (state, note) for name, state, note in preflight.checks()}
        self.assertEqual(found["python packages"][0], "BROKEN")
        self.assertIn("openpyxl", found["python packages"][1])


class Commands(HomeCase):
    """`python -m leadvark <command>` as the user (or their Claude) types it."""

    def run_cli(self, *argv):
        from leadvark import __main__ as cli
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_status_uses_plain_words_and_the_budgets(self):
        self.write_settings()
        costs.add_places("atmosphere", 3)
        code, text = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("3 with reviews (your limit 950)", text)
        for jargon in ("atmosphere", "enterprise", " pro "):
            self.assertNotIn(jargon, text)

    def test_an_unknown_key_name_or_place_is_a_plain_refusal(self):
        self.assertEqual(self.run_cli("key", "openai")[0], 1)
        self.assertEqual(self.run_cli("forget", "not-a-place")[0], 1)

    def test_an_unknown_command_is_refused_by_the_parser(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("mine-everything")


if __name__ == "__main__":
    unittest.main()


class ApifyRuns(HomeCase):
    """A paid Apify run is started at most once, and never left charging after Leadvark moves on."""

    def test_a_timed_out_start_is_not_sent_again(self):
        import socket
        import urllib.error
        sent = []

        def urlopen(req, timeout=None):
            sent.append(req.full_url)
            raise urllib.error.URLError(TimeoutError("timed out"))
        self.patch(common.urllib.request, "urlopen", urlopen)
        self.patch(common.time, "sleep", lambda s: None)
        with self.assertRaises(common.HttpError):
            common.http_json("https://api.example/acts/x/runs", {"a": 1}, retries=3, once_only=True)
        self.assertEqual(len(sent), 1)
        # A request that surely never left the PC (the name did not resolve) is safe to send again.
        sent.clear()

        def no_dns(req, timeout=None):
            sent.append(req.full_url)
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        self.patch(common.urllib.request, "urlopen", no_dns)
        with self.assertRaises(common.HttpError):
            common.http_json("https://api.example/acts/x/runs", {"a": 1}, retries=3, once_only=True)
        self.assertEqual(len(sent), 3)

    def loopback(self, answer):
        """A one-shot local server that sends `answer` (raw bytes) to every request; returns its address and
        the list of requests it saw."""
        import socket
        import threading
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        seen = []

        def serve():
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                got = b""
                while b"\r\n\r\n" not in got:                # the whole request, so closing sends no reset
                    got += conn.recv(65536)
                head, _, body = got.partition(b"\r\n\r\n")
                want = int(([h.split(b":")[1] for h in head.split(b"\r\n") if h.lower().startswith(b"content-length")]
                            or [b"0"])[0])
                while len(body) < want:
                    body += conn.recv(65536)
                seen.append(1)
                conn.sendall(answer)
                conn.shutdown(socket.SHUT_WR)
                conn.close()
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(srv.close)
        return "http://127.0.0.1:%d/x" % srv.getsockname()[1], seen

    def test_an_answer_cut_off_halfway_is_a_plain_error_and_retried(self):
        url, seen = self.loopback(b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{\"ok\": tr")
        self.patch(common.time, "sleep", lambda s: None)
        with self.assertRaises(common.HttpError) as caught:
            common.http_json(url, {"a": 1}, retries=3)
        self.assertIn("IncompleteRead", str(caught.exception))
        self.assertEqual(len(seen), 3)                       # retried like a dropped connection
        seen.clear()
        with self.assertRaises(common.HttpError):
            common.http_json(url, {"a": 1}, retries=3, once_only=True)
        self.assertEqual(len(seen), 1)                       # but a paid start is never sent twice

    def test_an_error_answer_cut_off_halfway_is_retried_like_any_busy_answer(self):
        url, seen = self.loopback(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 1000\r\n\r\nbusy now..")
        self.patch(common.time, "sleep", lambda s: None)
        with self.assertRaises(common.HttpError) as caught:
            common.http_json(url, {"a": 1}, retries=3)
        self.assertEqual((caught.exception.code, len(seen)), (503, 3))
        seen.clear()
        url, seen = self.loopback(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 1000\r\n\r\nbad")
        with self.assertRaises(common.HttpError) as caught:
            common.http_json(url, {"a": 1}, retries=3)
        self.assertEqual((caught.exception.code, len(seen)), (400, 1))

    def test_a_once_only_request_is_not_sent_again_after_a_garbled_answer(self):
        url, seen = self.loopback(b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\n<html>hi</html>")
        self.patch(common.time, "sleep", lambda s: None)
        with self.assertRaises(common.HttpError):
            common.http_json(url, {"a": 1}, retries=3, once_only=True)
        self.assertEqual(len(seen), 1)

    def test_a_vpns_made_up_addresses_are_let_through_only_behind_that_vpn(self):
        def names(google, site):
            self.patch(common, "_resolve", lambda host, port: [(2, 1, 6, "", (
                google if host == "places.googleapis.com" else site, 0))])
        for google, site, refused in (("198.18.0.4", "198.18.0.9", False), ("fc00::4", "fc00::9", False),
                                      ("142.250.1.1", "198.18.0.9", True), ("198.18.0.4", "192.168.1.1", True)):
            names(google, site)
            if refused:
                with self.assertRaises(common.HttpError):
                    common.public_only("https://bar.example/")
            else:
                common.public_only("https://bar.example/")

    def test_a_private_address_behind_nat64_is_refused(self):
        self.patch(common, "_resolve", lambda host, port: [(None, None, None, None, ("64:ff9b::c0a8:101", 0))])
        with self.assertRaises(common.HttpError):
            common.public_only("https://router.example/")
        self.patch(common, "_resolve", lambda host, port: [(None, None, None, None, ("64:ff9b::808:808", 0))])
        common.public_only("https://dns.example/")            # 8.8.8.8 inside: public, let through

    def test_a_file_being_swapped_in_is_read_after_a_moment(self):
        path = os.path.join(self.home, "x.json")
        common.save_json(path, {"n": 1})
        real_open, tries = open, []

        def flaky_open(p, *a, **k):
            if p == path and not tries:
                tries.append(1)
                raise PermissionError(13, "in use")
            return real_open(p, *a, **k)
        self.patch(common.time, "sleep", lambda s: None)
        import builtins
        self.patch(builtins, "open", flaky_open)
        self.assertEqual(common.load_json(path, {}), {"n": 1})

    def test_a_run_still_going_at_the_deadline_is_aborted_and_fully_counted(self):
        from leadvark import apify
        http = FakeHttp([{"data": {"id": "r1", "status": "RUNNING", "usageTotalUsd": 0.01}},   # the last poll
                         {"data": {"id": "r1", "status": "ABORTING"}},                         # the abort
                         {"data": {"id": "r1", "status": "ABORTED", "usageTotalUsd": 0.05}}])  # final cost
        self.patch(common, "http_json", http)
        self.patch(apify.time, "sleep", lambda s: None)
        clock = iter([0, 0, 10 ** 6, 10 ** 6])
        self.patch(apify.time, "time", lambda: next(clock))
        client = apify.Apify("token", {"apify_monthly_usd": 1.0})
        run = client.wait({"id": "r1", "status": "RUNNING"}, timeout_s=60)
        self.assertTrue(http.calls[1]["url"].endswith("/actor-runs/r1/abort"))
        self.assertEqual(run["status"], "ABORTED")
        before = costs.apify_spent()
        with self.assertRaises(apify.ApifyError):
            client.finish("actor", run)
        self.assertAlmostEqual(costs.apify_spent() - before, 0.05)
