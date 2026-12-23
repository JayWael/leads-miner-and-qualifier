"""`python -m leadvark estimate`: what the user's chosen volume will cost, measured on their own dry run.

WHY MEASURED, NOT GUESSED
-------------------------
How many leads one Google search yields depends entirely on the trade and the town: in Leadvark's tests it ranged
from under 1 to 17. A cost estimate copied from someone else's niche would be wrong in both directions. So onboarding first runs a small real dry run in the user's own
areas and categories, and this file scales THAT run's recorded numbers:

* Google searches per lead (counted by price type in the run record),
* Apify dollars per lead (as Apify reported each run's cost), except the job search: it is one search per job
  title every `every_days`, whatever the number of leads, so it is scaled by searches a month instead. Scaling it
  per lead would overstate it several times over; and when the dry run's job search failed, its cost would be
  missing. Unmeasured, the estimate uses the most it can charge, and says so.
* reviews the AI screened per lead,
* the map squares still open in the user's areas, to say roughly how long the areas last.

WHICH RUN IT MEASURES
---------------------
Not simply the newest. A dry run repeated after a settings change reuses the places and reviews the first one paid
for, so it measures almost nothing ("about 0 Google searches a month"). A daily run always meets new places, so the cost of a
lead is measured on the newest run that searched Google, and the weekly job search on the newest run that ran it.

The estimate says how many leads it was measured on. A small dry run gives a rough estimate, and the text says so.
Prices for going past the free allowance come from costs.PRICES (Google's page, with the date it was read).
"""
import glob
import json
import os

from . import apify, calculator, checks, common, costs, settings as settings_mod, sweep

WEEKS_PER_MONTH = 4.33


def records():
    """Every run record with leads in it, oldest first, as (path, record)."""
    out = []
    for f in sorted(glob.glob(os.path.join(common.data_dir("runs"), "*.json"))):
        if f.endswith("-candidates.json"):
            continue                                # where versions before 0.2.13 kept the --resume file
        rec = common.load_json(f, {}, damaged={})
        if isinstance(rec, dict) and rec.get("built"):
            out.append((f, rec))
    return out


def searches_in(rec):
    req = (rec.get("discovery") or {}).get("requests_this_run") or {}
    return sum(v for k, v in req.items() if k in ("atmosphere", "enterprise"))


def searches_used(rec):
    """The searches behind the leads of this run. A run with spare places (run.SPARE_PLACES) also found some for the next
    one, and counting their searches here would make a lead look up to twice as dear."""
    disc = rec.get("discovery") or {}
    found, spare = int(disc.get("candidates_found") or 0), int(rec.get("spare_places") or 0)
    return searches_in(rec) * (1 - min(spare, found) / float(found) if found else 1)


def ran_job_search(rec):
    return any(r.get("actor") == apify.INDEED_ACTOR for r in rec.get("apify_runs") or [])


def latest_record():
    """The record to measure a lead's cost on: the newest that searched Google, else the newest (see the header)."""
    recs = records()
    for f, rec in reversed(recs):
        if searches_in(rec):
            return f, rec
    return recs[-1] if recs else (None, None)


def jobs_record():
    """The newest record that ran the job search, or None."""
    for _, rec in reversed(records()):
        if ran_job_search(rec):
            return rec
    return None


def estimate(rec, s, jobs_rec=None):
    """`rec` measures the cost of a lead; `jobs_rec` (when given) the job search."""
    leads = max(1, int(rec.get("built") or 0))
    req = (rec.get("discovery") or {}).get("requests_this_run") or {}
    searches = searches_in(rec)
    per_run = int(s["leads"]["per_run"])
    # Whole runs: "21 runs a month, about 216 leads" with 10 leads a run would not add up.
    runs_per_month = int(round(len(s["schedule"]["days"]) * WEEKS_PER_MONTH))
    leads_month = per_run * runs_per_month
    searches_month = searches_used(rec) / float(leads) * leads_month
    free = costs.PRICES["places"]["atmosphere"][0]
    budget = int(s["budgets"]["places_monthly"].get("atmosphere") or 0) + int(
        s["budgets"]["places_monthly"].get("enterprise") or 0)
    runs = rec.get("apify_runs")
    if runs is None:
        per_lead_usd = float(rec.get("apify_usd") or 0)
    else:
        per_lead_usd = sum(float(r.get("usd") or 0) for r in runs if r.get("actor") != apify.INDEED_ACTOR)
    jobs_source = jobs_rec if jobs_rec is not None else rec
    jobs = [float(r.get("usd") or 0) for r in jobs_source.get("apify_runs") or []
            if r.get("actor") == apify.INDEED_ACTOR]
    hiring_usd = sum(jobs) if jobs else None
    hiring = s["signals"]["hiring"]
    hiring_month, hiring_is_cap = 0.0, False
    every = max(1, int(hiring.get("every_days") or 7))
    if hiring.get("on") and hiring.get("job_titles"):
        if hiring_usd is None:          # not searched in the dry run (failed, or a recent search was reused)
            per_title = apify.indeed_max_charge(int(hiring.get("max_jobs_per_title") or 50))
            hiring_usd = len(hiring["job_titles"]) * per_title
            hiring_is_cap = True
        hiring_month = hiring_usd * min(runs_per_month, 30.4 / every)
    apify_leads_month = per_lead_usd / leads * leads_month
    apify_month = apify_leads_month + hiring_month
    # Reviews, not calls: a dry run repeated on the same places asks the AI nothing, but its record still says how many
    # reviews there were; and the user may have changed the screener since.
    reviews_day = float((rec.get("review_signal") or {}).get("reviews_screened") or 0) / leads * per_run
    ai = calculator.screening(reviews_day, runs_per_month)
    checks_on = checks.switched_on(s)
    open_sq = (rec.get("discovery") or {}).get("squares_open_left")
    squares = (rec.get("discovery") or {}).get("squares_searched") or 0
    return {
        "measured_on": (rec.get("started_at") or "")[:16].replace("T", " "),
        "measured_on_leads": int(rec.get("built") or 0),
        "measured_searches": searches,
        "leads_per_search": round(leads / searches_used(rec), 1) if searches_used(rec) else None,
        "runs_per_month": runs_per_month,
        "leads_per_month": int(leads_month),
        "google_searches_per_month": int(round(searches_month)),
        "google_free_per_month": free,
        "google_budget_per_month": budget,
        "google_cost_beyond_free_usd": costs.places_cost_beyond_free("atmosphere", int(searches_month)),
        "fits_budget": searches_month <= budget,
        "apify_usd_per_month": round(apify_month, 2),
        "apify_leads_usd_per_month": round(apify_leads_month, 2),
        "apify_hiring_usd_per_month": round(hiring_month, 2),
        "apify_hiring_is_cap": hiring_is_cap,
        "hiring_every_days": every,
        "apify_cap_usd": float(s["budgets"].get("apify_monthly_usd") or 0),
        "apify_free_credit_usd": costs.PRICES["apify_free_monthly_usd"],
        "ai_screener": s["signals"]["review_complaints"]["screener"],
        "ai_reviews_per_day": max(1, int(round(reviews_day))), "ai_calls_per_day": max(1, ai["gemini_calls"]),
        "gemini_paid": ai["gemini_paid"], "gemini_usd_per_month": ai["gemini_usd"], "jev_usd_per_month": ai["jev_usd"],
        "checks_on": len(checks_on), "checks_usd_per_month": round(calculator.checks_usd(s) * leads_month, 4),
        "jev_cap_usd": float(s["budgets"].get("jev_monthly_usd") or 0),
        "searches_per_run_budget": int(s["budgets"].get("places_per_run") or 0),
        "squares_open_left": open_sq,
        "searches_per_square": round(sum(req.values()) / float(squares), 1) if squares else None,
    }


def text(e):
    when = (" of %s" % e["measured_on"]) if e.get("measured_on") else ""
    if e["measured_searches"]:
        lines = ["Measured on your run%s: %s from %s (about %s leads per search)." % (
            when, common.count(e["measured_on_leads"], "lead"), common.count(e["measured_searches"], "Google search"),
            e["leads_per_search"])]
    else:
        lines = ["Measured on your run%s: %s, all from earlier searches, so the Google numbers below are not "
                 "measured. Run a dry run in a new area or category to measure them." % (
                     when, common.count(e["measured_on_leads"], "lead"))]
    if e["measured_on_leads"] < 10:
        lines.append("That is a small sample, so treat these numbers as rough.")
    lines.append("Your plan: %d runs a month, about %d leads a month." % (e["runs_per_month"], e["leads_per_month"]))
    lines.append("Google: about %d searches a month. Free: %d. Your budget stops at %d." % (
        e["google_searches_per_month"], e["google_free_per_month"], e["google_budget_per_month"]))
    if not e["fits_budget"]:
        lines.append("  That is more than your budget: runs will stop when it is used up and continue next month.")
    if e["google_cost_beyond_free_usd"]:
        lines.append("  Going past the free amount would cost about $%.2f a month (Google's price list)."
                     % e["google_cost_beyond_free_usd"])
    if e["apify_usd_per_month"] or e["apify_cap_usd"]:
        lines.append("Apify: about $%.2f a month. Your cap: $%.2f. Apify's free plan gives $%.2f a month." % (
            e["apify_usd_per_month"], e["apify_cap_usd"], e["apify_free_credit_usd"]))
        if e["apify_cap_usd"] < e["apify_usd_per_month"]:
            # "$1.83 a month. Your cap: $1.00." alone leaves the user to work out what happens next.
            day = max(1, int(30.4 * e["apify_cap_usd"] / e["apify_usd_per_month"]))
            lines.append("  Your cap is lower: the paid checks stop when it is reached, around day %d of the month, "
                         "and their cells stay blank (not checked) until the next month. A cap of about $%.2f "
                         "covers the whole month." % (day, e["apify_usd_per_month"]))
        if e["apify_hiring_usd_per_month"]:
            lines.append("  Of that, the job search: $%.2f (one search per job title every %d days%s)." % (
                e["apify_hiring_usd_per_month"], e["hiring_every_days"],
                "; the dry run did not measure it, so this is the most it can charge" if e["apify_hiring_is_cap"]
                else ""))
    else:
        lines.append("Apify: not used ($0).")
    note = costs.cloud_limit_note(e.get("searches_per_run_budget") or 0)
    if note:
        lines.append(note)
    if e["ai_screener"] == "jev":
        lines.append("AI screener (Jev): about %s a day, %s a month. Your budget: $%.2f." % (
            common.count(e["ai_reviews_per_day"], "review"), calculator.dollars(e["jev_usd_per_month"]),
            e["jev_cap_usd"]))
        if e["jev_cap_usd"] < e["jev_usd_per_month"]:
            lines.append("  Your budget is lower: when it is used up, the review cells stay blank (not checked) until "
                         "the next month.")
    elif e["gemini_paid"]:
        lines.append("AI screener (Gemini): about %s a day, more than the free %d. With billing turned on for the "
                     "key: about $%.2f a month." % (common.count(e["ai_calls_per_day"], "call"),
                                                    calculator.GEMINI_FREE_PER_DAY, e["gemini_usd_per_month"]))
    else:
        lines.append("AI screener (Gemini, free): about %s a day." % common.count(e["ai_calls_per_day"], "call"))
    if e["checks_on"]:
        jev_all = e["checks_usd_per_month"] + (e["jev_usd_per_month"] if e["ai_screener"] == "jev" else 0)
        lines.append("AI checks (Jev): the %d you switched on cost %s a month. Your Jev budget: $%.2f." % (
            e["checks_on"], calculator.dollars(e["checks_usd_per_month"]), e["jev_cap_usd"]))
        if e["jev_cap_usd"] < jev_all:
            lines.append("  Your budget is lower than everything Jev is asked (%s): when it is used up, the rules decide "
                         "alone until the next month." % calculator.dollars(jev_all))
    if e["squares_open_left"] is not None and e["searches_per_square"]:
        lines.append("Map squares still unsearched in your areas: %s (about %d more searches at today's rate; "
                     "dense centres split into more squares)." % (
                         e["squares_open_left"], int(e["squares_open_left"] * e["searches_per_square"])))
    return "\n".join(lines)


def measured_ratios(rec):
    """The calculator's ratios from a run that searched Google, or {} (calculator.TYPICAL is used instead)."""
    if not rec or not searches_in(rec):
        return {}
    leads = max(1, int(rec.get("built") or 0))
    by_actor = {}
    for r in rec.get("apify_runs") or []:
        by_actor[r.get("actor")] = by_actor.get(r.get("actor"), 0.0) + float(r.get("usd") or 0)
    disc = rec.get("discovery") or {}
    squares = disc.get("squares_searched") or 0
    return {"leads_per_search": round(leads / searches_used(rec), 2) if searches_used(rec) else 0,
            "searches_per_square": (round(sum((disc.get("requests_this_run") or {}).values()) / float(squares), 2)
                                    if squares else 0),
            "reviews_per_lead": round(float((rec.get("review_signal") or {}).get("reviews_screened") or 0) / leads, 3),
            "google_ads_usd_per_lead": by_actor.get(apify.GOOGLE_ADS_ACTOR, 0) / leads,
            "facebook_ads_usd_per_lead": by_actor.get(apify.FACEBOOK_ADS_ACTOR, 0) / leads}


def main_volume(leads_per_day, days, table, as_json):
    """The calculator (calculator.py): with the user's settings and measured ratios when they exist. Writes
    nothing: before onboarding there is no data folder, and asking a price must not make one."""
    from . import db
    s = None
    if os.path.exists(os.path.join(common.home(), "settings.json")):
        try:
            s = settings_mod.load()
        except (Exception, SystemExit):             # noqa: BLE001 -- a half-written settings file: use defaults
            s = None
    data = os.path.join(common.home(), "data")
    _, rec = latest_record() if os.path.isdir(os.path.join(data, "runs")) else (None, None)
    ratios = measured_ratios(rec)
    if not days:
        days = int(round(len(s["schedule"]["days"]) * WEEKS_PER_MONTH)) if s else 30
    if table:
        print(calculator.table(ratios, s, days_per_month=days))
        return 0
    if not 1 <= leads_per_day <= 10000:
        print("--leads-per-day must be from 1 to 10000.")
        return 1
    squares = None
    if s and s["area"]["areas"] and os.path.exists(db.path()):
        # Only once every area has been looked up: until then an area counts as one square, far too few.
        state = sweep.load_sweep(s)
        if all((state["areas"].get(a["name"]) or {}).get("viewport") for a in s["area"]["areas"]):
            squares = sweep.squares_open(s, state)
    p = calculator.plan(leads_per_day, days, ratios, s, squares)
    print(json.dumps(p, indent=1) if as_json else calculator.text(p))
    return 0


def main(as_json=False, leads_per_day=None, days=0, table=False):
    if leads_per_day or table:
        return main_volume(leads_per_day or 0, days, table, as_json)
    _, rec = latest_record()
    if not rec:
        print("No run with leads yet: run `python -m leadvark run --count 10 --dry-run` first.")
        return 1
    s = settings_mod.load()
    e = estimate(rec, s, jobs_record())
    # Today's count from the saved map, not the measured run's: that run may be older than later searches or a
    # changed area.
    e["squares_open_left"] = sweep.squares_open(s)
    print(json.dumps(e, indent=1) if as_json else text(e))
    return 0
