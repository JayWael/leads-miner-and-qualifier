"""Counting what every paid service is used for, and refusing to go past the user's budget.

WHY
---
The rule is "near-zero cost, inside the free tiers unless the user chooses otherwise", and the only way that holds
is code that counts every request and stops at a budget by itself. A promise in a README does not stop a bill.

* **Google Places**: every request is counted here by price type (SKU), per calendar month, before the answer is
  even read. Discovery stops at the user's monthly budget for that type. Google also lets a user cap requests per
  day in the Cloud console; onboarding sets that too, so a bug in this file still could not run up a bill.
* **Apify**: every actor run's real cost (Apify reports it on the run) is added to the month's spend. A run is
  only started when the month's spend plus the run's charge cap fits inside the user's monthly cap.
* **Gemini**: calls per day per model, so the free daily limit is visible and the estimate is measured.
* **Jev** (the paid AI screener, when the user chose it): the price each answer names is added to the month's spend.
  No request is sent that could go past the user's monthly budget (jev.py).

PRICES
------
`PRICES` is copied from Google's and Apify's own pages with the date read. They are used only to say what going
past the free allowance WOULD cost. They are never used to decide anything silently.
"""
import threading

from . import common

PRICES = {
    "_source": ("Google Maps Platform pricing, developers.google.com/maps/billing-and-pricing/pricing (read "
                "2026-12-18); Gemini API pricing, ai.google.dev/gemini-api/docs/pricing (read 2026-12-18); "
                "Jev, openrouter.ai/typesafe (read 2026-12-23)"),
    "places": {
        # SKU: (free requests a month, US$ per 1,000 requests after that, first price tier)
        "ids": (None, 0.0),           # Text Search Essentials (IDs Only): unlimited free
        "pro": (5000, 32.0),          # Text Search Pro: names, addresses, types, viewport
        "enterprise": (1000, 35.0),   # Text Search Enterprise: phone, website, rating, hours
        "atmosphere": (1000, 40.0),   # Text Search Enterprise + Atmosphere: all that plus up to 5 reviews
    },
    "apify_free_monthly_usd": 5.0,    # Apify's free plan credit (apify.com/pricing)
    # Gemini Flash-Lite with billing on, US$ per million tokens (input, output). Only used past the free daily limit.
    "gemini_paid_per_million": (0.30, 2.50),
    # Jev through OpenRouter, US$ per million input tokens; its answers are free. 0.021 until 31 December 2026: the
    # price after that is used, so the calculator does not promise less than it costs.
    "jev_per_million": 0.042,
    # What OpenRouter adds when credit is bought by card: a share, and at least this many dollars.
    "openrouter_fee": (0.055, 0.80),
}

# Google charges less per request as the month's count grows: (last request of the band, US$ per 1,000 in it). The
# first band starts after the free requests. Same page and date as PRICES.
PRICE_TIERS = {
    "pro": [(100000, 32.0), (500000, 25.6), (1000000, 19.2), (5000000, 9.6), (None, 2.4)],
    "enterprise": [(100000, 35.0), (500000, 28.0), (1000000, 21.0), (5000000, 10.5), (None, 2.63)],
    "atmosphere": [(100000, 40.0), (500000, 32.0), (1000000, 24.0), (5000000, 12.0), (None, 3.4)],
}

# The daily limit onboarding asks the user to set in Google Cloud (onboarding/google-places-key.md, step 6): a second
# lock that holds even if the miner had a bug. A plan whose own per-run budget is above it would be refused by Google
# part way through each day, and the run would stop as if Google were down, so calculator.text() and estimate.text()
# say when to raise it.
GOOGLE_CLOUD_DAILY_LIMIT = 150


def cloud_limit_note(searches_per_run):
    """The line that tells the user to raise Google Cloud's daily limit, or "" when the plan fits under it."""
    if searches_per_run <= GOOGLE_CLOUD_DAILY_LIMIT:
        return ""
    return ("Google Cloud: if you set its daily search limit in onboarding (%d), raise it to at least %d, or Google "
            "refuses the rest of each day's searches (onboarding/google-places-key.md, step 6)."
            % (GOOGLE_CLOUD_DAILY_LIMIT, searches_per_run))


def _path():
    return common.data_dir("costs.json")


DAMAGED = ("data\\costs.json, this month's record of paid searches and checks, is damaged, and so is its copy "
           "costs.json.bak. Without it the miner cannot keep you inside your budgets, so it spends nothing. Ask "
           "Claude Code to rebuild the file from your Google Cloud and Apify billing pages.")


class Damaged(RuntimeError):
    """Both copies of the spending record are unreadable (DAMAGED says what follows)."""


# Changes that could not be written yet (another program holds the file, the disk is full), per data folder. WHY NOT
# AN ERROR: the money is spent by then. Raising would lose the count, and a lost count lets the next request pass
# the cap. Kept here, they count at once (load) and are written with the next change; run.finish says so if they
# never could be.
_UNSAVED = {}


def _saved_ledger():
    """This month's ledger as saved. WHY TWO FILES: every change rewrites costs.json and then the copy costs.json.bak,
    so a power cut can spoil at most one of them. A missing file is a new install or a new month; a damaged one is
    never read as "nothing spent yet", because that would let the budgets through twice."""
    empty = {"version": 1, "places": {}, "apify": {}, "gemini": {}}
    try:
        return common.load_json(_path(), empty)
    except ValueError:
        pass
    try:
        ledger = common.load_json(_path() + ".bak", None)
    except ValueError:
        ledger = None
    if not isinstance(ledger, dict):
        raise Damaged(DAMAGED)
    return ledger


def load():
    """This month's ledger, with the changes that could not be saved yet."""
    with _LOCK:                                         # never between a save and the clearing of what it saved
        ledger = _saved_ledger()
        for change in _UNSAVED.get(_path(), ()):
            change(ledger)
    return ledger


# Every change is read-add-save. Two threads (the AI screener sends batches side by side) or two processes (a
# `try-category` during the daily run) doing it at the same moment would each read, add, and the second save
# would lose the first one's count, so the budgets would let through more than the user allows. Hence a thread
# lock and an operating-system file lock around each change.
_LOCK = threading.RLock()                               # _change calls load() while holding it


def save(ledger):
    common.save_json(_path(), ledger)
    try:
        common.save_json(_path() + ".bak", ledger)      # _saved_ledger() says why
    except OSError:
        pass                                            # the record itself is saved; the next change renews the copy


def _change(fn):
    """Apply one change to the record and save it, with any earlier change that could not be saved (_UNSAVED)."""
    with _LOCK:
        waiting = _UNSAVED.setdefault(_path(), [])
        waiting.append(fn)
        try:
            with common.file_lock(common.data_dir("costs.lock"), wait=60):
                save(load())
            waiting.clear()
        except OSError:
            pass


def unsaved():
    """True when spending of this run is still not in the record on disk, after one more try."""
    if _UNSAVED.get(_path()):
        _change(lambda ledger: None)
    return bool(_UNSAVED.get(_path()))


def month():
    """The month on Google's billing clock (common.billing_today says why)."""
    return common.billing_today().strftime("%Y-%m")


def day():
    return common.billing_today().isoformat()


# --- Google Places ---------------------------------------------------------------------------------------

def places_used(sku, ledger=None):
    ledger = ledger or load()
    return int(((ledger["places"].get(month()) or {}).get(sku)) or 0)


def add_places(sku, n=1):
    this_month = month()                                # now, not when a waiting change is saved

    def add(ledger):
        m = ledger["places"].setdefault(this_month, {})
        m[sku] = int(m.get(sku) or 0) + n
    _change(add)


def places_left(sku, budgets):
    """Requests of this type still inside the user's monthly budget (never negative). `ids` is unlimited."""
    if sku == "ids":
        return 10 ** 9
    cap = int((budgets.get("places_monthly") or {}).get(sku) or 0)
    return max(0, cap - places_used(sku))


def places_cost_beyond_free(sku, requests_in_month):
    """US$ for a month's requests of one price type after the free ones, band by band (PRICE_TIERS)."""
    free = PRICES["places"][sku][0]
    if free is None:
        return 0.0
    left, low, usd = max(0, requests_in_month - free), free, 0.0
    for upper, per_1000 in PRICE_TIERS[sku]:
        size = left if upper is None else max(0, min(left, upper - low))
        usd += size * per_1000 / 1000.0
        left -= size
        low = max(low, upper or low)
        if left <= 0:
            break
    return round(usd, 2)


# --- Apify -----------------------------------------------------------------------------------------------

def apify_spent(ledger=None):
    ledger = ledger or load()
    return round(float(ledger["apify"].get(month()) or 0.0), 4)


def add_apify(usd):
    this_month = month()

    def add(ledger):
        ledger["apify"][this_month] = round(float(ledger["apify"].get(this_month) or 0.0) + float(usd or 0.0), 4)
    _change(add)


def apify_room(budgets):
    """Dollars the user still allows Apify to spend this month."""
    return round(max(0.0, float(budgets.get("apify_monthly_usd") or 0.0) - apify_spent()), 4)


# --- Jev -------------------------------------------------------------------------------------------------

def _jev_month(ledger):
    return (ledger.get("jev") or {}).get(month()) or {}         # records from before version 0.4.0 have no "jev"


def jev_spent(ledger=None):
    """Dollars this month. One review costs about a thousandth of a cent, so nothing is rounded to cents here."""
    return float(_jev_month(ledger or load()).get("usd") or 0.0)


def jev_calls(ledger=None):
    return int(_jev_month(ledger or load()).get("calls") or 0)


def add_jev(usd):
    this_month = month()

    def add(ledger):
        m = ledger.setdefault("jev", {}).setdefault(this_month, {"usd": 0.0, "calls": 0})
        m["usd"], m["calls"] = round(float(m["usd"]) + float(usd), 9), int(m["calls"]) + 1
    _change(add)


# --- Gemini ----------------------------------------------------------------------------------------------

def gemini_calls_today(ledger=None):
    ledger = ledger or load()
    return sum((ledger["gemini"].get(day()) or {}).values())


def add_gemini(model, n=1):
    this_day = day()

    def add(ledger):
        d = ledger["gemini"].setdefault(this_day, {})
        d[model] = int(d.get(model) or 0) + n
    _change(add)
