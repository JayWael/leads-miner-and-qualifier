"""`python -m leadvark ui`: Leadvark's own page in the browser. "Open Leadvark.cmd" starts it with a double-click.

WHAT IT IS
----------
One page on this PC: today's result, the newest leads with the reasons to call, how much of the area is searched, a
button for a run now, the switch for the daily run, and the volume calculator. Setup and changes to the answers stay a
conversation with Claude Code: this page shows where a new user stands and what to say.

WHY IT IS BUILT THIS WAY
------------------------
* **It adds no second way to do anything.** A run started here is the same `leadvark run` a person types, in a process of
  its own, so its checks, limits and caps are the same, and it goes on when the page is closed.
* **Only this PC can reach it.** It listens on 127.0.0.1. Any website open in the same browser can still send requests
  there, so every request must name this address (a hostile name pointed at 127.0.0.1 does not) and carry the word
  only this page was given.
* **It never shows a key**, only whether one is there.
* **It must fit 10 leads a day and 10,000.** Every limit it shows comes from the user's settings, a big area is drawn in
  bigger blocks, and plans() says which limits are too small for the daily number. It never raises one itself: that can
  cost money, so it is Claude Code's to ask about.
* **Python's own web server, no package.** One person uses it; a web framework would be one more thing to update.
* **It ends by itself** half an hour after the page was last open, so nothing stays behind.
"""
import glob
import hashlib
import hmac
import http.server
import json
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

from . import (__version__, calculator, checks, common, costs, daily, db, estimate, geo, output as output_mod, preflight,
               run as run_mod, schedule, screener, settings as settings_mod, sweep)

FIRST_PORT, PORTS = 8765, 20
IDLE_SECONDS = 30 * 60
LEADS_SHOWN = run_mod.LEADS_IN_RECORD
RECORDS_READ = 40                # run records looked at for the newest leads and the last days
TRIAL_LEADS = 10
SQUARES_DRAWN = 900              # more than this on one map are too small to see: _area draws them in blocks
VOLUMES = (5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 400, 500, 750, 1000, 1500, 2000, 3000, 4000, 5000, 7500, 10000)
PAID_SEARCHES = ("atmosphere", "enterprise")     # Google's price types for the searches that find leads
SHEETS_HOME = "https://docs.google.com/spreadsheets/"

_GROUND = threading.Lock()       # one reading of the database at a time: every request has a thread of its own
_RECORDS = {}                    # path -> (its time stamp, the record): the page asks every few seconds


# --- what the page shows --------------------------------------------------------------------------------------

def _records():
    """The newest run records, newest first. A damaged one is left out: this page only shows, it repairs nothing."""
    paths = sorted(glob.glob(os.path.join(common.data_dir("runs"), "*.json")), reverse=True)[:RECORDS_READ]
    out = []
    for path in paths:
        try:
            stamp = os.stat(path).st_mtime_ns
            if _RECORDS.get(path, (0,))[0] != stamp:
                _RECORDS[path] = (stamp, common.load_json(path, None, damaged=None))
        except OSError:
            continue
        if isinstance(_RECORDS[path][1], dict):
            out.append(_RECORDS[path][1])
    for gone in set(_RECORDS) - set(paths):
        _RECORDS.pop(gone, None)
    return out


def reasons(row, signals):
    """Why this lead is worth a call, in a few words each: the same facts run.count_signals counts."""
    out = []
    found = row.get("Review Signal")
    if isinstance(found, int) and found > 0:
        out.append("%s about the problem" % common.count(found, "review"))
    site = str(row.get("Website Signals") or "")
    if site and site != "None found":
        out += [part.strip() for part in site.split(";") if part.strip()]
    for column, words in (("Google Ads", "Runs Google ads"), ("Facebook Ads", "Runs Facebook ads")):
        if str(row.get(column) or "").startswith("Yes"):
            out.append(words)
    hiring = str(row.get("Hiring") or "")
    if hiring and not hiring.startswith("No"):
        out.append("Hiring: %s" % hiring)
    hours, rating = row.get("Hours Closed / Week"), row.get("Rating")
    if signals["hours"]["on"] and isinstance(hours, (int, float)) and hours >= signals["hours"]["min_closed_hours"]:
        out.append("Closed %g hours a week" % hours)
    if signals["rating"]["on"] and isinstance(rating, (int, float)) and (
            signals["rating"]["min"] <= rating <= signals["rating"]["max"]):
        out.append("Rated %g" % rating)
    return [words[0].upper() + words[1:] for words in out]


def _lead(row, signals, found_on):
    def web(url):
        return url if str(url or "").lower().startswith(("http://", "https://")) else ""
    return {"name": row.get("Business Name") or "", "kind": row.get("Category") or "", "town": row.get("City") or "",
            "id": row.get("Place ID") or row.get("Business Name") or "", "email": row.get("Email") or "",
            # Shown the way people in that country write it; copied with the country code, which works from anywhere.
            "phone": row.get("Phone") or row.get("Phone (international)") or "",
            "dial": row.get("Phone (international)") or row.get("Phone") or "",
            "website": web(row.get("Website")), "map": web(row.get("Google Maps Link")),
            # How many reviews are about the problem. None: not checked, which is never "no" (BLANK_MEANS_NOT_CHECKED).
            "matches": row["Review Signal"] if isinstance(row.get("Review Signal"), int) else None,
            "quote": row.get("Review Quote") or "", "note": row.get("Flags") or "", "found_on": found_on,
            "reasons": reasons(row, signals)}


def leads_of(records, signals):
    """(the newest leads, the last trial's leads). A trial is shown only until a real run comes after it."""
    real, trial = [], []
    for i, rec in enumerate(records):
        rows = rec.get("preview" if rec.get("dry_run") else "leads")
        rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        shown = [_lead(r, signals, rec.get("date") or "") for r in rows]
        if rec.get("dry_run"):
            trial = shown if i == 0 else trial
        else:
            real += shown
    return real[:LEADS_SHOWN], trial


def _days(records):
    """[{date, added, stopped}] of the days that had a real run, newest first."""
    days = {}
    for rec in records:
        if not rec.get("dry_run") and rec.get("date"):
            day = days.setdefault(rec["date"], {"date": rec["date"], "added": 0, "stopped": rec.get("stopped") or ""})
            day["added"] += int(rec.get("written") or 0)
    return list(days.values())


def _daily_today():
    rec = common.load_json(daily.record_path(), None, damaged=None)
    if not isinstance(rec, dict):
        return {"status": "", "reason": ""}
    attempts = rec.get("attempts") or [{}]
    return {"status": rec.get("status") or "", "reason": rec.get("reason") or attempts[-1].get("stopped") or ""}


def _search_cap(s):
    return sum(int(s["budgets"]["places_monthly"].get(k) or 0) for k in PAID_SEARCHES)


def _usage(s):
    try:
        led = costs.load()
    except costs.Damaged as exc:
        return {"problem": str(exc)}
    used = {k: costs.places_used(k, led) for k in PAID_SEARCHES}
    return {"searches": sum(used.values()), "searches_cap": _search_cap(s),
            "searches_usd": round(sum(costs.places_cost_beyond_free(k, n) for k, n in used.items()), 2),
            "ai": costs.gemini_calls_today(led), "ai_cap": s["budgets"]["gemini_daily_calls"],
            "screener": s["signals"]["review_complaints"]["screener"], "asks_jev": settings_mod.uses_jev(s),
            "jev": round(costs.jev_spent(led), 4), "jev_cap": float(s["budgets"].get("jev_monthly_usd") or 0),
            "apify": round(costs.apify_spent(led), 2), "apify_cap": float(s["budgets"].get("apify_monthly_usd") or 0)}


def state():
    """Everything the page shows, except the Windows task (slow to ask, so the page asks for it once)."""
    out = {"version": __version__, "folder": common.home(), "job": JOB.state(),
           "keys": {"places": bool(common.read_key("places")),
                    "ai": bool(common.read_key("gemini") or common.read_key("openrouter"))}}
    try:
        s = settings_mod.load()
        problems = settings_mod.problems(s) if settings_mod.exists() else []
    except SystemExit as exc:                        # settings.json has a typing mistake: load says which
        return dict(out, setup="broken", problems=[str(exc)])
    if not settings_mod.exists() or not s["onboarding_complete"]:
        return dict(out, setup="halfway" if settings_mod.exists() else "new",
                    tried=any(r.get("dry_run") for r in _records()))
    if problems:
        return dict(out, setup="broken", problems=problems)
    records = _records()
    leads, trial = leads_of(records, s["signals"])
    kind, scheduled = s["output"]["kind"], _daily_today()
    if not out["job"]["running"] and common.run_going():        # a run this page did not start
        out["job"] = _daily_job() if scheduled["status"] == "running" else {
            "kind": "elsewhere", "running": True, "done": [], "line": "", "seconds": 0, "count": 0, "ok": True}
    out["keys"]["ai"] = bool(screener.make(s).key)          # now the settings say which of the two it must be
    return dict(out, setup="done", looking_for=[c["label"] for c in s["categories"]],
                words=s["signals"]["review_complaints"]["keywords"],
                areas=[a["name"] for a in s["area"]["areas"]], per_run=s["leads"]["per_run"], output=kind,
                today=common.today().isoformat(), daily=scheduled, days=_days(records), leads=leads, trial=trial,
                usage=_usage(s), times={"days": s["schedule"]["days"], "time": s["schedule"]["time"]})


def _squares(roots, by_category, shape, today):
    """The map squares under `roots` that touch the area, as the page draws them: [south, west, height, width, share
    left]. Each kind of business has its own searches, so a square can be searched for one and open for another: the
    share says how much is left. It is cut as small as the most divided of them."""
    out = []

    def walk(sq, decided):
        if not geo.touches(shape, sq):
            return
        now = []                                    # for each kind: open (True), searched (False), cut smaller (None)
        for known, squares in zip(decided, by_category):
            if known is None and not (squares.get(sweep.sq_id(sq)) or {}).get("split"):
                known = bool(sweep.open_squares(sq, squares, today))
            now.append(known)
        if None in now:
            for child in sweep.children(sq):
                walk(child, now)
        else:
            out.append([sq["lat"], sq["lng"], sq["step"], sq["step"], round(sum(now) / len(now), 3)])
    for root in roots:
        walk(root, [None] * len(by_category))
    return out


def _blocks(roots, by_category, shape, today):
    """A big area (a state, a country), drawn in blocks of several squares, each with the share that is left in it."""
    size = max(1, math.ceil(math.sqrt(len(roots) / SQUARES_DRAWN)))
    blocks = {}
    for root in roots:
        sid, share = sweep.sq_id(root), 1.0
        if any(sid in squares for squares in by_category):      # most squares of a country were never searched
            parts = _squares([root], by_category, shape, today)
            whole = sum(p[2] * p[3] for p in parts)
            share = sum(p[2] * p[3] * p[4] for p in parts) / whole if whole else 1.0
        elif not geo.touches(shape, root):
            continue
        row, col = (int(round(root[k] / sweep.ROOT_STEP)) // size for k in ("lat", "lng"))
        b = blocks.setdefault((row, col), [root["lat"], root["lng"], root["lat"], root["lng"], 0.0, 0])
        b[:4] = min(b[0], root["lat"]), min(b[1], root["lng"]), max(b[2], root["lat"]), max(b[3], root["lng"])
        b[4], b[5] = b[4] + share, b[5] + 1
    step = sweep.ROOT_STEP
    # Rounded away from "all" and "none": a block with one searched square is not untouched.
    return [[south, west, round(north - south + step, 6), round(east - west + step, 6),
             total / n if total in (0, n) else min(.999, max(.001, round(total / n, 3)))]
            for south, west, north, east, total, n in blocks.values()]


def ground():
    """The user's areas on Leadvark's own search grid: what is searched and how much is left. A page of its own to
    ask for, because it reads the database: the page asks when it opens, after a run, and while a run searches."""
    s, today = settings_mod.load(), common.today()
    with _GROUND:
        known = sweep.load_sweep(s) if os.path.exists(db.path()) else {"areas": {}, "squares": {}}
    by_category = [known["squares"].get(sweep.category_key(c), {}) for c in s["categories"]]
    areas, left = [], 0
    for area in s["area"]["areas"]:
        box = (known["areas"].get(area["name"]) or {}).get("viewport")
        if area.get("center") and area.get("radius_km"):
            box = sweep.circle_viewport(area["center"], area["radius_km"])
        if not box:                                 # Google has not been asked where it is: the next run does that
            areas.append({"name": area["name"], "squares": []})
            continue
        shape, roots = geo.shape_of(area, box), sweep.roots_for(box)
        # The same count as sweep.squares_open. A square nobody searched counts once for each kind of business.
        left += sum(len(sweep.open_squares(r, c, today, shape)) for r in roots for c in by_category)
        squares = _squares(roots, by_category, shape, today) if len(roots) <= SQUARES_DRAWN else None
        if squares is None or len(squares) > SQUARES_DRAWN:
            squares = _blocks(roots, by_category, shape, today)
        areas.append({"name": area["name"], "squares": squares})
    return {"areas": areas, "left": left}


# --- the calculator -------------------------------------------------------------------------------------------

def plans():
    """The volume calculator (calculator.py) for every step of the page's slider at once, so moving it asks nothing.
    With the user's own settings and measured numbers when there are any, else typical ones, like `leadvark estimate`.
    `short` names the user's own limits that would stop that volume: the page says so, and only Claude Code, after the
    user's yes, raises one."""
    s = settings_mod.load() if settings_mod.exists() else None
    done = bool(s and s["onboarding_complete"])
    measured = next((r for r in _records() if r.get("built") and estimate.searches_in(r)), None)
    ratios = estimate.measured_ratios(measured)
    days = int(round(len(s["schedule"]["days"]) * estimate.WEEKS_PER_MONTH)) if done else 30
    now = int(s["leads"]["per_run"]) if done else 0
    by_jev = done and s["signals"]["review_complaints"]["screener"] == "jev"     # its limit is money, not calls
    limits = {"google": _search_cap(s), "run": int(s["budgets"]["places_per_run"]),
              "ai": float(s["budgets"].get("jev_monthly_usd") or 0) if by_jev else int(s["budgets"]["gemini_daily_calls"]),
              "apify": float(s["budgets"].get("apify_monthly_usd") or 0)} if done else {}
    checks_on = bool(done and checks.switched_on(s))
    if checks_on and not by_jev:                     # else the checks are inside the "ai" row: one Jev budget for both
        limits["checks"] = float(s["budgets"].get("jev_monthly_usd") or 0)
    out = []
    for n in sorted(set(VOLUMES) | ({now} if now else set())):
        p = calculator.plan(n, days, ratios, s if done else None)
        ai_usd = p["ai_usd_per_month"] + (p["checks_usd_per_month"] if by_jev else 0)
        needs = {"google": p["google_searches_per_month"], "run": p["google_searches_per_day"],
                 "ai": ai_usd if by_jev else p["ai_calls_per_day"], "apify": p["apify_total_usd_per_month"],
                 "checks": p["checks_usd_per_month"]}
        out.append({"leads": n, "needs": needs, "short": [k for k in limits if needs[k] > limits[k]],
                    "usd": {"google": p["google_usd_per_month"], "ai": ai_usd, "apify": needs["apify"],
                            "total": p["total_usd_per_month"], "lead": p["usd_per_lead"],
                            "gemini": p["gemini_usd_per_month"], "jev": p["jev_usd_per_month"]},
                    "ai_paid": p["ai_needs_paid_key"], "minutes": sum(p["seconds_by_step"].values()) // 60,
                    "fits_day": p["fits_schedule"]})
    typical = calculator.TYPICAL["searches_per_square"]
    return {"now": now, "days": days, "measured": bool(ratios), "limits": limits, "plans": out,
            "screener": "jev" if by_jev else "gemini", "checks": checks_on and not by_jev,
            "free": {"google": costs.PRICES["places"]["atmosphere"][0], "ai": calculator.GEMINI_FREE_PER_DAY},
            "per_square": ratios.get("searches_per_square") or typical}


# --- what the page can start ------------------------------------------------------------------------------------

def _lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return [line.strip() for line in fh if line.strip()]
    except OSError:
        return []


def _daily_job():
    """The scheduled run while it works, in the same words as Job.state, so the page shows it like a run of its own.
    Windows starts that run, so its log and its record are all this page has."""
    lines = _lines(common.data_dir("daily", "%s.log" % common.today().isoformat()))
    begun = max((i for i, line in enumerate(lines) if line == "Reading the list you already have"), default=None)
    lines = lines[begun:] if begun is not None else ["Starting"]
    try:                                             # daily.py saves its record just before the work starts
        seconds = int(max(0, time.time() - os.path.getmtime(daily.record_path())))
    except OSError:
        seconds = 0
    return {"kind": "daily", "running": True, "done": lines[:-1], "seconds": seconds, "line": lines[-1],
            "count": settings_mod.load()["leads"]["per_run"], "ok": True}


class Job:
    """The run started from this page: a process of its own that writes to a log file. WHY A FILE, NOT A PIPE: the
    process must not depend on this one, or closing the page's server would break the run in the middle."""

    def __init__(self):
        self.guard, self.proc, self.kind, self.count, self.started = threading.Lock(), None, "", 0, 0.0

    @staticmethod
    def log_path():
        return common.data_dir("ui", "last-run.log")

    def running(self):
        return bool(self.proc and self.proc.poll() is None)

    def start(self, kind, count):
        args = ["run", "--count", str(count)] + (["--dry-run"] if kind == "trial" else [])
        with self.guard:
            if self.running():
                return False
            # python.exe, not the pythonw.exe this may run under: pythonw drops everything a program prints.
            exe = re.sub(r"pythonw\.exe$", "python.exe", sys.executable, flags=re.I)
            with open(self.log_path(), "w", encoding="utf-8") as log:
                # pylint: disable-next=consider-using-with
                self.proc = subprocess.Popen([exe, "-u", "-m", "leadvark"] + args, cwd=common.REPO, stdout=log,
                                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                             creationflags=common.NO_WINDOW)
            self.kind, self.count, self.started = kind, count, time.time()
            return True

    def state(self):
        # Yesterday's result is no news today: this window may stay open for days.
        if not self.proc or not self.running() and time.time() - self.started > 12 * 3600:
            return {"kind": "", "running": False, "done": []}
        lines = _lines(self.log_path())
        running = self.running()
        ended = next((x for x in lines if x.startswith("STOPPED: ")),
                     next((x for x in lines if x.startswith("RESULT")), lines[-1] if lines else ""))
        return {"kind": self.kind, "running": running, "count": self.count, "done": lines[:-1] if running else [],
                "seconds": int(time.time() - self.started) if running else 0,
                "line": (lines[-1] if lines else "Starting") if running else re.sub(
                    r"^[A-Z]+( \(dry run\))?: ", "", ended).split("; see ")[0],
                "ok": running or self.proc.returncode == 0}


JOB = Job()


def start_run(body):
    """A run now, or a trial that saves nothing. Returns a problem in plain words, or ""."""
    s = settings_mod.load()
    # The most one click can ask for grows with the daily number the user chose: the limits are set for that number.
    kind, count, most = "trial", TRIAL_LEADS, max(100, s["leads"]["per_run"])
    if not body.get("trial"):
        kind, count = "run", body.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= most:
            return ("Choose a number from 1 to %s. For more, tell Claude Code how many leads a day you want: it sets "
                    "your limits to match." % format(most, ","))
    return "A run is already going." if common.run_going() or not JOB.start(kind, count) else ""


def open_list(_body):
    """Open the user's own list: the Excel or CSV file, or Google Sheets."""
    s = settings_mod.load()
    if s["output"]["kind"] == "sheet":
        webbrowser.open(SHEETS_HOME)
        return ""
    path = output_mod.make(s).path
    # After 25,000 leads the Excel list goes on in leads-2.xlsx: the newest file is the one with the new leads.
    stem, ext = os.path.splitext(path)
    files = [f for f in glob.glob(glob.escape(stem) + "*" + ext) if re.fullmatch(r"(-\d+)?", f[len(stem):-len(ext)])]
    if not files:
        return "There is no list yet: it is made by the first run that finds leads."
    os.startfile(max(files, key=os.path.getmtime))   # pylint: disable=no-member
    return ""


def check_setup():
    try:
        return [{"name": n, "state": st, "note": note} for n, st, note in preflight.checks()]
    except (SystemExit, costs.Damaged) as exc:
        return [{"name": "settings.json", "state": "BROKEN", "note": str(exc)}]


def switch_daily(body):
    worked = (schedule.install if body.get("on") else schedule.remove)() == 0
    return "" if worked else "Windows did not accept the change. Ask Claude Code to look at the daily run."


ACTIONS = {"/api/run": start_run, "/api/open": open_list, "/api/daily": switch_daily}
READS = {"/api/state": state, "/api/ground": ground, "/api/plans": plans, "/api/check": check_setup,
         "/api/schedule": schedule.state}


# --- the server -------------------------------------------------------------------------------------------------

def _this_folder():
    """Tells two copies of Leadvark apart without naming a folder to whoever asks."""
    return hashlib.sha256(os.path.abspath(common.home()).lower().encode("utf-8")).hexdigest()[:16]


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # On Windows "reuse the address" lets a second program listen on the same port and take the page's requests.
    allow_reuse_address = False

    def __init__(self, port):
        self.token, self.last_seen = secrets.token_urlsafe(24), time.monotonic()
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "Leadvark", ""

    def log_message(self, format, *args):            # pylint: disable=redefined-builtin
        """Nothing: under pythonw there is no console, and the default would fail writing to it."""

    def _send(self, code, body, kind="application/json; charset=utf-8", policy="default-src 'none'"):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"),
                            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                            ("Content-Security-Policy", policy + "; frame-ancestors 'none'; base-uri 'none'")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _allowed(self, needs_token=True):
        port = self.server.server_address[1]
        if self.headers.get("Host") not in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            return False
        return not needs_token or hmac.compare_digest((self.headers.get("X-Leadvark") or "").encode("utf-8"),
                                                      self.server.token.encode("utf-8"))

    def _answer(self, work):
        try:
            self._send(200, work())
        except SystemExit as exc:                    # settings.json cannot be read: a plain sentence from settings.py
            self._send(200, {"problem": str(exc)})
        except (output_mod.OutputError, OSError, ValueError) as exc:
            self._send(200, {"problem": common.redact(exc)})

    def do_GET(self):                                # pylint: disable=invalid-name
        path = urllib.parse.urlsplit(self.path).path
        if path == "/ping" and self._allowed(needs_token=False):
            return self._send(200, {"app": "leadvark", "folder": _this_folder()})
        if path == "/" and self._allowed(needs_token=False):
            self.server.last_seen = time.monotonic()
            nonce = secrets.token_urlsafe(16)
            with open(os.path.join(os.path.dirname(__file__), "ui.html"), encoding="utf-8") as fh:
                page = fh.read().replace("__NONCE__", nonce).replace("__TOKEN__", self.server.token)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8",
                              "default-src 'none'; connect-src 'self'; img-src data:; form-action 'none'; "
                              "style-src 'nonce-%s'; script-src 'nonce-%s'" % (nonce, nonce))
        if path in READS and self._allowed():
            self.server.last_seen = time.monotonic()
            return self._answer(READS[path])
        return self._send(404 if self._allowed() else 403, {"problem": "not available"})

    def do_POST(self):                               # pylint: disable=invalid-name
        path = urllib.parse.urlsplit(self.path).path
        if path not in ACTIONS or not self._allowed():
            return self._send(404 if self._allowed() else 403, {"problem": "not available"})
        self.server.last_seen = time.monotonic()
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10_000)) or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self._send(400, {"problem": "not understood"})
        return self._answer(lambda: {"problem": ACTIONS[path](body)})


def _already_open(port):
    """Is this folder's page already being served on this port? (A second double-click must not start a second one.)"""
    try:
        # Always this PC's own address with one of our port numbers, so no other kind of address can get in here.
        with urllib.request.urlopen("http://127.0.0.1:%d/ping" % port, timeout=2) as resp:  # nosec B310
            told = json.loads(resp.read(1000))
        return isinstance(told, dict) and told.get("folder") == _this_folder()
    except (OSError, ValueError):
        return False


def main(open_browser=True):
    server = None
    for port in range(FIRST_PORT, FIRST_PORT + PORTS):
        try:
            server = Server(port)
            break
        except OSError:                              # taken: by this page (open it) or by another program (go on)
            if _already_open(port):
                print("The page is already open at http://127.0.0.1:%d" % port)
                if open_browser:
                    webbrowser.open("http://127.0.0.1:%d/" % port)
                return 0
    if not server:
        print("No free port from %d to %d: close a program that uses one and try again." % (
            FIRST_PORT, FIRST_PORT + PORTS - 1))
        return 1
    address = "http://127.0.0.1:%d/" % server.server_address[1]
    print("Leadvark is open at %s (only on this PC)." % address)
    if open_browser:
        webbrowser.open(address)
    server.timeout = 20
    with server:
        while JOB.running() or time.monotonic() - server.last_seen < IDLE_SECONDS:
            server.handle_request()
    return 0
