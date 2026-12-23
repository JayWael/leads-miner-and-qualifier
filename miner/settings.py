"""The user's answers from onboarding, read from settings.json, with safe defaults and a plain-English check.

WHY THE DEFAULTS LOOK THE WAY THEY DO
-------------------------------------
* **Spending defaults are zero.** `apify_monthly_usd` and `jev_monthly_usd` are 0 (off) and the Google budget stops inside the
  free allowance. A user has to say a number out loud in onboarding before anything can cost money.
* **Google's searches are budgeted per price type** (Google calls them SKUs). A search that asks for reviews is
  billed as "Text Search Enterprise + Atmosphere"; one without reviews as "Text Search Enterprise". Each type has
  its own 1,000 free requests a month (Google's pricing page, read 2026-12-16). So reviews ride along for free,
  and a user who needs more searches can switch on the second type. It is off by default (`enterprise: 0`):
  Google pools free usage across every project on one billing account, so a user who already uses that type
  elsewhere would pay for it here.
* **Nothing about any one trade is built in.** Categories, words to skip, review keywords and the review
  question all come from the user. `settings.example.json` shows one made-up business.
"""
import copy
import json
import os

from . import apify, checks as checks_mod, common

DEFAULTS = {
    "version": 1,
    "onboarding_complete": False,     # set to true at the end of onboarding (stage 10); CLAUDE.md checks it
    # `buyers` is the ideal customer in the user's own words, `not_buyers` who is not one (docs/IDEAL-CUSTOMER.md).
    "offer": {"what": "", "buyers": "", "not_buyers": "", "problem": ""},
    "area": {
        "country_codes": [],          # ISO codes, e.g. ["GB"]. A place outside them is never a lead.
        "language": "en",             # the language Google answers in, and the reviews' main language
        # [{"name": "Manchester, UK"}] or [{"name": "...", "center": [lat, lng], "radius_km": 5}]
        "areas": [],
    },
    "categories": [],                 # [{"label": "Restaurant", "included_type": "restaurant", "query": "restaurant"}]
    "leads": {
        "per_run": 20,
        "min_reviews": 5,             # a place with fewer is skipped: often new, closed or not a real business
        "max_reviews": 0,             # 0 = no limit. Very big numbers are often chains or tourist spots.
        "require_phone": True,
        "require_website": False,
        "skip_name_words": [],        # lower-case words or phrases; a name containing one is skipped
        "skip_types": [],             # Google place types to skip, e.g. "fast_food_restaurant"
        "chain_min_places": 3,        # the same name at this many places = a chain, skipped (0 = off)
        "skip_open_24_7": False,
        "include_service_area": True, # businesses with no shop address that visit customers
    },
    "signals": {
        "review_complaints": {
            "on": True,
            "source": "google",       # google (5 free reviews per place) | apify (keyword search) | both
            "problem": "",            # one plain sentence: the problem the user's offer fixes
            "keywords": [],           # words in the reviews' language that hint at that problem
            "stars": [1, 2, 3, 4],
            "levels": {},             # filled from DEFAULT_LEVELS when empty
            "count_levels": ["clear"],
            "screener": "gemini",     # gemini (free inside a daily limit) | jev (paid, a tiny amount per review)
            "apify_per_place": 10,
        },
        "website": {"on": True, "no_website_is_signal": False, "checks": []},
        "hours": {"on": False, "min_closed_hours": 100},
        "rating": {"on": False, "min": 0.0, "max": 5.0},
        "ads": {"on": False, "google": True, "facebook": True},
        "hiring": {"on": False, "job_titles": [], "location": "", "every_days": 7, "max_jobs_per_title": 50},
    },
    # Questions Jev answers about each business (checks.py), off until the user says yes: they need an OpenRouter key and
    # a Jev budget.
    "checks": {
        "business": False,            # is it the kind of business the user wants, or a big chain, a public body, another kind?
        "category": False,            # which of the user's categories is it really?
        "website": False,             # is the listed website its own?
        "email": False,               # is the email found its own?
        "own": [],                    # the user's own checks, added by their agent (docs/IDEAL-CUSTOMER.md)
    },
    "budgets": {
        "places_monthly": {"atmosphere": 950, "enterprise": 0, "pro": 4500},
        "places_per_run": 120,
        "apify_monthly_usd": 0.0,
        "jev_monthly_usd": 0.0,       # for the screener "jev" and the AI checks; 0 like Apify's: nothing paid before a yes
        "gemini_daily_calls": 300,
        # Requests a minute to Gemini. 13 stays under the free tier's 15; a key on a paid Google plan allows far
        # more (its limits page says how many), and above 60 the screener sends several batches at once.
        "gemini_per_minute": 13,
    },
    # How many business websites are read at the same time. Each site waits mostly on the network, so more
    # readers finish sooner; 6 suits a few hundred leads a day, 16 to 24 suits thousands (the calculator says).
    "speed": {"website_workers": 6},
    "output": {"kind": "excel", "daily_email": False, "email_to": ""},
    "schedule": {"days": ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"], "time": "09:00"},
}

# The largest run the miner is built and tested for (tools/load_test.py runs it offline). Above it, one run would
# outlast a working day; run it twice a day instead.
MAX_PER_RUN = 10000

# The review question. One plain sentence per answer, each ending with a "Not when..." clause naming the answer
# it is confused with: of the wordings tried on reviews sorted beforehand, this shape agreed with the labels most
# often. Onboarding rewrites these for the user's
# problem and checks them on real reviews before the first run.
DEFAULT_LEVELS = {
    "clear": "The reviewer says plainly that {problem} happened to them or that they saw it themselves. "
             "Not when they only say it did NOT happen, or praise the business about it.",
    "hint": "The reviewer hints at {problem} but does not say it plainly, or says it happened to someone else. "
            "Not when the review is mainly about something else and only uses a similar word.",
    "no": "The review is not about {problem}. "
          "Not when the reviewer describes {problem} even in passing: then it is clear or hint.",
}


def path():
    return os.path.join(common.home(), "settings.json")


def exists():
    return os.path.exists(path())


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(raw=None):
    """The settings with every default filled in. `raw` lets tests pass a dict instead of a file."""
    if raw is None:
        try:
            raw = common.load_json(path(), {})
        except ValueError as exc:
            # The user (or Claude Code) edits this file by hand: a missing comma must read as one plain sentence.
            raise SystemExit("settings.json could not be read: %s. Fix that spot (or ask Claude Code to) and run "
                             "again." % exc) from exc
    s = _merge(DEFAULTS, raw)
    rc = s["signals"]["review_complaints"]
    if not rc.get("levels"):
        rc["levels"] = {k: v.replace("{problem}", rc.get("problem") or "the problem")
                        for k, v in DEFAULT_LEVELS.items()}
    s["area"]["country_codes"] = [c.upper() for c in s["area"].get("country_codes") or []]
    s["leads"]["skip_name_words"] = [w.lower() for w in s["leads"].get("skip_name_words") or []]
    return s


def uses_jev(s):
    """Does anything in these settings ask Jev (and so need the OpenRouter key)?"""
    return s["signals"]["review_complaints"]["screener"] == "jev" or bool(checks_mod.switched_on(s))


def _is_text(v):
    return isinstance(v, str) and bool(v.strip())


def problems(s):
    """Plain-English list of what is missing or wrong. Empty list = ready."""
    out = []
    if not s["area"]["country_codes"]:
        out.append("area.country_codes is empty: name the country (for example GB) so places abroad are skipped")
    if not s["area"]["areas"]:
        out.append("area.areas is empty: name at least one city, region or circle to search")
    for a in s["area"]["areas"]:
        if not a.get("name"):
            out.append("every entry in area.areas needs a name")
        if "center" in a and not a.get("radius_km"):
            out.append("area %r has a center but no radius_km" % a.get("name"))
    if not s["categories"]:
        out.append("categories is empty: name at least one kind of business")
    for c in s["categories"]:
        if not (c.get("query") or c.get("included_type")):
            out.append("category %r needs a query or an included_type" % c.get("label"))
    rc = s["signals"]["review_complaints"]
    if rc["on"]:
        if not rc["problem"]:
            out.append("signals.review_complaints.problem is empty: one sentence on the problem your offer fixes")
        if rc["source"] not in ("google", "apify", "both"):
            out.append("signals.review_complaints.source must be google, apify or both")
        if rc["screener"] not in ("gemini", "jev"):
            out.append("signals.review_complaints.screener must be gemini or jev")
        if rc["screener"] == "jev" and float(s["budgets"]["jev_monthly_usd"] or 0) <= 0:
            out.append("the AI screener Jev is paid: set budgets.jev_monthly_usd to the most it may cost a month "
                       "(or signals.review_complaints.screener to gemini)")
        if rc["source"] in ("apify", "both") and not rc["keywords"]:
            out.append("the Apify review search needs signals.review_complaints.keywords")
        bad = [lv for lv in rc["count_levels"] if lv not in rc["levels"]]
        if bad:
            out.append("count_levels names levels that do not exist: %s" % ", ".join(bad))
    for chk in s["signals"]["website"].get("checks") or []:
        lists = [chk[k] for k in ("has", "lacks") if chk.get(k)] if isinstance(chk, dict) else []
        if not lists or not _is_text(chk.get("label")) or not all(
                isinstance(words, list) and all(_is_text(w) for w in words) for words in lists):
            out.append("every entry in signals.website.checks needs a label and a list of words in has or lacks, "
                       "each in quotes (found %s)" % json.dumps(chk, ensure_ascii=False)[:80])
    if s["signals"]["hiring"]["on"] and not s["signals"]["hiring"]["job_titles"]:
        out.append("signals.hiring is on but job_titles is empty")
    if s["signals"]["hiring"]["on"] and s["area"]["country_codes"] and not apify.indeed_country(
            s["area"]["country_codes"][0]):
        out.append("signals.hiring is on, but the job board tool does not cover country %s: turn hiring off"
                   % s["area"]["country_codes"][0])
    out.extend(checks_mod.problems(s))
    if s["output"]["kind"] not in ("sheet", "excel", "csv"):
        out.append("output.kind must be sheet, excel or csv")
    if s["output"]["daily_email"] and s["output"]["kind"] != "sheet":
        out.append("the daily email is sent by the Google Sheet's script, so it needs output.kind = sheet")
    if not 1 <= int(s["leads"]["per_run"]) <= MAX_PER_RUN:
        out.append("leads.per_run must be from 1 to %d" % MAX_PER_RUN)
    if not 1 <= int(s["speed"]["website_workers"]) <= 32:
        out.append("speed.website_workers must be from 1 to 32")
    if not 1 <= float(s["budgets"]["gemini_per_minute"]) <= 10000:
        out.append("budgets.gemini_per_minute must be from 1 to 10000")
    return out
