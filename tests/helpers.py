"""Shared test helpers: a throw-away home folder, a made-up user's settings, and fakes for every outside service.

Every test runs with LEADVARK_HOME pointing at a new temporary folder, so no test can read a real key or touch a
real user's data, and no test makes a network call: the fakes below stand in for Google, Gemini, Jev, Apify and
the websites. The made-up user is a pest-control company in Manchester looking for restaurants whose reviews mention
pests.
"""
import copy
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

import socket

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
FIXTURES = os.path.join(REPO, "tests", "fixtures")

# WHY A GUARD AND NOT ONLY FAKES: a fake that misses one code path (a robots.txt check, say) would let a test reach
# the internet, unseen. Every name lookup and every connection but the PC's own is refused, so a missed path fails
# like an unknown name or a dead network (which Leadvark already handles) instead of leaving the PC. And because
# such a failure could let a test pass for the wrong reason, each attempt is listed in BLOCKED with where it came
# from, and tests/run_all.py fails the whole run when the list is not empty.
_REAL_GETADDRINFO = socket.getaddrinfo
_REAL_CONNECT, _REAL_CONNECT_EX, _REAL_SENDTO = socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto
_LOOPBACK = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}
BLOCKED = []


def _local(name):
    name = name.decode() if isinstance(name, bytes) else str(name or "")
    return name.lower() in _LOOPBACK or name.startswith("127.")


def _block(what):
    """Note the attempt with the lines of this project that led to it, the nearest first. Python's own lines are left
    out: they are the same for every attempt and say nothing about which test is missing a fake."""
    import traceback
    ours = ["%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in traceback.extract_stack()[:-2]
            if os.path.abspath(f.filename).startswith((os.path.join(REPO, "leadvark"), os.path.join(REPO, "tests")))]
    BLOCKED.append("%s | thread %s | %s" % (what, threading.current_thread().name, " <- ".join(reversed(ours))))


def _offline_getaddrinfo(host, *args, **kwargs):
    if _local(host):
        return _REAL_GETADDRINFO(host, *args, **kwargs)
    _block("lookup of %r" % host)
    raise socket.gaierror(socket.EAI_NONAME, "the tests stay offline (looked up %r)" % host)


def _guarded(real):
    def call(sock, address, *rest):
        target = address if isinstance(address, tuple) else rest[-1] if rest else address
        host = target[0] if isinstance(target, tuple) else target
        if not _local(host):
            _block("connection to %r" % (target,))
            raise OSError(101, "the tests stay offline (connection to %r)" % (target,))
        return real(sock, address, *rest)
    return call


def _guarded_sendto(sock, data, *rest):
    target = rest[-1]
    if not _local(target[0] if isinstance(target, tuple) else target):
        _block("packet to %r" % (target,))
        raise OSError(101, "the tests stay offline (packet to %r)" % (target,))
    return _REAL_SENDTO(sock, data, *rest)


socket.getaddrinfo = _offline_getaddrinfo
socket.socket.connect = _guarded(_REAL_CONNECT)
socket.socket.connect_ex = _guarded(_REAL_CONNECT_EX)
socket.socket.sendto = _guarded_sendto

def _like_http_json(fake):
    """A stand-in for common.http_json that keeps its promise about `on_answer`: the real one calls it for every
    "200 OK" that arrives (the spending record counts there), so each answer a fake returns counts as one."""
    def call(url, body=None, headers=None, **kw):
        on_answer = kw.pop("on_answer", None)
        answer = fake(url, body, headers=headers, **kw)
        if on_answer:
            on_answer()
        return answer
    return call


SETTINGS = {
    "offer": {"what": "pest control", "buyers": "restaurants", "problem": "pests in the dining room or kitchen"},
    "area": {"country_codes": ["GB"], "language": "en",
             "areas": [{"name": "Central Manchester", "center": [53.4808, -2.2426], "radius_km": 2}]},
    "categories": [{"label": "Restaurant", "included_type": "restaurant", "query": "restaurant"}],
    "leads": {"per_run": 5, "min_reviews": 5, "chain_min_places": 3},
    "signals": {"review_complaints": {"on": True, "source": "google",
                                      "problem": "pests (mice, rats, cockroaches, flies) seen at the restaurant",
                                      "keywords": ["mouse", "mice", "rat", "cockroach", "roach", "flies", "bug"]},
                "website": {"on": True, "no_website_is_signal": True,
                            "checks": [{"label": "no online booking", "lacks": ["book online", "booking form"]}]},
                "hours": {"on": True, "min_closed_hours": 100}},
    "output": {"kind": "csv"},
}


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


def places_fixture():
    return json.loads(fixture("places_text_search.json"))["places"]


def _quiet():
    """The run's progress lines would print thousands of times here (tests/test_ui.py tests them)."""
    from leadvark import common
    common.say = lambda msg: None


_quiet()


def _no_waiting_for_the_disk():
    """Leadvark forces every save onto the disk, so that it survives a power cut. No test cuts the power, and with eight
    parts side by side that waiting was a third of the time here and more on GitHub's slow disks, where the tests ran
    past their time limit. `REAL_SAVED` is what Leadvark itself uses (test_db.py checks it)."""
    from leadvark import db
    os.fsync = lambda fd: None
    real, db.SAVED = db.SAVED, "OFF"
    return real


REAL_SAVED = _no_waiting_for_the_disk()


class HomeCase(unittest.TestCase):
    """A test case with its own empty home folder (keys, settings, data)."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="leadvark-test-")
        self._old_home = os.environ.get("LEADVARK_HOME")
        os.environ["LEADVARK_HOME"] = self.home
        self._patches = []
        from leadvark import website
        website.LEARNED_SHARED.clear()          # learned per run from the store; never carried between tests

    def tearDown(self):
        # WHY WAIT FIRST: map_with_deadline leaves a late reader's thread behind on purpose. One that wakes up after the
        # fakes are gone would ask the real internet, now and then, whenever the test itself ended quickly.
        end = time.monotonic() + 5
        for t in threading.enumerate():
            if t.name.endswith("(worker)"):
                t.join(max(0, end - time.monotonic()))
        from leadvark import db
        db.close_all()                          # Windows cannot delete an open database file
        for obj, name, old in reversed(self._patches):
            setattr(obj, name, old)
        if self._old_home is None:
            os.environ.pop("LEADVARK_HOME", None)
        else:
            os.environ["LEADVARK_HOME"] = self._old_home
        shutil.rmtree(self.home, ignore_errors=True)

    def reset_home(self):
        """A new, empty home folder for the next case (keys, data and the spending record start from nothing)."""
        from leadvark import db, website
        db.close_all()
        website.LEARNED_SHARED.clear()
        old = self.home
        self.home = tempfile.mkdtemp(prefix="leadvark-test-")
        os.environ["LEADVARK_HOME"] = self.home
        shutil.rmtree(old, ignore_errors=True)

    def patch(self, obj, name, value):
        if name == "http_json" and getattr(obj, "__name__", "") == "leadvark.common":
            value = _like_http_json(value)
        self._patches.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def settings(self, **changes):
        from leadvark import settings as settings_mod
        raw = copy.deepcopy(SETTINGS)
        for dotted, value in changes.items():
            node = raw
            parts = dotted.split("__")
            for p in parts[:-1]:
                node = node.setdefault(p, {})
            node[parts[-1]] = value
        return settings_mod.load(raw)

    def write_key(self, name, value="test-key-not-real"):
        from leadvark import common
        with open(os.path.join(self.home, common.KEY_FILES[name]), "w") as fh:
            fh.write(value)

    def write_settings(self, raw=None):
        with open(os.path.join(self.home, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump(raw or SETTINGS, fh)


class FakeScreener:
    """Answers by looking for words in the review: 'mouse'/'cockroach' = clear, 'bug' = hint, else no.
    The quote is sentence 2 when there is one, mimicking an AI that points at a sentence number."""

    key, usd = "a-key", 0.0

    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail
        self.seen = []

    def plan(self):
        return "Gemini, free tier"

    def screen(self, reviews, problem, levels, on_batch=None):
        from leadvark import screener
        self.calls += 1
        if self.fail:
            raise screener.ScreenerUnavailable("no Gemini key (gemini-key.txt)")
        out = {}
        for r in reviews:
            self.seen.append(r["text"])
            low = r["text"].lower()
            answer = "clear" if ("mouse" in low or "cockroach" in low) else ("hint" if "bug" in low else "no")
            sents = screener.sentences(r["text"])
            out[r["id"]] = {"answer": answer, "quote": sents[1] if len(sents) > 1 else sents[0]}
        return out


class FakeApify:
    """Stands in for leadvark.apify.Apify. `results` maps actor -> items; `refuse` = actors that raise."""

    def __init__(self, results=None, refuse=()):
        self.results = results or {}
        self.refuse = set(refuse)
        self.runs = []

    def can_spend(self, usd):
        return True, ""

    def run(self, actor, actor_input, max_charge_usd):
        from leadvark import apify
        if actor in self.refuse:
            raise apify.ApifyError("%s ended FAILED" % actor)
        self.runs.append({"actor": actor, "input": actor_input, "usd": 0.01})
        return self.results.get(actor, [])

    def spent_this_run(self):
        return round(sum(r["usd"] for r in self.runs), 4)


def fake_fetch(pages):
    """A website fetcher over a dict {url: (final_url, html)}; unknown URLs do not answer."""
    def fetch(url):
        for key in (url, url.rstrip("/"), url.rstrip("/") + "/"):
            if key in pages:
                return pages[key]
        return None, ""
    return fetch


TODAY = dt.date(2026, 12, 16)
