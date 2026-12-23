"""Run all of Leadvark offline at a large volume and time every step: `python tools/load_test.py --leads 10000`.

WHAT IT CHECKS
--------------
That Leadvark's own code keeps up with a big daily run: the map sweep, the free rules, the gate against businesses
already known, the website step, the review step, the checks before writing and the write itself. Google, the
websites and the AI are replaced by stand-ins that answer at once (or after `--latency` seconds per web page, to see
how the website readers share the waiting), so it costs nothing and needs no keys and no internet.

What it cannot check: how fast the real services answer, and their limits. The cost calculator
(`python -m leadvark estimate --leads-per-day N`) covers those.

It runs in a temporary folder and deletes it afterwards; nothing in this folder's data/ is touched.

Options: --leads N (the run's size), --stored N (places already in the database from earlier runs), --rows N (rows
already in the output), --output csv|excel|sheet, --latency SECONDS, --workers N (website readers), --checks (every AI
check on, one business in four does not fit; the spending record is really written for each answer). Run heavy
sizes one at a time: a 10,000-lead run with a big store takes a few minutes and a few hundred MB of memory.
"""
import argparse
import ctypes
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def peak_memory_mb():
    """The most memory this process has used so far (Windows), or None elsewhere."""
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    c = Counters()
    c.cb = ctypes.sizeof(c)
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return round(c.PeakWorkingSetSize / 1e6)


def fake_place(n, lat, lng):
    """A place that passes every free rule, with one review in two mentioning the problem."""
    pid = "LOADTEST%08d" % n
    words = ("The food was good and the staff were friendly.",
             "The kitchen looked filthy and the floor was sticky with grease.")
    return {
        "id": pid, "displayName": {"text": "Test Bistro %d" % n}, "businessStatus": "OPERATIONAL",
        "formattedAddress": "%d Test Street, Testtown, UK" % n,
        "addressComponents": [{"longText": str(n), "types": ["street_number"]},
                              {"longText": "Test Street", "types": ["route"]},
                              {"longText": "Testtown", "types": ["postal_town"]},
                              {"longText": "United Kingdom", "shortText": "GB", "types": ["country"]}],
        "location": {"latitude": lat, "longitude": lng}, "types": ["restaurant"], "primaryType": "restaurant",
        "nationalPhoneNumber": "0161 %07d" % n, "internationalPhoneNumber": "+44 161 %07d" % n,
        "websiteUri": "https://test-bistro-%d.example/" % n, "rating": 4.2, "userRatingCount": 40 + n % 300,
        "googleMapsUri": "https://maps.example/?cid=%d" % n,
        "reviews": [{"rating": 2, "text": {"text": words[n % 2]}, "publishTime": "2026-11-20T10:00:00Z",
                     "relativePublishTimeDescription": "a month ago"}],
    }


OWN_CHECK = {"name": "Takes groups", "on": True, "looks_at": "website", "words": ["book"], "question": "Does it take groups?",
             "answers": {"no": "Nothing says so. Not when groups are named.", "yes": "It takes groups. Not when only tables are named."},
             "do": {"yes": "leave_out"}}


def fake_jev(url, body=None, on_answer=None, **kw):
    """Every fourth business is a chain; every eighth of the others is left out by the check that reads its website."""
    n = int(body["state"].split("Test Bistro ")[1].split("\n")[0])
    answers = {}
    for i, q in body["questions"].items():
        hit = ("looking for businesses" in q["instructions"] and n % 4 == 0) or (q["instructions"] == OWN_CHECK["question"].rstrip(
            ". ") + "." and n % 8 == 1)
        answers[i] = {"choice": "2" if hit else "1", "confidence": 0.95}
    on_answer()
    return {"answers": answers, "usage": {"cost": 0.00002}}


def settings_for(leads, output_kind, workers, checks_on=False):
    return {
        "onboarding_complete": True,
        "offer": {"what": "kitchen deep cleaning", "buyers": "restaurants", "problem": "a dirty kitchen"},
        "area": {"country_codes": ["GB"], "language": "en",
                 "areas": [{"name": "Test area", "center": [53.5, -2.2], "radius_km": 250}]},
        "categories": [{"label": "Restaurant", "included_type": "restaurant"}],
        "leads": {"per_run": leads, "chain_min_places": 3},
        "signals": {"review_complaints": {"on": True, "source": "google", "problem": "a dirty kitchen",
                                          "keywords": ["filthy", "sticky", "grease"]},
                    "website": {"on": True, "checks": []}},
        "budgets": {"places_monthly": {"atmosphere": 10 ** 7, "enterprise": 0, "pro": 10 ** 7},
                    "places_per_run": 10 ** 6, "gemini_daily_calls": 0, "gemini_per_minute": 6000, "jev_monthly_usd": 100},
        "checks": {**{n: checks_on for n in ("business", "category", "website", "email")}, "own": [OWN_CHECK] if checks_on else []},
        "speed": {"website_workers": workers},
        "output": {"kind": output_kind},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--leads", type=int, default=1000)
    ap.add_argument("--stored", type=int, default=0)
    ap.add_argument("--rows", type=int, default=0)
    ap.add_argument("--output", choices=("csv", "excel", "sheet"), default="csv")
    ap.add_argument("--latency", type=float, default=0.0)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--checks", action="store_true")
    args = ap.parse_args(argv)

    home = tempfile.mkdtemp(prefix="leadvark-load-")
    os.environ["LEADVARK_HOME"] = home
    from leadvark import common, db, filters, leadnorm, output, places, run, screener, sweep, website
    try:
        for name in ("places", "gemini", "openrouter"):
            with open(os.path.join(home, common.KEY_FILES[name]), "w", encoding="utf-8") as fh:
                fh.write("load-test-not-a-key")
        with open(os.path.join(home, "settings.json"), "w", encoding="utf-8") as fh:
            json.dump(settings_for(args.leads, args.output, args.workers, args.checks), fh)
        t0 = time.time()
        counter = {"n": 0}

        def search_box(key, box, cat, s, mask_name=None, max_pages=3):
            out = []
            for i in range(20):
                counter["n"] += 1
                out.append(fake_place(counter["n"], box["lat"] + box["step"] * (i + 0.5) / 21,
                                      box["lng"] + box["step"] * (i + 0.5) / 21))
            return out, 1

        def fetch(url):
            if args.latency:
                time.sleep(args.latency)
            name = url.split("//")[-1].split(".")[0].replace("-", " ").title()
            return url, ("<html><head><title>%s</title><meta name='viewport' content='width=device-width'></head>"
                         "<body><h1>%s</h1><p>Call us to book a table. hello@%s</p></body></html>"
                         % (name, name, url.split("//")[-1].strip("/")))

        class FastScreener(screener.Screener):
            def _call(self, model, prompt, level_names):
                with self._lock:
                    self.calls += 1
                ids = [line.split()[2].rstrip(":") for line in prompt.splitlines() if line.startswith("Review id ")]
                return [{"id": i, "answer": level_names[0], "sentence": 1} for i in ids]

        places.search_box = search_box
        website._fetch = fetch
        website.mx_status = lambda domain, cache=None: "ok"
        website.allowed_by_robots = lambda url, cache=None: True
        screener.Screener = FastScreener
        common.http_json = fake_jev                # nothing else in this run asks through it

        out = None
        if args.output == "sheet":
            store = []

            class FakeSheet(output.SheetOutput):
                def call(self, action, **kw):
                    if action == "keys":
                        part = store[kw["offset"]:kw["offset"] + kw["limit"]]
                        return {"ok": True, "total": len(store), "keys": [[r[-1], r[3], r[0], r[6]] for r in part]}
                    if action == "append":
                        first = len(store) + 2
                        store.extend([str(v) for v in r] for r in kw["rows"])
                        return {"ok": True, "appended": len(kw["rows"]), "first_row": first,
                                "last_row": len(store) + 1}
                    if action == "readback":
                        return {"ok": True, "rows": store[kw["first_row"] - 2:kw["last_row"] - 1]}
                    return {"ok": True, "header_ok": True, "rows": len(store), "rows_left": 370000 - len(store)}
            out = FakeSheet("https://script.example/exec", "load-test")

        # History: places stored by earlier runs (all already handled), and rows already in the output.
        if args.stored:
            cat = {"label": "Restaurant", "included_type": "restaurant"}
            for start in range(0, args.stored, 5000):
                recs = []
                for n in range(start, min(args.stored, start + 5000)):
                    p = fake_place(10 ** 7 + n, 53.5, -2.2)
                    recs.append(sweep.to_record(p, sweep.make_sq(53.5, -2.2, 0.1), cat, common.today()))
                db.put_places([(r, filters.store_keys(r)) for r in recs])
                from leadvark import known
                known.mark(recs, "routed")
        if args.rows:
            # Written in parts, so the setup itself never holds every row: the peak memory measured afterwards is
            # the run's, not the setup's.
            target = out or (output.CsvOutput() if args.output == "csv" else output.ExcelOutput())
            for start in range(0, args.rows, 50000):
                rows = []
                for n in range(start, min(args.rows, start + 50000)):
                    r = leadnorm.empty_row()
                    r.update({"Business Name": "Old Lead %d" % n, "Place ID": "OLD%08d" % n,
                              "Phone (international)": "+44 20 %08d" % n, "Street": "%d Old Road" % n})
                    rows.append(r)
                target.append(rows)
        setup_s = time.time() - t0
        setup_peak = peak_memory_mb()

        t0 = time.time()
        rec = run.run(out=out)
        total = time.time() - t0
        result = {
            "leads_asked": args.leads, "leads_written": rec.get("written"), "built": rec.get("built"),
            "held_back": rec.get("held_back"), "stopped": rec.get("stopped") or "",
            "stored_before": args.stored, "rows_before": args.rows, "output": args.output,
            "web_latency_s": args.latency, "website_workers": args.workers,
            "setup_seconds": round(setup_s, 1), "run_seconds": round(total, 1), "steps_seconds": rec.get("steps"),
            "ai_calls": rec.get("ai_calls"), "left_out_by_ai": len(rec.get("left_out_by_ai") or []),
            "ai_check_questions": (rec.get("ai_checks") or {}).get("requests", 0), "places_in_database": db.count_places(),
            "peak_memory_mb": peak_memory_mb(), "peak_memory_mb_during_setup": setup_peak,
        }
        print(json.dumps(result, indent=1))
        ok = not result["stopped"] and result["leads_written"] == args.leads
        print("OK: the run wrote every lead it was asked for." if ok else "NOT OK: see 'stopped' and the numbers.")
        return 0 if ok else 1
    finally:
        db.close_all()
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
