"""The fault test: whole offline runs in which each outside service fails in each way we know of.

WHY THIS TEST EXISTS: review after review found the next case of the same few kinds of problem: an outside call
failing in a way nobody listed, side-by-side workers, "is today finished?". Instead of waiting for a reviewer to
find the next one, this test breaks every outside service in every way below, at the first call, a later
call and every call from one point on, with one worker and with several, and checks the same promises each time:

1. the run never crashes: it ends with a report, finished or stopped;
2. every answer a paid service sent is in the spending record, and no cap is passed;
3. no business is written twice, across the faulty run and the clean retry after it;
4. a review the AI did not answer leaves the Review Signal blank, never "checked, nothing found" (0);
5. a run is "finished" only when it found what was asked or searched every square there was, and a square counts as
   searched only when Google really answered for it;
6. the report's numbers match the file and the spending record;
7. a service that is down is given up on quickly, not hammered (each limit is tied to the code's own settings);
8. a row says only what was found out: this PC losing its own connection never becomes "the domain may have expired"
   or a lead without the email its site shows.

The same promises are then checked in other SCENES (the user's settings, not only the default ones: a named area, each
kind of output, the ads and hiring checks), on a day cut short twice, and with one odd field anywhere in an answer.
WHY SCENES: a rule held in the default scene and was missing right beside it in the others.

ONLY THE NETWORK IS FAKE. The fake stands where urllib meets the internet (urllib.request.urlopen for the services,
common._open for the websites), so Leadvark's own request, retry, parsing and error code runs unchanged; the
existing whole-run tests (test_run.py) replace whole modules instead, which is why they could not catch these.
"""
import contextlib
import copy
import csv
import email.message
import http.client
import io
import json
import os
import re
import socket
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import Counter

import openpyxl

from helpers import HomeCase, SETTINGS, TODAY, places_fixture

from leadvark import (apify, common, costs, db, jev, leadnorm, onboard, output, places, run, screener, signals, sweep,
                   website)

# Ways a call can fail. "cut" = the answer stops halfway (Wi-Fi dropped); "busy_cut" = an error answer that is
# itself cut off; "empty" = a "200 OK" with nothing in it; "odd" = valid JSON of the wrong shape; "inner" = the right
# outer shape, nonsense inside.
SERVICE_FAULTS = ("timeout", "reset", "dns", "cut", "busy", "busy_cut", "refused", "quota", "garbage", "empty",
                  "odd", "null", "inner", "unforeseen")
SITE_FAULTS = ("timeout", "reset", "dns", "cut", "busy", "refused", "garbage", "unforeseen")

SHEET_URL = "https://script.google.com/macros/s/fake/exec"
# What a field can hold instead of what we expect. The last three are numbers JSON can carry and code rarely expects.
ODD = ({"a": 1}, [1, "x"], 7, True, None, "", "x", float("nan"), float("inf"), -10 ** 400)

JEV_COST = 0.00002
LEVELS_LINE = re.compile(r"^- (\w+): ", re.M)
REVIEW_BLOCK = re.compile(r"^Review id (\S+):\n((?:  \[\d+\] .*\n?)+)", re.M)


def odd_variants(value):
    """Copies of a JSON record, each with one part (at any depth) replaced by each of ODD."""
    for odd in ODD:
        yield copy.deepcopy(odd)
    if isinstance(value, dict):
        for k in value:
            yield {x: v for x, v in value.items() if x != k}
            for inner in odd_variants(value[k]):
                yield dict(value, **{k: inner})
    elif isinstance(value, list):
        for i in range(len(value)):
            for inner in odd_variants(value[i]):
                yield value[:i] + [inner] + value[i + 1:]


class Clock:
    """Stands in for the time module where the code waits for something to end: a wait passes at once."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Body:
    """A response body; `cut` makes it stop halfway, as when the connection drops."""

    def __init__(self, data, cut=False):
        self.data, self.cut, self.pos = data, cut, 0

    def read(self, n=-1):
        if self.cut:
            raise http.client.IncompleteRead(self.data[:5])
        n = len(self.data) - self.pos if n is None or n < 0 else n
        chunk = self.data[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk


class Response(Body):
    def __init__(self, url, data, cut=False):
        super().__init__(data, cut)
        self.url, self.status = url, 200
        self.headers = email.message.Message()
        self.headers["Content-Type"] = "text/html; charset=utf-8"

    read1 = Body.read

    def geturl(self):
        return self.url

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _error(url, code, text, cut=False):
    hdrs = email.message.Message()
    return urllib.error.HTTPError(url, code, "error", hdrs, Body(text.encode(), cut=cut))


class NoticePage(Exception):
    """A plain-http page was replaced by the internet provider's notice page (FakeNet.open_page answers it)."""


class FakeNet:
    """Google Places, Gemini, Apify, the Google Sheet's script and the businesses' websites, with one fault plan:
    (service, mode, first, every).

    `first` = the index of the first call of that service to fail; `every` = keep failing from then on (an outage)
    or fail that one call only (a blip). The service "pc" is this PC's own connection: from the website call `first`
    on, nothing at all gets through, for `every` calls (True = until the plan is taken away). Its modes "router",
    "notice" and "proxy" are a dropped line where something nearby still answers: a router giving every name its own
    address, a provider's notice page and an office proxy's error in place of every plain-http page."""

    def __init__(self, plan=None):
        self.plan = plan
        self.service = plan[0] if plan else None              # what the plan was about, also after it is taken away
        self.calls = {"places": 0, "gemini": 0, "jev": 0, "site": 0, "apify": 0, "sheet": 0}
        self.billed = {"places": 0, "gemini": 0, "jev": 0, "apify": 0, "sheet": 0, "apify_usd": 0.0}    # what would be billed
        self.lock = threading.Lock()                          # the site readers call side by side
        self.offline_calls = 0
        self.sheet_rows, self.sheet_batches = [], {}
        self.texts, self.names, self.datasets, self.runs = {}, {}, {}, {}
        self.odd_items = False                                # Apify's results come with odd fields among them
        self.answered = set()                                 # review texts (as sentences) the AI answered
        self.pages = {}

    # --- what each service answers when nothing goes wrong ---

    def places_answer(self, body):
        if "locationRestriction" not in body:                 # "where is Manchester?"
            return {"places": [{"formattedAddress": "Manchester, UK", "types": ["locality"], "viewport": {
                "low": {"latitude": 53.42, "longitude": -2.32}, "high": {"latitude": 53.55, "longitude": -2.15}}}]}
        box = body["locationRestriction"]["rectangle"]
        lat = min(max(53.4808, box["low"]["latitude"]), box["high"]["latitude"])
        lng = min(max(-2.2426, box["low"]["longitude"]), box["high"]["longitude"])
        out = []
        for i in range(4):
            key = "%.4f%.4f%d" % (box["low"]["latitude"], box["low"]["longitude"], i)
            n = int(re.sub(r"\D", "", key)) % 9000 + 1000
            word = "".join(chr(97 + int(d)) for d in str(n))                   # a made-up word, unique per place
            p = copy.deepcopy(places_fixture()[0])
            p.update(id="ChIJfault%s" % re.sub(r"\W", "", key), displayName={"text": "%s Kitchen" % word.title()},
                     formattedAddress="%d %s Street, Manchester M1 1AA, UK" % (n, word.title()),
                     location={"latitude": lat - 0.0001 * i, "longitude": lng + 0.0001 * i},
                     internationalPhoneNumber="+44 161 496 %04d" % n, nationalPhoneNumber="0161 496 %04d" % n,
                     googleMapsUri="https://maps.google.com/?cid=9%d" % n, userRatingCount=40 + i)
            p["addressComponents"] = [c for c in p["addressComponents"] if "route" not in c["types"]
                                      and "street_number" not in c["types"]] + [
                {"longText": str(n), "shortText": str(n), "types": ["street_number"]},
                {"longText": "%s Street" % word.title(), "shortText": "%s St" % word.title(), "types": ["route"]}]
            if i % 2:
                p.pop("websiteUri", None)
            else:
                p["websiteUri"] = "https://%s.example/" % word
                self.pages[word + ".example"] = (
                    "<html><head><title>%s Kitchen</title></head><body><h1>%s Kitchen</h1><p>Call 0161 496 %04d. "
                    "Open 09.00 - 17.00.</p><p>Manchester</p><a href=\"mailto:hello@%s.example\">Email us</a>"
                    "<a href=\"https://www.facebook.com/%skitchen\">Facebook</a></body></html>"
                    % (word.title(), word.title(), n, word, word)).encode()
            # A pest seen (the AI answers "clear"), the keyword "bug" about something else (sent to the AI, which
            # answers "no": a true 0), and no keyword at all (never sent: also a true 0).
            # The control character and the half emoji are what real review texts carry now and then.
            text = ["Food was fine. Then we saw a mouse\x0b near our table \ud83d.",
                    "Their booking page had a bug, so we phoned. Lovely evening.",
                    "Lovely staff and a great risotto.",
                    "A bug in the card machine slowed the bill. Great pasta."][i]
            self.texts[p["id"]] = text
            self.names[p["id"]] = p["displayName"]["text"]
            p["reviews"] = [dict(p["reviews"][0], text={"text": text, "languageCode": "en"},
                                 originalText={"text": text, "languageCode": "en"})]
            out.append(p)
        return {"places": out}

    def gemini_answer(self, body):
        prompt = body["contents"][0]["parts"][0]["text"]
        levels = LEVELS_LINE.findall(prompt)
        answers, texts = [], []
        for rid, block in REVIEW_BLOCK.findall(prompt):
            sents = re.findall(r"\[(\d+)\] (.*)", block)
            hit = [int(i) for i, s in sents if "mouse" in s.lower()]
            answers.append({"id": rid, "answer": levels[0] if hit else levels[-1], "sentence": hit[0] if hit else 0})
            texts.append(tuple(s.strip() for _, s in sents))
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(answers)}]}}]}, texts

    def jev_answer(self, body):
        """The same answers as gemini_answer, in Jev's shape: one review, and the options' keys."""
        if "answer" not in body["questions"]:                 # the AI checks (checks.py): numbered questions
            name = body["state"].splitlines()[0]
            hit = zlib.crc32(name.encode()) % 3 == 0          # every third business: a chain, or the user's own "no"
            out = {i: {"type": "choice", "confidence": 0.9, "choice": next(
                (n for n, text in q["criteria"].items() if hit and text.startswith(("It is a branch", "It is open"))), "1")}
                   for i, q in body["questions"].items()}
            return {"answers": out, "usage": {"input_tokens": 300, "cost": JEV_COST}}, None
        levels, options = list(body["questions"]["answer"]["criteria"]), (
            body["questions"].get("sentence") or {"criteria": {"1": body["state"].replace("Review: ", "", 1)}})["criteria"]
        hit = [i for i, s in options.items() if "mouse" in s.lower()]
        return {"answers": {"answer": {"type": "choice", "choice": levels[0] if hit else levels[-1]},
                            "sentence": {"type": "choice", "choice": hit[0] if hit else "1"}},
                "usage": {"input_tokens": 500, "cost": JEV_COST}}, tuple(s.strip() for s in options.values())

    def apify(self, url, body, mode):
        """Apify's account, run and result endpoints. A paid run is billed once it has started, whatever answer
        then comes back; it has not started when the request never left (dns) or was refused."""
        parts = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(parts.query)
        if parts.path.endswith("/users/me/limits"):
            return {"data": {"current": {"monthlyUsageUsd": 0.0}, "limits": {"maxMonthlyUsageUsd": 5.0}}}
        if "/acts/" in parts.path:
            cap = float(query["maxTotalChargeUsd"][0])
            k = "%d" % len(self.runs)
            stuck = mode == "running_gone"                   # still running when Apify stops answering
            self.runs["run" + k] = {"id": "run" + k, "status": "RUNNING" if stuck else "SUCCEEDED",
                                    "defaultDatasetId": "ds" + k, "usageTotalUsd": 0.001 if stuck else
                                    round(cap / 2, 4)}
            self.datasets["ds" + k] = dict(body, actor=parts.path.split("/acts/")[1].split("/")[0])
            if mode not in ("dns", "refused", "quota"):
                self.billed["apify_usd"] += cap if stuck else round(cap / 2, 4)
            return {"data": self.runs["run" + k]}
        if "/actor-runs/" in parts.path:
            return {"data": self.runs[parts.path.split("/actor-runs/")[1].split("/")[0]]}
        ds = self.datasets[parts.path.split("/datasets/")[1].split("/")[0]]
        if int((query.get("offset") or ["0"])[0]):
            return []
        good = self.apify_results(ds)
        if not self.odd_items:
            return good
        odd = [v for item in good[:1] for v in odd_variants(item)]
        for i, v in enumerate(odd):                           # its own id: a repeated review is skipped unread
            if isinstance(v, dict) and good[0].get("review_id") and v.get("review_id") == good[0]["review_id"]:
                v["review_id"] += " odd %d" % i
        return odd + good

    def apify_results(self, ds):
        """What each Apify tool answers for its input."""
        if ds["actor"] == apify.GOOGLE_ADS_ACTOR:
            return [{"startUrl": "https://adstransparency.google.com/?region=GB&domain=%s" % d,
                     "lastShown": "2026-12-10", "advertiserName": "Kitchen Ltd"} for d in ds["domains"]]
        if ds["actor"] == apify.FACEBOOK_ADS_ACTOR:
            return [{"url": u["url"], "ad_archive_id": "77", "is_active": True, "start_date_formatted": "2026-12-01"}
                    for u in ds["urls"]]
        if ds["actor"] == apify.INDEED_ACTOR:
            return [{"key": pid, "employer": {"name": name}, "company": "", "location": {"city": "Manchester"},
                     "title": "Cook", "datePublished": "2026-12-10", "expired": False}
                    for pid, name in self.names.items()]
        word = re.compile(r"\b%s\b" % re.escape(ds["searchKeyword"]), re.I)
        return [{"review_id": "%s-%s" % (pid, ds["searchKeyword"]), "place_id": pid, "content": self.texts[pid],
                 "rating": 2, "reviewed_at": "2026-11-20", "scraped_at": "2026-12-20T08:00:00", "fid": "0x1:0x2"}
                for pid in ds["place_ids"] if word.search(self.texts.get(pid, ""))]

    def sheet(self, body):
        """apps-script/Code.gs in short (tests/apps_script_harness.js runs the real one): a repeated batch is
        answered again and written once."""
        rows = self.sheet_rows
        if body["action"] == "ping":
            return {"ok": True, "header_ok": True, "rows": len(rows), "rows_left": 1000}
        if body["action"] == "keys":
            col = ("Place ID", "Phone (international)", "Business Name", "Street")
            return {"ok": True, "total": len(rows), "offset": body["offset"],
                    "keys": [[r[c] for c in col] for r in rows[body["offset"]:]]}
        if body["action"] == "append":
            if body["batch"] not in self.sheet_batches:
                first = len(rows) + 2
                rows.extend({c: str(v) for c, v in zip(body["columns"], r)} for r in body["rows"])
                self.sheet_batches[body["batch"]] = {"ok": True, "appended": len(body["rows"]), "first_row": first,
                                                     "last_row": len(rows) + 1}
            return self.sheet_batches[body["batch"]]
        return {"ok": True, "rows": [list(r.values()) for r in rows[body["first_row"] - 2:body["last_row"] - 1]]}

    # --- the fault plan ---

    def fault_for(self, service):
        with self.lock:
            n = self.calls[service]
            self.calls[service] += 1
        if not self.plan or self.plan[0] != service:
            return None
        _, mode, first, every = self.plan
        return mode if (n == first or (every and n >= first)) else None

    def check_pc(self, url):
        """Raise when this PC is offline (the "pc" plan)."""
        if not self.plan or self.plan[0] != "pc":
            return
        _, mode, first, every = self.plan
        with self.lock:
            if self.calls["site"] < first or (every is not True and self.offline_calls >= every):
                return
            self.offline_calls += 1
        if mode == "router" and url != common.ONLINE_PAGE:    # the https address of Google just fails (below)
            err = common.HttpError(0, "the address points into a private network", url)
            err.private = True
            raise err
        if mode in ("notice", "proxy") and url.startswith("http://"):
            if mode == "proxy":
                raise _error(url, 503, "no connection")
            raise NoticePage(url)
        self.raise_or_answer("site", url, "reset" if mode in ("router", "notice", "proxy") else mode, None, None)

    def name_gone(self, host):
        """What the internet's address book says of a site: gone only when the plan is about that very thing."""
        return bool(self.plan) and self.plan[:2] == ("site", "dns") and host in self.pages

    def raise_or_answer(self, service, url, mode, payload, odd_inner):
        """Act out `mode` for a JSON service; return the Response for a normal answer."""
        if mode == "timeout":
            raise socket.timeout("timed out")
        if mode == "reset":
            raise ConnectionResetError(10054, "An existing connection was forcibly closed by the remote host")
        if mode == "dns":
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        if mode == "busy":
            raise _error(url, 503, '{"error": {"message": "The service is currently unavailable."}}')
        if mode == "busy_cut":
            raise _error(url, 503, '{"error": {"message": "The service is curr', cut=True)
        if mode == "refused":
            raise _error(url, 403, '{"error": {"message": "The caller does not have permission"}}')
        if mode == "quota":
            raise _error(url, 429, '{"error": {"message": "Quota exceeded for quota metric requests per day"}}')
        if mode == "unforeseen":
            raise ValueError("an error nobody listed")
        self.billed[service] += 1                             # from here on, a "200 OK" was sent: it is billed
        data = {"cut": json.dumps(payload).encode(), "garbage": b"<html><body>Service busy</body></html>",
                "empty": b"", "odd": b"[1, 2, 3]", "null": b"null", "inner": json.dumps(odd_inner).encode()}.get(
            mode, json.dumps(payload).encode())
        return Response(url, data, cut=(mode == "cut"))

    # --- the two doors to the internet ---

    def urlopen(self, req, timeout=None):
        url = req.full_url
        self.check_pc(url)
        body = json.loads(req.data.decode()) if req.data else {}
        if "places.googleapis.com" in url:
            mode = self.fault_for("places")
            return self.raise_or_answer("places", url, mode, self.places_answer(body), {"places": "not a list"})
        if "generativelanguage.googleapis.com" in url:
            mode = self.fault_for("gemini")
            payload, texts = self.gemini_answer(body)
            resp = self.raise_or_answer("gemini", url, mode, payload,
                                        {"candidates": [{"content": {"parts": [{"text": "[\"x\", 7]"}]}}]})
            if mode is None:
                self.answered.update(texts)
            return resp
        if "openrouter.ai" in url:
            mode = self.fault_for("jev")
            payload, text = self.jev_answer(body)
            resp = self.raise_or_answer("jev", url, mode, payload, {"answers": {"answer": {"choice": "maybe"}}})
            if mode is None and text:
                self.answered.add(text)
            return resp
        if "api.apify.com" in url:
            mode = self.fault_for("apify")
            if mode == "running_gone" and ("/acts/" not in url or self.runs):
                mode = "dns"                                  # after that one start, Apify cannot be reached
            payload = self.apify(url, body, mode)
            inner = ([{"review_id": ["x"], "place_id": {"a": 1}, "content": 7}, 3] if isinstance(payload, list)
                     else {"data": "not a run"})
            return self.raise_or_answer("apify", url, mode, payload, inner)
        if url == SHEET_URL:
            mode = self.fault_for("sheet")
            # The worst case: the rows are written although the answer never arrives.
            answer = self.sheet(body) if mode not in ("dns", "refused", "quota") else None
            return self.raise_or_answer("sheet", url, mode, answer,
                                        {"ok": True, "keys": "x", "total": "many", "rows_left": "lots", "rows": 7})
        raise AssertionError("an unexpected service was called: %s" % url)

    def open_page(self, req, timeout):
        url = req.full_url
        host = urllib.parse.urlsplit(url).hostname or ""
        try:
            self.check_pc(url)
        except NoticePage:
            return Response("http://notice.provider.example/", b"<html><body>You are offline</body></html>")
        if url == common.ONLINE_PAGE:
            raise _error(url, 404, "not found")               # what Google answers there: it means "online"
        if url.endswith("/robots.txt") or host not in self.pages:
            raise _error(url, 404, "not found")
        mode = self.fault_for("site")
        if mode in ("timeout", "reset", "dns", "unforeseen"):
            self.raise_or_answer("site", url, mode, None, None)
        if mode == "busy":
            raise _error(url, 503, "busy")
        if mode == "refused":
            raise _error(url, 403, "forbidden")
        data = self.pages[host] if urllib.parse.urlsplit(url).path in ("", "/") else b"<html><body></body></html>"
        if mode == "garbage":
            data = bytes(range(256)) * 50
        return Response(url, data, cut=(mode == "cut"))


class Faults(HomeCase):
    """Each case: a faulty run, the promises, then a clean retry and the promises again."""

    COUNT = 8
    apify_reviews = False                                     # the Apify cases search reviews through Apify
    named_area = False                                        # "Manchester, UK" instead of a circle on the map
    paid_checks = False                                       # ads and hiring on
    kind = "csv"
    screener, jev_budget = "gemini", 1.0
    ai_checks = {}                                            # the `checks` settings of the AI-check scenes

    def setUp(self):
        super().setUp()
        self.write_key("places")
        self.write_key("gemini")
        self.write_key("openrouter")
        self.patch(time, "sleep", lambda s: None)             # retry waits and pacing take no time here
        self.patch(website, "mx_status", lambda domain, cache=None: "ok")
        # The private-address check looks each site's name up before reading it: every fake site is "public".
        self.patch(common, "_resolve", lambda host, port: [(2, 1, 6, "", ("93.184.215.14", 0))])

    def raw(self, workers):
        raw = copy.deepcopy(SETTINGS)
        if self.apify_reviews:
            raw["signals"]["review_complaints"].update(source="apify", apify_per_place=10)
        if self.named_area:
            raw["area"]["areas"] = [{"name": "Manchester, UK"}]
        else:
            raw["area"]["areas"][0]["radius_km"] = 9             # several map squares
        if self.paid_checks:
            raw["signals"].update(ads={"on": True, "google": True, "facebook": True},
                                  hiring={"on": True, "job_titles": ["cook", "chef"], "location": "Manchester"})
        raw["signals"]["review_complaints"]["screener"] = self.screener
        raw["checks"] = self.ai_checks
        raw["output"] = {"kind": self.kind}
        raw["leads"]["per_run"] = self.COUNT
        raw["speed"] = {"website_workers": workers}
        raw["budgets"] = {"places_monthly": {"atmosphere": 30, "enterprise": 0, "pro": 50},
                          "gemini_daily_calls": 40, "gemini_per_minute": 15 if workers == 1 else 120,
                          "apify_monthly_usd": 3.0, "jev_monthly_usd": self.jev_budget}
        return raw

    def connect(self, plan):
        net = self.net = FakeNet(plan)
        self.reported = Counter()                             # what this home's reports say was asked
        self.patch(urllib.request, "urlopen", net.urlopen)
        self.patch(common, "_open", net.open_page)
        self.patch(website, "name_gone", net.name_gone)
        self.patch(apify, "time", Clock())
        common.save_json(output.sheet_config_path(), {"url": SHEET_URL, "token": "t"})
        return net

    def one_case(self, plan, workers):
        net = self.connect(plan)
        raw = self.raw(workers)
        where = "%s with %d worker(s), %s" % (plan, workers, self.kind)
        try:
            first = run.run(count=self.COUNT, raw_settings=raw)
        except Exception as exc:                              # promise 1
            self.fail("%s: the run crashed: %s: %s" % (where, type(exc).__name__, exc))
        self.check(first, net, raw, where)
        if plan and plan[2] == 0 and plan[3]:                 # promise 7: down from the first call on
            limit = {"places": sweep.MAX_FAILURES_IN_A_ROW * 3,                      # squares x http_json's tries
                     "apify": 1 + 3 * len(SETTINGS["signals"]["review_complaints"]["keywords"]) * 3,
                     "gemini": len(screener.MODELS) * len(screener.RETRY_WAITS) * workers,
                     # Two tries for an unreadable answer; the last ones may have started before the stop was seen.
                     "jev": max(len(jev.RETRY_WAITS) * jev.WORKERS,
                                2 * (screener.MAX_BAD_BATCHES_IN_A_ROW + 2 * jev.WORKERS)),
                     "sheet": 3, "pc": 0, "site": len(net.pages) * 4}[plan[0]]        # https, then http; twice
            self.assertLessEqual(net.calls.get(plan[0], 0), limit, "%s: a dead service was called %d times"
                                 % (where, net.calls.get(plan[0], 0)))
        if plan and plan[0] == "pc" and plan[3] is not True:
            self.assertFalse(first.get("stopped"), "%s: a short drop must be waited out: %s" % (where, first["report"]))
        net.plan = None                                       # the service is back
        again = run.run(count=self.COUNT, resume=bool(first.get("stopped")), raw_settings=raw)
        self.check(again, net, raw, where + ", then the clean retry")
        ids = [r["Place ID"] for r in self.rows()]
        self.assertEqual(len(ids), len(set(ids)), "%s: a business was written twice" % where)       # promise 3
        if first.get("stopped"):
            self.assertLessEqual(len(ids), self.COUNT, "%s: the retry wrote more than the day asked for" % where)
        return first, again

    def check(self, rec, net, raw, where):
        self.assertIn("report", rec, where)
        # Promise 2: the record holds every billed answer, and the caps hold.
        used = costs.places_used("atmosphere") + costs.places_used("enterprise") + costs.places_used("pro")
        self.assertGreaterEqual(used, net.billed["places"], "%s: a billed Google answer is not counted" % where)
        self.assertGreaterEqual(costs.gemini_calls_today(), net.billed["gemini"],
                                "%s: a billed AI answer is not counted" % where)
        self.assertGreaterEqual(costs.jev_spent() + 1e-9, net.billed["jev"] * JEV_COST,
                                "%s: a billed Jev answer is not counted" % where)
        self.assertLessEqual(costs.jev_spent(), raw["budgets"]["jev_monthly_usd"], where)
        self.assertGreaterEqual(costs.apify_spent() + 1e-9, net.billed["apify_usd"],
                                "%s: a paid Apify run is not counted" % where)
        self.assertLessEqual(costs.apify_spent(), raw["budgets"]["apify_monthly_usd"] + 1e-9, where)
        self.assertLessEqual(costs.places_used("atmosphere"), raw["budgets"]["places_monthly"]["atmosphere"], where)
        self.assertLessEqual(costs.gemini_calls_today(), raw["budgets"]["gemini_daily_calls"], where)
        # Promise 4: "0" only when the AI really answered every matching review (Leadvark rightly reuses an answer
        # for a review worded exactly like one already screened, so this goes by the review's text).
        rows = self.rows()
        sent = self.keyword_reviews()
        for row in rows:
            if str(row.get("Review Signal")) == "0":
                missing = [t for t in sent.get(row["Place ID"], []) if t not in net.answered]
                self.assertFalse(missing, "%s: %s shows 0 though the AI never answered %s"
                                 % (where, row["Business Name"], missing))
        # Promise 5: finished means the day has what was asked, or every square searched with no Google failure.
        if not rec.get("stopped") and max(rec.get("built", 0), len(rows)) < rec["asked"]:
            disc = rec.get("discovery") or {}
            self.assertFalse(disc.get("error"), "%s: finished short although Google failed: %s"
                             % (where, rec["report"]))
            if "budget" not in disc["stop_reason"] and not any("your checks left out" in w for w in rec["warnings"]):
                self.assertEqual(disc["squares_open_left"], 0, "%s: finished with squares left: %s"
                                 % (where, rec["report"]))
        for sid, info in db.connect().execute("SELECT sq_id, info FROM squares").fetchall():
            info = json.loads(info)                           # the fake Google has places in every square
            self.assertTrue(info["state"] != "done" or info["places"], "%s: square %s was closed without an answer"
                            % (where, sid))
        # Promise 6: the reports' counts match the file and the spending record.
        self.assertLessEqual(rec["written"], len(rows), where)
        self.reported["google"] += sum(((rec.get("discovery") or {}).get("requests_this_run") or {}).values())
        self.reported["ai"] += (rec.get("ai_calls") or 0) + (rec.get("ai_checks") or {"requests": 0})["requests"]
        self.assertEqual((self.reported["google"], self.reported["ai"]),
                         (used, costs.gemini_calls_today() + costs.jev_calls()),
                         "%s: the reports count other searches or AI calls than the record" % where)
        # Promise 8. Every fake site shows an email, so a row with a website and no email missed something.
        for row in rows:
            if net.service != "site":
                self.assertNotIn("does not exist", row["Flags"], where)
                self.assertTrue(row["Email"] or not row["Website"], "%s: %s lost its email (%s)"
                                % (where, row["Business Name"], row["Flags"]))

    def rows(self):
        if self.kind == "sheet":
            return self.net.sheet_rows
        path = output.CsvOutput().path if self.kind == "csv" else output.ExcelOutput().path
        if not os.path.exists(path):
            return []
        if self.kind == "csv":
            with open(path, encoding="utf-8-sig", newline="") as fh:
                return list(csv.DictReader(fh))
        wb = openpyxl.load_workbook(path, read_only=True)
        try:
            got = list(wb["Leads"].iter_rows(values_only=True))
        finally:
            wb.close()
        return [{c: "" if v is None else str(v) for c, v in zip(got[0], r)} for r in got[1:] if any(r)]

    def keyword_reviews(self):
        """{place id: [review as sentences]} for the reviews holding one of the user's keywords: the ones that go
        to the AI."""
        words = SETTINGS["signals"]["review_complaints"]["keywords"]
        out = {}
        for page in db.iter_place_pages():
            for pid, rec in page:
                for rv in rec.get("google_reviews") or []:
                    if re.search(r"\b(%s)\b" % "|".join(words), (rv.get("text") or "").lower()):
                        out.setdefault(pid, []).append(tuple(screener.sentences(rv["text"])))
        return out

    def run_cases(self, service, faults, positions):
        for mode in faults:
            for first, every in positions:
                for workers in (1, 4):
                    with self.subTest(service=service, mode=mode, first=first, every=every, workers=workers):
                        self.reset_home()
                        self.write_key("places")
                        self.write_key("gemini")
                        self.write_key("openrouter")
                        self.write_key("apify")
                        self.one_case((service, mode, first, every), workers)

    def test_google_failing_every_way(self):
        self.run_cases("places", SERVICE_FAULTS, [(0, False), (2, False), (0, True), (2, True)])

    def test_the_ai_failing_every_way(self):
        self.run_cases("gemini", SERVICE_FAULTS, [(0, False), (1, False), (0, True), (1, True)])

    def test_the_second_screener_failing_every_way(self):
        self.screener = "jev"
        self.run_cases("jev", SERVICE_FAULTS, [(0, False), (1, False), (0, True), (1, True)])

    def test_the_second_screener_with_a_budget_for_a_few_reviews(self):
        self.screener, self.jev_budget = "jev", 0.0001
        first, again = self.one_case(None, 1)
        self.assertGreater(self.net.billed["jev"], 0)
        self.assertIn("Jev budget", first["report"] + again["report"])

    def test_the_ai_checks_failing_every_way(self):
        self.ai_checks = {"business": True, "category": True, "website": True, "email": True, "own": [
            {"name": "Open late", "on": True, "looks_at": "website", "words": ["open"], "question": "Is it open late?",
             "answers": {"no": "It closes early. Not when it is open at night.", "yes": "It is open at night. Not when it closes early."},
             "do": {"yes": "leave_out"}}]}
        self.run_cases("jev", SERVICE_FAULTS, [(1, False), (3, True)])
        self.run_cases("jev", SERVICE_FAULTS[:1], [(0, True)])
        self.run_cases("places", SERVICE_FAULTS[:1], [(0, False), (2, True)])

    def test_websites_failing_every_way(self):
        self.run_cases("site", SITE_FAULTS, [(0, False), (1, True)])

    def test_apify_failing_every_way(self):
        self.apify_reviews = True
        self.run_cases("apify", SERVICE_FAULTS, [(0, False), (1, False), (3, False), (0, True), (2, True)])

    # --- the other scenes ---

    def test_a_named_area_with_google_failing(self):
        self.named_area = True
        self.run_cases("places", SERVICE_FAULTS, [(0, False), (0, True), (1, True)])

    def test_an_odd_field_in_the_setup_commands_answers(self):
        area = {"places": [{"formattedAddress": "Leeds, UK", "displayName": {"text": "Leeds"}, "types": ["locality"],
                            "viewport": {"low": {"latitude": 53.7, "longitude": -1.7},
                                         "high": {"latitude": 53.9, "longitude": -1.4}}}]}
        shop = {"places": [{"displayName": {"text": "Bar"}, "primaryType": "bar", "businessStatus": "OPERATIONAL"}],
                "nextPageToken": "t"}
        common.save_json(os.path.join(self.home, "settings.json"), self.raw(1))
        self.write_key("places")
        net, tokens = self.connect(None), []
        no_address = {"places": [{k: v for k, v in area["places"][0].items() if k != "formattedAddress"}]}
        for answers, use in ((area, lambda: onboard.try_area("Leeds")),
                             (no_address, lambda: onboard.try_area("Leeds")),
                             (shop, lambda: onboard.try_category("Leeds", "bar", "bar")),
                             (shop, lambda: places.search_box("k", {"lat": 1, "lng": 1, "step": 0.1},
                                                              {"query": "bar"}, self.raw(1)))):
            for odd in odd_variants(answers):
                if not isinstance(odd, dict):
                    continue                                  # http_json's own test: not the kind asked for
                costs.save({"month": costs.month(), "places": {}, "apify": {}, "gemini": {}})

                def answer(body, answers=answers, odd=odd):
                    tokens.append(body.get("pageToken", ""))
                    return area if answers is shop and body.get("pageSize") == 3 else odd
                net.places_answer = answer
                with contextlib.redirect_stdout(io.StringIO()):
                    try:
                        use()
                    except places.PlacesError as exc:
                        self.assertFalse(exc.fatal, odd)
        # Google refuses the whole search over a page token it did not issue.
        self.assertTrue(all(isinstance(t, str) for t in tokens))

    def test_the_sheet_failing_every_way(self):
        self.kind = "sheet"
        self.run_cases("sheet", SERVICE_FAULTS, [(0, False), (1, False), (2, False), (3, False), (0, True),
                                                 (2, True), (3, True)])

    def test_ads_and_hiring_with_apify_failing(self):
        self.paid_checks = True
        self.run_cases("apify", SERVICE_FAULTS + ("running_gone",), [(1, False), (1, True), (4, True)])

    def test_apify_gone_while_a_run_is_still_charging(self):
        self.apify_reviews = True
        self.run_cases("apify", ("running_gone",), [(1, True)])
        self.assertGreaterEqual(self.net.billed["apify_usd"], 0.01)            # the case really happened

    def test_this_pc_losing_its_connection_while_websites_are_read(self):
        self.run_cases("pc", ("dns", "timeout", "reset"), [(0, True), (1, 4), (1, True), (2, 15)])

    def test_the_same_with_an_excel_file(self):
        self.kind = "excel"
        self.run_cases("pc", ("dns",), [(0, True), (1, 4), (1, True), (2, 15)])

    def test_this_pc_offline_while_something_nearby_answers_for_the_websites(self):
        self.run_cases("pc", ("router", "notice", "proxy"), [(0, True), (1, 4), (1, True), (2, 15)])

    def test_two_cut_short_attempts_then_a_good_one_end_with_the_number_asked_for(self):
        self.COUNT = 12
        for mode in ("timeout", "busy", "cut", "inner"):
            with self.subTest(mode=mode):
                self.reset_home()
                self.write_key("places")
                self.write_key("gemini")
                net, raw = self.connect(("places", mode, 1, True)), self.raw(1)
                raw["budgets"]["places_monthly"]["atmosphere"] = 100     # cut-off answers are billed, and retried
                done = [run.run(count=12, raw_settings=raw)]
                net.plan, net.calls["places"] = ("places", mode, 1, True), 0
                done.append(run.run(count=12, resume=True, raw_settings=raw))
                net.plan = None
                done.append(run.run(count=12, resume=True, raw_settings=raw))
                self.assertEqual([bool(r.get("stopped")) for r in done], [True, True, False])
                self.assertEqual(sum(r["written"] for r in done), 12, [r["written"] for r in done])
                self.assertEqual(len(self.rows()), 12)
                self.assertIn("12 today in all", done[-1]["report"])

    def test_an_odd_field_in_an_ads_or_hiring_result_costs_that_field(self):
        self.paid_checks = self.apify_reviews = True
        self.write_key("apify")
        net, raw = self.connect(None), self.raw(1)
        net.odd_items = True
        rec = run.run(count=self.COUNT, raw_settings=raw)
        self.assertFalse(rec.get("stopped"), rec["report"])
        self.check(rec, net, raw, "odd Apify fields")
        rows = self.rows()
        with_site = [r for r in rows if r["Website"]]
        self.assertTrue(with_site)
        self.assertTrue(all(r["Google Ads"].startswith("Yes") for r in with_site), [r["Google Ads"] for r in rows])
        self.assertTrue(all(r["Facebook Ads"].startswith("Yes") for r in with_site))
        self.assertTrue(all(r["Hiring"].startswith("Cook") for r in rows), [r["Hiring"] for r in rows])
        # And each odd record on its own, so no good one before it hides the field that breaks.
        for actor, parse in ((apify.GOOGLE_ADS_ACTOR, lambda items: signals.google_ad_cells(items, ["a.example"], TODAY)),
                             (apify.FACEBOOK_ADS_ACTOR, lambda items: signals.facebook_ad_cells(items, ["https://f"])),
                             (apify.INDEED_ACTOR, lambda items: signals.recent_jobs(items, TODAY))):
            good = net.apify_results({"actor": actor, "domains": ["a.example"], "urls": [{"url": "https://f"}]})[0]
            for item in odd_variants(good):
                if isinstance(item, dict):                    # Apify.items keeps only records
                    parse([item])

    def test_an_odd_field_in_the_sheets_answers_is_one_plain_error(self):
        self.kind = "sheet"
        net = self.connect(None)
        out, real = output.SheetOutput(SHEET_URL, "t"), net.sheet
        row = dict(leadnorm.empty_row(), **{"Business Name": "A", "Place ID": "x"})
        steps = {"ping": out.rows_left, "keys": out.read_keys, "append": lambda: out.append([row]),
                 "readback": lambda: out.append([row])}
        out.append([row])
        good = {"ping": real({"action": "ping"}), "keys": real({"action": "keys", "offset": 0}),
                "append": {"ok": True, "appended": 1, "first_row": 2, "last_row": 2},
                "readback": real({"action": "readback", "first_row": 2, "last_row": 2})}
        for action, use in steps.items():
            for odd in odd_variants(good[action]):
                net.sheet = lambda body, a=action, o=odd: o if body["action"] == a else real(body)
                try:
                    use()
                except output.OutputError:
                    pass

    def test_an_odd_field_anywhere_in_googles_answer_never_stops_the_run(self):
        net, raw = self.connect(None), self.raw(4)
        answer = net.places_answer

        def odd_answer(body):
            good = answer(body)
            if net.calls["places"] > 1:
                return good
            odd = []
            for i, p in enumerate(map(copy.deepcopy, odd_variants(good["places"][0]))):
                if isinstance(p, dict) and isinstance(p.get("id"), str) and len(p["id"]) > 5:
                    p["id"] += "odd%d" % i                    # businesses of their own, so each goes all the way
                    if isinstance(p.get("internationalPhoneNumber"), str):
                        p["internationalPhoneNumber"] = "+44 161 %07d" % (2000000 + i)
                    if isinstance(p.get("displayName"), dict) and isinstance(p["displayName"].get("text"), str):
                        p["displayName"]["text"] = "Place%s Kitchen" % "".join(chr(97 + int(d)) for d in str(i))
                    if isinstance(p.get("websiteUri"), str) and p["websiteUri"].startswith("https"):
                        p["websiteUri"] = "https://place%d.example/" % i
                        net.pages["place%d.example" % i] = b"<html><body>Manchester kitchen</body></html>"
                odd.append(p)
            self.odd_count = len(odd)
            return {"places": odd + good["places"]}
        net.places_answer = odd_answer
        raw["budgets"]["gemini_daily_calls"] = 200
        raw["leads"]["chain_min_places"] = 10 ** 6                # the look-alikes are not a chain here
        rec = run.run(count=2000, raw_settings=raw)
        self.assertGreater(self.odd_count, 400)
        self.assertGreater(rec["written"], 300, rec["report"])

    def test_the_spending_record_held_by_another_program(self):
        """A paid answer counts even when costs.json cannot be written at that moment, and nothing is sent twice."""
        real = common.save_json
        for refusals in (3, 10 ** 6):
            with self.subTest(refusals=refusals):
                self.reset_home()
                self.write_key("places")
                self.write_key("gemini")
                net, raw, left = self.connect(None), self.raw(1), [refusals]

                def save(path, data, held=left):
                    if "costs.json" in path and held[0] > 0:
                        held[0] -= 1
                        raise PermissionError(13, "in use")
                    return real(path, data)
                self.patch(common, "save_json", save)
                rec = run.run(count=self.COUNT, raw_settings=raw)
                self.assertFalse(rec.get("stopped"), rec["report"])
                self.assertEqual(costs.places_used("atmosphere"), net.billed["places"])
                self.assertEqual(net.calls["places"], net.billed["places"])
                self.assertEqual("could not be saved" in rec["report"], refusals > 3, rec["report"])

    def test_nothing_failing_is_the_baseline(self):
        first, _ = self.one_case(None, 1)
        self.assertEqual((first["written"], first.get("stopped")), (self.COUNT, None), first["report"])
        signals = {str(r["Review Signal"]) for r in self.rows()}
        self.assertTrue({"0", "1"} <= signals, signals)        # both kinds of row, so promise 4 is really checked
        self.assertTrue(any(r["Website"] for r in self.rows()))                       # the fake sites were read


if __name__ == "__main__":
    unittest.main()
