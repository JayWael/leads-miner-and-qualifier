"""`python -m leadvark estimate --leads-per-day N`: what N leads a day would cost and how long each day's run takes.

WHAT IT ANSWERS
---------------
For any daily volume from 1 to 10,000 leads: the Google searches, the AI screening and the Apify checks it needs, what
each costs a month beyond the free allowances, roughly how long the daily run takes, and which settings to change.
`--table` prints the same for 100, 1,000, 5,000 and 10,000 leads a day.

WHERE THE NUMBERS COME FROM
---------------------------
* **The ratios** (leads per Google search, reviews screened per lead, Apify cost per lead) are the user's own when they have
  a run that searched Google (estimate.py measures it), because they depend on the trade and the area: in the live
  tests one search gave from 0.1 to 17 new leads. Without such a run the calculator uses TYPICAL, pooled from those
  tests, and says so. A dry run of 10 leads in the user's own area is the cheap way to replace them.
* **Prices** come from costs.PRICES (the services' own pages, with the date read). Both screeners are always priced,
  so the user sees what the other one would cost. Google charges less per
  search past 100,000 searches a month; the tiers are applied.
* **Times** come from the live tests' run records (seconds per step). They are rough: the services decide how fast
  they answer.

Nothing here spends anything or changes a setting. It prints numbers for the user to decide with.
"""
import math

from . import checks as checks_mod, costs, jev, screener

# Pooled from the live tests (seventeen runs that searched Google, ten trades in nine countries). Each value says
# what it was measured on, so a reader can weigh it.
TYPICAL = {
    "leads_per_search": 4.6,          # 571 new candidates from 125 searches; from 0.1 (strict rules, sparse area) to 17
    "reviews_per_lead": 1.2,          # reviews that pass the free filter: 144 for 122 new leads, Google's 5 reviews
    "matching_reviews_per_place": 0.3,  # Apify review search: matching reviews returned per place, per keyword
    "google_ads_usd_per_lead": 0.0004,  # 15 runs, about $0.004 a run of 10 rows
    "facebook_ads_usd_per_lead": 0.0002,  # 13 runs, about $0.002 a run of 10 rows
    "searches_per_square": 2.6,       # 125 searches over 49 map squares (busy squares split into smaller ones)
}
SECONDS = {
    "per_search": 1.5,                # the sweep: 1.3 to 1.8 seconds per Google search in the live tests
    "per_site_one_reader": 12.6,      # 2.1 seconds per site with 6 readers, over 360 sites (slow sites included)
    "per_apify_review_batch": 300,    # one wave of keyword searches: 200 to 330 seconds in the live tests
    "per_ads_batch": 60,              # one ad check of up to 200 rows: 18 to 85 seconds per check in the live tests
}
REVIEWS_PER_LEAD_WITH_APIFY = 3.1     # the same when Apify searches all reviews: 345 for 113 new leads
APIFY_REVIEW_START_USD = 0.002        # the review actor's price per run, as Apify billed it
APIFY_REVIEW_USD = 0.00035            # and per review returned (155 reviews billed in the live tests)
PLACES_PER_BATCH = 200                # reviews.PLACES_PER_APIFY_RUN and signals.ADS_ROWS_PER_RUN
GEMINI_FREE_PER_DAY = 500             # Flash-Lite's free daily requests when the screener was built
GEMINI_TOKENS_PER_REVIEW = (225, 32)  # input, output: 207 real reviews in 8 languages, 23 December 2026
JEV_USD_PER_REVIEW = 0.000042         # the same reviews: 982 tokens each, at the price from 1 January 2027 (costs.PRICES)
JEV_SECONDS_PER_REVIEW = 0.6          # one request, on the same day
# The AI checks (checks.py): dollars for one lead at the price from 1 January 2027, measured on 528 real businesses on
# 23 December 2026. Each is what one question costs times how often it is asked: a place left out needs a second one, and
# only a third of the websites and two thirds of the emails need asking about.
CHECK_USD_PER_LEAD = {"business": 0.000026, "category": 0.00002, "website": 0.000011, "email": 0.000025}
OWN_CHECK_USD_PER_LEAD = 0.00004      # a check of the user's own that reads the start of the website; the listing costs less
CHECK_SECONDS_PER_LEAD = 0.6          # one question each, asked side by side like the reviews
SCHEDULE_HOURS = 12                   # the Windows task stops a run after this long (schedule.py)
MAX_WORKERS = 32                      # settings.problems() allows 1 to 32 website readers


def dollars(n):
    """An amount in words. Jev costs less than a cent at small volumes, and "$0.00" would read as free."""
    return "nothing" if not n else "under $0.01" if n < 0.005 else "about $%s" % format(n, ",.2f")


def gemini_calls(reviews):
    return int(math.ceil(reviews / float(screener.BATCH)))


def gemini_usd(reviews):
    """What Google charges for so many reviews on a paid key."""
    (tin, tout), (pin, pout) = GEMINI_TOKENS_PER_REVIEW, costs.PRICES["gemini_paid_per_million"]
    return reviews * (tin * pin + tout * pout) / 1e6


def screening(reviews_per_day, days_per_month):
    """Both screeners for the same reviews: {"gemini_calls", "gemini_paid", "gemini_usd", "jev_usd"}, dollars a month.
    Gemini is free up to a number of requests a day. Past it the key needs billing, and then every request is paid."""
    calls = gemini_calls(reviews_per_day)
    paid = calls > GEMINI_FREE_PER_DAY
    return {"gemini_calls": calls, "gemini_paid": paid,
            "gemini_usd": round(gemini_usd(reviews_per_day) * days_per_month, 2) if paid else 0.0,
            "jev_usd": round(reviews_per_day * days_per_month * JEV_USD_PER_REVIEW, 4)}


def checks_usd(settings):
    """What the AI checks that are on cost for one lead."""
    own = {c["name"] for c in checks_mod.own_checks(settings)}
    return sum(OWN_CHECK_USD_PER_LEAD if n in own else CHECK_USD_PER_LEAD[n] for n in checks_mod.switched_on(settings))


def plan(leads_per_day, days_per_month=30, ratios=None, s=None, squares_open=None):
    """Everything N leads a day needs, as a dict. `ratios` = measured ones (estimate.py), else TYPICAL; `s` = the
    settings, for which checks are on (None: the review signal from Google's own reviews, nothing paid);
    `squares_open` = map squares not searched yet in the user's areas, to say how many days they last."""
    r = dict(TYPICAL)
    if (((s or {}).get("signals") or {}).get("review_complaints") or {}).get("source") in ("apify", "both"):
        r["reviews_per_lead"] = REVIEWS_PER_LEAD_WITH_APIFY
    r.update({k: v for k, v in (ratios or {}).items() if v})
    n = max(1, int(leads_per_day))
    month = n * days_per_month
    sig = (s or {}).get("signals") or {}
    rev = sig.get("review_complaints") or {"on": True, "source": "google"}
    ads = sig.get("ads") or {}
    hiring = sig.get("hiring") or {}
    budgets = (s or {}).get("budgets") or {}

    searches_day = int(math.ceil(n / float(r["leads_per_search"])))
    searches_month = searches_day * days_per_month
    google_month = costs.places_cost_beyond_free("atmosphere", searches_month)

    reviews_day = int(math.ceil(n * r["reviews_per_lead"])) if rev.get("on") else 0
    both, by_jev = screening(reviews_day, days_per_month), rev.get("screener") == "jev"
    ai_day, ai_paid = (reviews_day, False) if by_jev else (both["gemini_calls"], both["gemini_paid"])
    ai_month = both["jev_usd"] if by_jev else both["gemini_usd"]
    per_minute = 13 if not ai_paid else max(13, int(math.ceil(ai_day / 30.0)))   # paid: done in about 30 minutes

    checks_on = checks_mod.switched_on(s) if s and s.get("checks") else []
    checks_month = round(checks_usd(s) * month, 4) if checks_on else 0.0

    batches = int(math.ceil(n / float(PLACES_PER_BATCH)))
    apify = {}
    if rev.get("on") and rev.get("source") == "apify":
        k = max(1, len(rev.get("keywords") or ["x"]))
        per_lead = k * (APIFY_REVIEW_START_USD / PLACES_PER_BATCH
                        + r["matching_reviews_per_place"] * APIFY_REVIEW_USD)
        apify["reviews"] = round(per_lead * month, 2)
    if ads.get("on") and ads.get("google"):
        apify["google_ads"] = round(r["google_ads_usd_per_lead"] * month, 2)
    if ads.get("on") and ads.get("facebook"):
        apify["facebook_ads"] = round(r["facebook_ads_usd_per_lead"] * month, 2)
    if hiring.get("on") and hiring.get("job_titles"):
        from . import apify as apify_mod
        every = max(1, int(hiring.get("every_days") or 7))
        apify["job_search"] = round(len(hiring["job_titles"]) * apify_mod.indeed_max_charge(
            int(hiring.get("max_jobs_per_title") or 50)) * 30.4 / every, 2)
    apify_month = round(sum(apify.values()), 2)

    workers = min(MAX_WORKERS, max(6, int(math.ceil(n * SECONDS["per_site_one_reader"] / 7200.0))))
    t = {
        "searching_google": searches_day * SECONDS["per_search"],
        "reading_websites": n * SECONDS["per_site_one_reader"] / workers,
        # Each request waits for its answer as well as its turn (screener.minutes_for): counting only the gap
        # between requests made a 10,000-lead day's AI step look four times shorter than it is.
        "ai_screening": (reviews_day * JEV_SECONDS_PER_REVIEW / jev.WORKERS if by_jev
                         else screener.minutes_for(ai_day, per_minute) * 60.0),
        "ai_checks": n * len(checks_on) * CHECK_SECONDS_PER_LEAD / jev.WORKERS,
        "apify_reviews": batches * SECONDS["per_apify_review_batch"] if "reviews" in apify else 0,
        "apify_ad_checks": batches * SECONDS["per_ads_batch"] * sum(1 for x in ("google_ads", "facebook_ads")
                                                                     if x in apify),
    }
    hours = sum(t.values()) / 3600.0

    # The suggested stops leave room for a busier day than average. WHY the free line: when the estimate says $0,
    # the stops must not allow spending either; a user who agreed to "$0.00 a month" was otherwise given a monthly
    # stop of 1,064 searches, 64 of them paid. Past the free line the room stays, and text() says what it can cost.
    free_google = costs.PRICES["places"]["atmosphere"][0]
    google_stop = int(searches_month * 1.1)
    if searches_month <= free_google:
        google_stop = min(google_stop, free_google)
    google_stop = max(int((budgets.get("places_monthly") or {}).get("atmosphere") or 0), google_stop)
    change = {
        "leads.per_run": n,
        "budgets.places_per_run": max(int(budgets.get("places_per_run") or 0), int(searches_day * 1.25) + 10),
        "budgets.places_monthly.atmosphere": google_stop,
        "speed.website_workers": workers,
    }
    if checks_on or (ai_day and by_jev):           # one budget for everything Jev is asked
        change["budgets.jev_monthly_usd"] = float(math.ceil((checks_month + (ai_month if by_jev else 0)) * 1.2))
    if ai_day and not by_jev:
        change["budgets.gemini_daily_calls"] = (int(ai_day * 1.2) + 5 if ai_paid
                                                else min(int(ai_day * 1.2) + 5, GEMINI_FREE_PER_DAY))
        change["budgets.gemini_per_minute"] = per_minute
    if apify_month:
        change["budgets.apify_monthly_usd"] = round(apify_month * 1.2 + 1, 2)
    return {
        "leads_per_day": n, "days_per_month": days_per_month, "leads_per_month": month,
        "ratios_measured": bool(ratios and any(ratios.values())), "leads_per_search": r["leads_per_search"],
        "google_searches_per_day": searches_day, "google_searches_per_month": searches_month,
        "google_free_per_month": costs.PRICES["places"]["atmosphere"][0],
        "google_usd_per_month": google_month,
        "google_stop_per_month": google_stop,
        "google_most_usd_per_month": costs.places_cost_beyond_free("atmosphere", google_stop),
        "ai_screener": "jev" if by_jev else "gemini", "reviews_per_day": reviews_day,
        "ai_calls_per_day": ai_day, "ai_needs_paid_key": ai_paid, "ai_usd_per_month": ai_month,
        "gemini_usd_per_month": both["gemini_usd"], "jev_usd_per_month": both["jev_usd"],
        "checks_on": len(checks_on), "checks_usd_per_month": checks_month,
        "apify_usd_per_month": apify, "apify_total_usd_per_month": apify_month,
        "total_usd_per_month": round(google_month + ai_month + checks_month + apify_month, 2),
        "usd_per_lead": round((google_month + ai_month + checks_month + apify_month) / month, 4),
        "hours_per_day": round(hours, 1), "seconds_by_step": {k: int(v) for k, v in t.items()},
        "fits_schedule": hours <= SCHEDULE_HOURS * 0.8,
        "settings_to_change": change,
        "squares_open": squares_open,
        "area_days_left": (int(squares_open * r["searches_per_square"] / searches_day)
                           if squares_open is not None else None),
    }


def text(p):
    src = ("your own last run" if p["ratios_measured"] else
           "typical numbers from Leadvark's tests (a dry run in your own area makes them yours)")
    lines = ["%s leads a day, %d days a month = %s leads a month. Ratios from %s: about %s leads per Google search."
             % (format(p["leads_per_day"], ","), p["days_per_month"], format(p["leads_per_month"], ","), src,
                p["leads_per_search"]),
             "",
             "Google Places: about %s searches a day, %s a month (the first %s a month are free): $%s a month."
             % (format(p["google_searches_per_day"], ","), format(p["google_searches_per_month"], ","),
                format(p["google_free_per_month"], ","), format(p["google_usd_per_month"], ",.2f"))]
    note = costs.cloud_limit_note(p["settings_to_change"]["budgets.places_per_run"])
    if note:
        lines.append("  " + note)
    if p["google_most_usd_per_month"] > p["google_usd_per_month"]:
        lines.append("  The monthly stop below leaves room for busier days: up to %s searches, so at most $%s a month."
                     % (format(p["google_stop_per_month"], ","), format(p["google_most_usd_per_month"], ",.2f")))
    if p["reviews_per_day"]:
        reviews = format(p["reviews_per_day"], ",")
        gem, jev_usd = dollars(p["gemini_usd_per_month"]), dollars(p["jev_usd_per_month"])
        if p["ai_screener"] == "jev":
            lines.append("AI screener (Jev): about %s reviews a day: %s a month. Gemini would cost %s."
                         % (reviews, jev_usd, gem))
        elif p["ai_needs_paid_key"]:
            lines.append("AI screener (Gemini): about %s reviews in %s calls a day, more than the free %d calls. It "
                         "needs billing turned on for your Gemini key: %s a month. Jev would cost %s."
                         % (reviews, format(p["ai_calls_per_day"], ","), GEMINI_FREE_PER_DAY, gem, jev_usd))
        else:
            lines.append("AI screener (Gemini): about %s reviews in %s calls a day, inside the free %d calls a day: "
                         "$0. Jev would cost %s." % (reviews, format(p["ai_calls_per_day"], ","),
                                                            GEMINI_FREE_PER_DAY, jev_usd))
    if p["checks_on"]:
        lines.append("AI checks (Jev): the %d you switched on cost %s a month." % (
            p["checks_on"], dollars(p["checks_usd_per_month"])))
    if p["apify_usd_per_month"]:
        parts = ", ".join("%s $%s" % (k.replace("_", " "), format(v, ",.2f"))
                          for k, v in p["apify_usd_per_month"].items())
        lines.append("Apify (the optional paid checks you turned on): about $%s a month (%s). Apify's free plan "
                     "gives $%.2f a month." % (format(p["apify_total_usd_per_month"], ",.2f"), parts,
                                               costs.PRICES["apify_free_monthly_usd"]))
    else:
        lines.append("Apify: not used ($0).")
    lines += ["",
              "Total: about $%s a month, $%s per lead." % (format(p["total_usd_per_month"], ",.2f"),
                                                           format(p["usd_per_lead"], ".4f")),
              "Each day's run takes about %s hours (Google %d min, websites %d min, AI %d min, Apify %d min)."
              % (p["hours_per_day"], p["seconds_by_step"]["searching_google"] // 60,
                 p["seconds_by_step"]["reading_websites"] // 60,
                 (p["seconds_by_step"]["ai_screening"] + p["seconds_by_step"]["ai_checks"]) // 60,
                 (p["seconds_by_step"]["apify_reviews"] + p["seconds_by_step"]["apify_ad_checks"]) // 60)]
    if not p["fits_schedule"]:
        lines.append("  That is close to the %d hours the daily task allows: split it over two scheduled times, or "
                     "turn off a slow optional check." % SCHEDULE_HOURS)
    if p.get("squares_open") == 0:
        lines.append("Your areas: every map square has been searched. Add areas or categories for new leads.")
    elif p.get("area_days_left") is not None:
        lines.append("Your areas: %s map squares not searched yet, enough for about %d run days at this pace. A big "
                     "daily volume needs big areas: add areas or categories before they run out (the run report "
                     "says how many are left)." % (format(p["squares_open"], ","), p["area_days_left"]))
    lines += ["", "Settings to change in settings.json (Claude Code does it after your yes):"]
    lines += ["  %s: %s" % (k, v) for k, v in p["settings_to_change"].items()]
    lines += ["", "Prices: %s. Rough by nature: the trade, the area and the services' speed change every number."
              % costs.PRICES["_source"]]
    return "\n".join(lines)


def table(ratios=None, s=None, sizes=(50, 140, 500, 1000, 2500, 5000, 10000), days_per_month=30):
    """A Markdown table of plan() for several daily volumes (the README's)."""
    rows = ["| Leads a day | Google searches a month | Google | AI screener: Gemini | or Jev | Total a month | "
            "Per lead | Hours a day |", "|---|---|---|---|---|---|---|---|"]
    for n in sizes:
        p = plan(n, days_per_month, ratios, s)
        rows.append("| %s | %s | $%s | %s | $%s | $%s | $%s | %s |" % (
            format(n, ","), format(p["google_searches_per_month"], ","), format(p["google_usd_per_month"], ",.0f"),
            ("$%s" % format(p["gemini_usd_per_month"], ",.0f")) if p["gemini_usd_per_month"] else "free",
            format(p["jev_usd_per_month"], ",.2f"),
            format(p["total_usd_per_month"], ",.0f"), format(p["usd_per_lead"], ".3f"), p["hours_per_day"]))
    return "\n".join(rows)
