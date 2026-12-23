"""One lead run, start to finish, as one command: `python -m leadvark run --count 20` (add --dry-run to write nothing).

WHY THE WHOLE RUN IS ONE FIXED PIECE OF CODE
--------------------------------------------
An AI agent that follows a checklist step by step improvises when something looks odd: it writes its own web
request to test a key, misreads the answer, and repeats the same command until a budget is gone. Every decision
taken away from the model and put in code removes that whole class of failure. So the order here is fixed and cannot be skipped or repeated, every number in the report comes from what the
run recorded, and Claude's only job is to run this and pass the report on.

THE ORDER (free before paid, gate before spending)
--------------------------------------------------
1. settings check, the output check, and the known-business gate. If the gate cannot read the output, the run
   stops before spending anything: without it, the run would pay for businesses it already has.
2. the sweep (sweep.py): Google searches, map square by map square; known and unfit places dropped for free. When the
   user switched on an AI check that can leave a business out (checks.py), it is asked here, before anything else is
   read or paid for, and the next place takes the empty seat.
3. each candidate's website (website.py), its reviews (reviews.py: free filter, then the AI screener), hours,
   rating and website checks (signals.py).
4. optional paid checks (Apify): ads and hiring, each under the monthly cap.
5. the validator holds back faulty rows; the rest are written (unless --dry-run) and read back.
6. the ledger records every business written, and the run record (data/runs/) keeps every number.

RESUME
------
`--resume` continues today's stopped run without searching again: it reuses that run's saved places and number, and
Apify review results bought in the last 3 days are read back from the cache. A business already written is
skipped by the gate. Without it, a power cut or a restart would throw away the paid steps already done.
"""
import datetime as dt
import json
import os
import threading
import time
from collections import Counter

from . import __version__
from . import (apify, checks, common, costs, db, filters, geo, known as known_mod, leadnorm, output as output_mod, reviews,
               screener, settings as settings_mod, signals, sweep, validate, website)


# The most one website may take in all (robots.txt, home page, contact pages, mail-server lookups). Each page has
# its own limit (common.PAGE_SECONDS) and contact pages stop at website.SITE_SECONDS, so only a server that defeats
# both (by dripping its headers) reaches this, and the run moves on without it.
SITE_HARD_SECONDS = 150


def read_and_check_site(cand, towns, s, fetch=None, ask=None):
    """Read one business's website and work out its website signals, then drop the pages' text.

    WHY HERE: the pages' HTML and text are only needed for the website checks. Kept until every site is read, they
    would fill the memory on a big run (a few hundred KB a site, thousands of sites); this runs in the reader
    thread, so each site's pages are let go as soon as it is checked."""
    # One odd website must never stop a run that has already paid for its searches: whatever goes wrong, that
    # site is "not read" and the rest go on.
    try:
        site = website.read_site(cand, fetch=fetch, area_towns=towns, ask=ask, want_links=bool(ask and ask.wants_links))
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        site = website.unread_site(cand, "the website could not be read (%s)" % type(exc).__name__)
    try:
        site["website_cell"] = signals.website_cell(site, s["signals"]["website"])
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        site["website_cell"] = ("", False)              # blank = not checked; the email found stays
    if ask:
        site["category"] = ask.category(cand, site["heading"])
        site["ai"] = [ask.by_listing(cand)] + ([ask.by_website(cand, site["heading"], site["text"], site.get("links") or ())]
                                               if site["pages"] else [])
    site["html"] = site["text"] = ""
    site.pop("links", None)
    return site


# How long a run waits for this PC's internet to come back, and after how many passes in a row in which nothing read
# counted (every reading failed with this PC offline) it stops trying.
OFFLINE_WAIT_SECONDS = 900
IDLE_PASSES = 10

# How many leads of a run its record keeps for the page: more than one person calls in a day, small enough to load at
# once. A run of 10,000 would make a record of 10 MB, and the page reads the last forty.
LEADS_IN_RECORD = 200


def _read_pass(cands, towns, s, ask):
    """([site, or None for one not read], did the line hold?): one pass over these candidates, side by side.
    site["online"]: was this PC online right after a reading that proved nothing?"""
    down = threading.Event()              # this pass's own: a reader the last pass left behind cannot stop this one

    def late(c):
        site = website.unread_site(c, "website did not answer in time")
        site.update(read_again=True, online=None, website_cell=signals.website_cell(site, s["signals"]["website"]))
        return site

    def one(c):
        if down.is_set():
            return None
        site = read_and_check_site(c, towns, s, ask=ask)
        site["online"] = not site["read_again"] or common.online()
        if not site["online"]:
            down.set()
        return site
    found = common.map_with_deadline(one, cands, int(s["speed"]["website_workers"]), SITE_HARD_SECONDS, late)
    cut_off = [site for site in found if site and site["online"] is None]
    if cut_off:
        # WHY ASKED HERE: a reader cut off by the time limit never got to say whether this PC was online. On a line
        # that went silent it may have been cut off while asking, so the limit itself says nothing about the site.
        answer = not down.is_set() and common.online()
        for site in cut_off:
            site["online"] = answer
        if not answer:
            down.set()
    return found, not down.is_set()


def read_sites(cands, towns, s, ask=None):
    """([site], how many could not be read because the line kept dropping, is this PC online?).

    WHY A FAILURE COUNTS ONLY THE SECOND TIME: a router restart or a Wi-Fi drop makes every site read in that moment
    look dead, and a lead is read only once: "the domain may have expired", or no email, would stay in its row for
    good. So a failure the site did not prove itself (website.read_site, "read_again") is believed when it happened
    twice, in two passes, each time with this PC online right after it. A drop that ended a second before the
    question fools the first time, not both.

    WHY A DROP ONLY PAUSES THE PASS: on a dead line each site costs up to a minute, so the first reader that finds
    this PC offline stops the pass; the run waits and goes on with the sites not read yet. Nothing read is thrown
    away: on 10,000 sites, two hours of reading, a few drops are normal."""
    sites, failed, left, idle = [None] * len(cands), Counter(), list(range(len(cands))), 0
    while left and idle < IDLE_PASSES:
        found, held = _read_pass([cands[i] for i in left], towns, s, ask)
        unread, again = [], []
        for i, site in zip(left, found):
            if not site:
                unread.append(i)
                continue
            if not sites[i] or site["pages"] >= sites[i]["pages"]:     # a second visit never replaces a better first
                sites[i] = site
            if site["read_again"]:
                failed[i] += site["online"]
                if failed[i] < 2:
                    again.append(i)
        idle = 0 if any(site and site["online"] for site in found) else idle + 1
        left = unread + again
        if not held and not common.wait_until_online(OFFLINE_WAIT_SECONDS):
            return sites, len(left), False
        if not held and ask:
            ask.resume()
    missed = 0
    for i in left:
        if not sites[i] or not sites[i]["pages"]:
            # Asks nothing of the internet: a business with no website, or only a Facebook page, gets its usual row.
            sites[i] = read_and_check_site(cands[i], towns, s, fetch=lambda url: (None, ""), ask=ask)
            if sites[i]["read_again"]:
                missed += 1
                sites[i]["dropped"] = "this PC's internet connection kept dropping, so the website was not read"
    return sites, missed, True


def todays_run_file():
    """Today's run, kept for --resume: {"asked": its number of leads, "by": "daily" or "hand", "place_ids": the places
    its search found, "complete": did that search finish?}. Always the last real run that was started, finished or not:
    `run --resume` goes on with that one, and the daily task's next attempt only with its own (_run).

    In data\\resume, not data\\runs: a file named "<date>-candidates" sorts after "<date>-<time>", so "the newest run
    record" (what CLAUDE.md tells Claude to read when a run fails) was this file instead."""
    return common.data_dir("resume", "%s.json" % common.today().isoformat())


def cut_short(disc, found, asked):
    """The one rule for "is today's search finished?": the search reported a Google failure (disc["error"]) and found
    fewer candidates than asked. Such a run writes what it found, then stops as a stop, never as "finished", so
    `daily` tries again at its next firing (unless the failure itself says retrying cannot help: a refused key or a
    used-up daily limit, daily.NO_RETRY). The retry searches again for the rest only (_run, "resume")."""
    if not disc.get("error") or found >= asked:
        return ""
    return ("Google stopped answering during the search, so this run found %d of the %d new places asked for (%s); "
            "the next try searches for the rest" % (found, asked, disc["error"]))


def build_row(rec, site):
    row = leadnorm.empty_row()
    row.update({
        "Business Name": rec["name"],
        "Category": site.get("category") or rec.get("category", ""),
        "Phone": rec.get("phone", ""),
        "Phone (international)": rec.get("phone_intl", ""),
        "Email": site.get("email", ""),
        "Website": leadnorm.strip_tracking(site.get("website", "")),
        "Street": rec.get("street", ""),
        "City": rec.get("city", ""),
        "Region": rec.get("region", ""),
        "Postal Code": rec.get("postal_code", ""),
        "Country": rec.get("country", ""),
        "Rating": rec.get("rating", ""),
        "Reviews": int(rec.get("reviews") or 0),
        "Facebook Page": site.get("facebook", ""),
        "Google Maps Link": rec.get("maps_url", ""),
        "Email Source": site.get("email_source", ""),
        "Found On": common.today().isoformat(),
        "Place ID": rec["place_id"],
    })
    return row


def add_ai_findings(row, site):
    """What the user's own checks found, into the cells that exist: a sign counts like any other, a note is a note."""
    signs = [x for part in site.get("ai") or [] for x in part["signs"]]
    if signs:
        seen = row["Website Signals"] if row["Website Signals"] not in ("", "None found") else ""
        row["Website Signals"] = "; ".join([seen] * bool(seen) + signs)
    row["_fired"].extend([True] * len(signs))
    return site.get("notes", []) + [x for part in site.get("ai") or [] for x in part["notes"]]


# A check of the user's own that reads the website can leave a place out after the search. So that a run still brings the
# number asked for, it then finds this many times that number, and reads on only while seats are empty. The places not
# read are not lost: they are stored, and the next run takes them first, without a search.
SPARE_PLACES = 2


def read_until_enough(cands, want, towns, s, ask, rec):
    """(candidates, sites, missed, online): the websites of the first `want` places that no check leaves out. Before the
    reviews are screened and anything is paid for."""
    kept, sites, misfits, missed, at = [], [], [], 0, 0
    while len(kept) < want and at < len(cands):
        part = cands[at:at + want - len(kept)]
        read, n, online = read_sites(part, towns, s, ask)
        missed += n
        if not online:
            return kept, sites, missed, False
        at += len(part)
        for c, site in zip(part, read):
            why = next((x["leave_out"] for x in site.get("ai") or [] if x["leave_out"]), "")
            if why:
                misfits.append((c["place_id"], why))
                rec["left_out_by_ai"].append({"name": c["name"], "why": why})
            else:
                kept.append(c)
                sites.append(site)
    rec["spare_places"] = len(cands) - at
    if misfits and not rec["dry_run"]:
        sweep.turn_down(s, misfits)
    if misfits and len(kept) < want:
        rec["warnings"].append("your checks left out %s after reading their websites, more than this run had spare, so it "
                               "brings %d of %d; another run goes on from here" % (
                                   common.count(len(misfits), "place"), len(kept), want))
    return kept, sites, missed, True


def ai_lines(rec):
    """The report's lines about the AI checks: what they cost, whom they left out, and whether they went quiet."""
    ai, out = rec["ai_checks"], Counter(x["why"].replace(checks.MARK, "") for x in rec["left_out_by_ai"])
    lines = ["AI checks (Jev): %s, %s. Left out: %s%s" % (
        common.count(ai["requests"], "question"), "under $0.01" if ai["usd"] < 0.005 else "$%.2f" % ai["usd"],
        common.count(sum(out.values()), "place") if out else "nobody",
        " (%s); their names are in the run record" % "; ".join(
            "%d: %s" % (n, why) for why, n in out.most_common(6)) if out else "")]
    if ai["unanswered"]:
        lines.append("Warning: the AI checks gave no answer to %s (%s); the rules decided there" % (
            common.count(ai["unanswered"], "question"), ai["problem"]))
    return lines


def count_signals(row, fired):
    n = sum(1 for f in fired if f)
    if isinstance(row.get("Review Signal"), int) and row["Review Signal"] > 0:
        n += 1
    for col in ("Google Ads", "Facebook Ads"):
        if str(row.get(col, "")).startswith("Yes"):
            n += 1
    if row.get("Hiring") and not str(row["Hiring"]).startswith("No"):
        n += 1
    return n


def report_text(rec):
    """The block Claude passes on word for word. Numbers come only from the run record."""
    d, sig = rec.get("discovery", {}), rec.get("review_signal", {})
    lines = ["LEAD RUN %s%s" % (rec["date"], " (DRY RUN: nothing was written)" if rec.get("dry_run") else "")]
    if rec.get("stopped"):
        lines.append("STOPPED: %s" % rec["stopped"])
    if rec.get("dry_run"):
        # "0 written (asked for 10)" reads like a failure; a dry run never writes.
        lines.append("New leads: %s found and checked, %s held back for bad data (asked for %s)" % (
            rec.get("built", 0), rec.get("held_back", 0), rec.get("asked")))
    else:
        lines.append("New leads: %s written, %s held back for bad data (asked for %s)" % (
            rec.get("written", 0), rec.get("held_back", 0), rec.get("asked")))
    req = d.get("requests_this_run") or {}
    month = d.get("places_requests_this_month") or {}
    # Three kinds of Google search, each with its own free allowance (costs.py). All three are counted in both
    # numbers: "searches this run: 10 (this month: 9 ...)" would not add up.
    kinds = (("atmosphere", "with reviews"), ("enterprise", "without reviews"), ("pro", "for the area outline"))
    parts = ["%s %s" % (req[k], label) for k, label in kinds if req.get(k)]
    this_run = " (%s)" % ", ".join(parts) if parts else ""
    lines.append("Google searches this run: %s%s. This month: %s with reviews, %s without (1,000 free each), "
                 "%s area lookups and setup tests (5,000 free)" % (
                     sum(req.values()), this_run, month.get("atmosphere", 0), month.get("enterprise", 0),
                     month.get("pro", 0)))
    lines.append("Map squares searched: %s; still open in your areas: %s" % (
        d.get("squares_searched", 0), d.get("squares_open_left", "?")))
    if sig:
        lines.append("Review signal: %s checked, %s with matching reviews, %s not checked (blank)" % (
            sig.get("checked", 0), sig.get("with_signal", 0), sig.get("not_checked", 0)))
    usd = float(rec.get("apify_usd") or 0.0)
    # "$0.00" after two paid job searches ($0.002) reads as if nothing ran.
    paid = "under $0.01" if 0 < usd < 0.005 else "$%.2f" % usd
    lines.append("Cost this run: Apify %s; AI screener %s (%s)" % (
        paid, common.count(rec.get("ai_calls", 0), "call"), rec.get("ai_plan") or "Gemini, free tier"))
    if rec.get("ai_checks"):
        lines.extend(ai_lines(rec))
    warnings = rec.get("warnings") or []
    for w in warnings[:8]:
        lines.append("Warning: %s" % w)
    if len(warnings) > 8:
        # Never drop a warning without saying so: the full list is in the run record.
        lines.append("Warning: %d more in the run record (data\\runs)" % (len(warnings) - 8))
    earlier = rec.get("written_earlier") or 0
    if earlier:
        lines.append("Today's earlier attempt had already added %s: %d today in all." % (
            common.count(earlier, "lead"), earlier + rec.get("written", 0)))
    if rec.get("stopped"):
        lines.append("RESULT: stopped - see the reason above. Nothing after that step ran.")
    elif rec.get("dry_run"):
        lines.append("RESULT (dry run): %s found and checked; see %s" % (common.count(rec.get("built", 0), "lead"),
                                                                       rec.get("preview_file", "")))
    elif rec.get("written"):
        where = ""
        if rec.get("output_files"):
            # An Excel file holds 25,000 leads, then a numbered one is started: name it, or the user looks in the
            # first file and finds nothing new.
            where = " (%s)" % ", ".join(os.path.basename(f) for f in rec["output_files"])
        lines.append("RESULT: %s added to your %s%s." % (common.count(rec["written"], "new lead"),
                                                       rec.get("output_label", "output"), where))
    elif earlier:
        lines.append("RESULT: nothing left to add: today's leads are in your %s." % rec.get("output_label", "output"))
    else:
        lines.append("RESULT: nothing new to add (%s)." % (d.get("stop_reason") or "no new candidates"))
    return "\n".join(lines)


def run(count=None, dry_run=False, resume=False, raw_settings=None, out=None, by="hand"):
    """Returns the run record (also saved under data/runs/). Never raises for an expected stop. One run at a time
    on this PC (common.run_lock says why); a second one stops at once and spends nothing.
    `by`: who started it, a person ("hand") or the daily task ("daily")."""
    try:
        with common.run_lock():
            return _run(count, dry_run, resume, raw_settings, out, by)
    except common.Busy:
        return _run(count, dry_run, resume, raw_settings, out, by,
                    stop_now="another Leadvark run is going on right now, so this one did not start (nothing was spent)")


def _run(count, dry_run, resume, raw_settings, out, by, stop_now=""):  # pylint: disable=too-many-arguments
    started = time.time()
    s = settings_mod.load(raw_settings)
    run_file, saved = todays_run_file(), None
    if resume and not stop_now:
        saved = common.load_json(run_file, None, damaged=None)
        # The daily task goes on with its own run only. WHY: a run typed by hand the same day has its own number of
        # leads, and may be finished: the task would add too many, or nothing.
        if not isinstance(saved, dict) or not isinstance(saved.get("asked"), int) or (
                by == "daily" and saved.get("by") != by):
            saved = None
    # A resumed run keeps its own number: `run --count 3`, stopped and resumed, is still a run of 3.
    count = int(saved["asked"] if saved else count or s["leads"]["per_run"])
    if not 1 <= count <= settings_mod.MAX_PER_RUN:
        # The same limit as leads.per_run: the run, its caps and its memory are built and tested up to it.
        stop_now = stop_now or "--count must be from 1 to %d" % settings_mod.MAX_PER_RUN
    rec = {"version": __version__,                 # which code wrote these rows, for bug reports
           "date": common.today().isoformat(), "started_at": common.now_iso(), "asked": count, "dry_run": dry_run,
           "resume": resume, "steps": {}, "warnings": [], "written": 0, "held_back": 0, "built": 0, "left_out_by_ai": []}
    ask = None                                     # the AI checks, when the settings are read and any is on
    path = common.data_dir("runs", "%s-%s%s.json" % (rec["date"], dt.datetime.now().strftime("%H%M%S"),
                                                      "-dry" if dry_run else ""))

    def step(name, t0):
        rec["steps"][name] = round(time.time() - t0, 1)

    def finish(stopped=""):
        if stopped:
            rec["stopped"] = stopped
        if ask:
            rec["ai_checks"] = ask.summary()
        if costs.unsaved():
            rec["warnings"].insert(0, "part of this run's spending could not be saved in data\\costs.json (another "
                                      "program holds the file, or the disk is full), so this month's count is too low")
        rec["seconds"] = round(time.time() - started, 1)
        rec["report"] = report_text(rec)
        common.save_json(path, rec)
        return rec

    if stop_now:
        return finish(stop_now)
    if not saved and not dry_run:
        # From here on this is today's run, also when it stops at a check below: a resume must not find an older one.
        try:
            common.save_json(run_file, {"asked": count, "by": by, "place_ids": [], "complete": False})
        except OSError:
            pass                                  # held by another program: written again after the search
    try:
        costs.load()
    except costs.Damaged as exc:
        return finish(str(exc))
    t0 = time.time()
    probs = settings_mod.problems(s)
    if probs:
        return finish("settings.json is not complete: " + "; ".join(probs))
    key = common.read_key("places")
    if not key:
        return finish("no Google Places key (google-places-key.txt)")
    ask = checks.make(s)
    common.say("Reading the list you already have")
    try:
        out = out or output_mod.make(s)
        rec["output_label"] = out.label
        known = known_mod.load(out)
        # A Google Sheet holds about 370,000 leads. Asked before anything is spent: a run that could not write its
        # leads would have paid for them for nothing.
        left = out.rows_left() if hasattr(out, "rows_left") and not dry_run else None
    except output_mod.OutputError as exc:
        return finish("could not read your %s, so nothing was spent: %s" % (
            {"sheet": "sheet", "excel": "Excel file"}.get(s["output"]["kind"], "CSV file"), exc))
    rec["known"] = known.report
    if left is not None:
        rec["sheet_rows_left"] = left
        if left < 1:
            return finish("your Google Sheet is full (Google allows 10 million cells in one spreadsheet), so nothing "
                          "was spent. Make a new sheet and connect it (onboarding/google-sheet.md).")
        if left < count:
            rec["warnings"].append("your Google Sheet has room for %d more leads, so this run takes %d"
                                   % (left, left))
            count = left
        elif left < 10 * count:
            rec["warnings"].append("your Google Sheet has room for about %d more leads (Google allows 10 million "
                                   "cells): make a new sheet soon (onboarding/google-sheet.md)" % left)
    elif hasattr(out, "rows_left") and not dry_run:
        # Only a script from before version 2 does not say: it refuses new rows past the sheet's first 1,000.
        rec["warnings"].append("the script in your Google Sheet is out of date: paste the new one and deploy a New "
                               "version (onboarding/google-sheet.md, \"Updating the script\")")
    step("gate", t0)

    # 2. the sweep, or today's saved candidates on --resume
    common.say("Searching Google Maps for new businesses")
    t0 = time.time()
    sweep.backfill_store_keys()                                 # once, for a database from an older version
    website.learn_shared_sites_from_store()                     # listing sites and builders (website.py says why)
    disc = {"warnings": rec["warnings"]}
    want, spares = count, SPARE_PLACES if ask and ask.needs_spares else 1
    earlier = (saved or {}).get("place_ids") or []              # what the resumed run had found before it stopped
    if earlier:
        rec["written_earlier"] = known.count_written(list(db.get_places(earlier).values()))
    # No places means the stopped run found nothing to reuse (Google was down, say), and "complete": False that its
    # search was cut short (cut_short): both search again.
    if earlier and saved.get("complete", True):
        store = db.get_places(earlier)
        cands = [store[pid] for pid in earlier if pid in store
                 and not known.match(pid, store[pid].get("phone_intl"), store[pid].get("name"),
                                     store[pid].get("street"))]
        want = max(1, count - rec["written_earlier"])
        # The search step fills the month's counts and the squares left; a resumed run skips it, so read them here.
        # WHY: otherwise a resumed run reports "This month: 0 with reviews" after 50.
        disc.update(stop_reason="resumed: today's candidates reused, no new search", requests_this_run={},
                    squares_searched=0, squares_open_left=sweep.squares_open(s),
                    places_requests_this_month={k: costs.places_used(k) for k in ("atmosphere", "enterprise", "pro")})
    else:
        if earlier:
            # The stopped run was cut short: the places it already wrote count toward its number, so it ends with the
            # number asked for, not that number on top of what was written.
            store = db.get_places(earlier)
            done = sum(1 for pid in earlier if pid in store and known.match(
                pid, store[pid].get("phone_intl"), store[pid].get("name"), store[pid].get("street")))
            count = want = max(1, count - done)
            rec["asked_after_earlier_attempts"] = count
        cands = sweep.discover(s, key, known, count * spares, disc, fit=ask if ask and ask.is_gate else None)
        rec["left_out_by_ai"] = disc.pop("left_out_by_ai", [])
        if not dry_run and cands:
            # A dry run's few candidates must not replace a stopped real run's list, which the next `--resume`
            # (or the next firing of the daily task) continues from.
            # The earlier attempts' places stay in it: a third attempt must count what the first one wrote too.
            ids = [c["place_id"] for c in cands]
            common.save_json(run_file, {"asked": rec["asked"], "by": saved.get("by") if saved else by,
                                        "place_ids": [p for p in earlier if p not in set(ids)] + ids,
                                        "complete": not cut_short(disc, len(cands), count)})
    rec["discovery"] = {k: v for k, v in disc.items() if k != "warnings"}
    step("sweep", t0)
    if disc.get("error") and not cands:
        return finish("the Google search could not run: %s" % disc["error"])
    if not cands:
        return finish()                             # an honest "nothing new to add", with the reason in the report
    short = cut_short(disc, len(cands), count)

    # 3. websites, reviews, free signals
    common.say("Reading %s" % common.count(min(want, len(cands)), "website"))
    t0 = time.time()
    rec["shared_sites"] = website.learn_shared_sites_from_store()   # again, with today's finds
    # The first part of each area name ("Scarborough" of "Scarborough, Toronto, ON"): the town check's fallback for
    # businesses with no town on Google (website.ownership says why).
    towns = [geo.town_of(a["name"]) for a in s["area"]["areas"] if a.get("name")]
    cands, sites, missed, online = read_until_enough(cands, want, towns, s, ask, rec)
    step("websites", t0)
    if not online:
        # The steps after this one need the internet too. Nothing paid is lost: the places are saved, and the AI and
        # Apify have not been asked yet.
        return finish("this PC's internet connection dropped while the websites were being read and did not come back "
                      "in %d minutes (%s missed), so nothing was written; %s" % (
                          OFFLINE_WAIT_SECONDS // 60, common.count(missed, "website"),
                          "run the dry run again when it is back" if dry_run else
                          "`run --resume` continues with the same places, without searching again"))
    if missed:
        rec["warnings"].append("this PC's internet connection kept dropping, so %s could not be read; their rows say "
                               "so" % common.count(missed, "website"))
    if not cands:
        rec["discovery"]["stop_reason"] = "your AI checks left out every new place"
        return finish(short)
    common.say("Screening the reviews")
    t0 = time.time()
    scr = screener.make(s)
    client = apify.Apify(common.read_key("apify"), s["budgets"])
    reviews.apply(cands, s, scr, client, rec)
    rec["ai_calls"], rec["ai_usd"], rec["ai_plan"] = scr.calls, scr.usd, scr.plan()
    step("reviews", t0)
    rows = []
    chains = db.key_counts({k for c in cands for k in filters.chain_keys(c)})
    for c, site in zip(cands, sites):
        row = build_row(c, site)
        row["Review Signal"] = c.get("review_signal") if c.get("review_signal") is not None else ""
        row["Review Quote"] = c.get("review_quote", "")
        wcell, wfired = site["website_cell"]
        row["Website Signals"] = wcell
        hours, hfired = signals.hours_cell(c, s["signals"]["hours"])
        row["Hours Closed / Week"] = hours
        rfired = signals.rating_fired(c, s["signals"]["rating"])
        row["_fired"] = [wfired, hfired, rfired]
        fl = filters.flags(c, chains)
        if site.get("dropped"):
            fl.append(site["dropped"])
        row["Flags"] = "; ".join(fl + add_ai_findings(row, site))
        rows.append(row)

    # 4. optional paid checks
    t0 = time.time()
    signals.check_ads(rows, s, client, rec)
    signals.check_hiring(rows, s, client, rec)
    rec["apify_usd"] = client.spent_this_run()
    rec["apify_runs"] = client.runs
    step("paid_signals", t0)
    for row in rows:
        row["Signals Found"] = count_signals(row, row.pop("_fired"))
    rows.sort(key=lambda r: -r["Signals Found"])
    rec["built"] = len(rows)

    # 5. validate, then write
    good, held, warns, refused, why = validate.check(rows, s)
    rec["held_back"] = len(held)
    rec["held_back_rows"] = [{"name": h["row"]["Business Name"], "reasons": h["reasons"]} for h in held]
    rec["warnings"].extend(warns[:20])
    if held and not dry_run:
        common.save_json(common.data_dir("held_back", "%s.json" % rec["date"]), rec["held_back_rows"])
    if refused:
        return finish(why)                          # nothing marked: after the upstream fix they are tried again
    # A row skipped as the same business as another one in this run is not a lead: the count says so.
    rec["built"] = len(good) + len(held)
    if held and not dry_run:
        # Marked so the next run does not pay to rebuild the same faulty row every day.
        # `python -m leadvark forget <place id>` lets one be tried again after a fix.
        ids = {h["row"]["Place ID"] for h in held}
        known_mod.mark([c for c in cands if c["place_id"] in ids], "rejected", "held back for bad data")
    if dry_run:
        # The preview is an Excel file for the user to open (see output.py: a CSV shows wrongly in Excel on many
        # PCs), and every column of the first 15 rows goes into the run record, which is what Claude reads.
        preview = common.data_dir("runs", "%s-dry-run-preview.xlsx" % rec["date"])
        try:
            if os.path.exists(preview):
                os.remove(preview)
        except OSError:                             # open in Excel: this preview gets a name of its own
            preview = common.data_dir("runs", "%s-dry-run-preview-%s.xlsx" % (rec["date"],
                                                                              dt.datetime.now().strftime("%H%M%S")))
        try:
            output_mod.ExcelOutput(preview).append(good)
            rec["preview_file"] = preview
        except output_mod.OutputError as exc:
            rec["warnings"].append("the preview file was not saved: %s" % exc)
        rec["preview"] = [{k: r.get(k, "") for k in leadnorm.COLUMNS} for r in good[:15]]
        return finish(short)
    common.say("Adding the new leads to your %s" % out.label)
    t0 = time.time()
    try:
        res = out.append(good)
    except output_mod.OutputError as exc:
        # Marked "built", not "routed": the next run's gate re-reads the output, so the rows that did go in are
        # skipped there and the rest are written then.
        known_mod.mark([c for c in cands], "built")
        rec["written"] = getattr(exc, "appended", 0)
        return finish("writing to your %s failed after %s: %s" % (out.label, common.count(rec["written"], "row"),
                                                                 exc))
    rec["written"] = res.get("appended", 0)
    # The first of them (the likeliest) stay in the record, so the page (ui.py) can show the newest leads whichever
    # list the user chose: a Google Sheet cannot be read back cheaply, and an Excel file may be open.
    rec["leads"] = [{k: r.get(k, "") for k in leadnorm.COLUMNS} for r in good[:LEADS_IN_RECORD]]
    if res.get("files"):
        rec["output_files"] = res["files"]
    if not res.get("readback_ok", True):
        rec["warnings"].append("the rows read back from the sheet differ from what was sent: %s"
                               % "; ".join(res.get("readback_problems") or []))
    written_ids = {r["Place ID"] for r in good}
    known_mod.mark([c for c in cands if c["place_id"] in written_ids], "routed")
    step("write", t0)
    return finish(short)


def main(args):
    rec = run(count=args.count, dry_run=args.dry_run, resume=args.resume)
    print(rec["report"])
    if args.json:
        print(json.dumps({k: v for k, v in rec.items() if k != "report"}, indent=1, ensure_ascii=False,
                         default=str))
    return 1 if rec.get("stopped") else 0
