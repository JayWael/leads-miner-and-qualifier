"""Apify: optional paid helpers (review keyword search, ad libraries, job boards), always under a spending cap.

WHY APIFY, AND WHY IT IS OPTIONAL
---------------------------------
Google's API gives up to 5 reviews per place, picked by Google. To find the reviews that mention the user's problem
among hundreds, Leadvark can use an Apify actor that searches a place's reviews by keyword. Ads and job posts
have no free official source either. Apify's free plan gives $5 of usage a month, enough for a small daily run
(`python -m leadvark estimate` measures it). But it is a second account, so it stays optional.

HOW SPENDING IS CAPPED (three locks)
------------------------------------
1. The user's own monthly cap (`budgets.apify_monthly_usd`, default 0 = off). A run starts only when this month's
   spend plus the run's charge limit fits under it (costs.apify_room).
2. Every run is started with `maxTotalChargeUsd`, so Apify itself stops the actor at that amount.
3. What Apify says is left on the account (`/users/me/limits`) is checked first; a run never starts on an empty
   account.
Every run's real cost, as Apify reports it on the finished run, is added to the month's ledger. That is what the
onboarding estimate is built from: measured, not guessed.

A FAILED RUN IS NEVER "NOTHING FOUND"
-------------------------------------
A refused token or a failed run can come back as an empty result, which would read as "checked, no complaints"
when nothing was checked. So a run that did not succeed raises, and its cells stay blank.
"""
import time
import urllib.parse

from . import common, costs

API = "https://api.apify.com/v2"

REVIEWS_ACTOR = "web_wanderer~google-reviews-scraper"
GOOGLE_ADS_ACTOR = "silva95gustavo~google-ads-scraper"
FACEBOOK_ADS_ACTOR = "curious_coder~facebook-ads-library-scraper"
INDEED_ACTOR = "valig~indeed-jobs-scraper"

# The job-search tool names countries its own way: the United Kingdom is "uk", not Google's "gb". Sent "gb",
# every UK job search is refused (HTTP 400) and the Hiring cells stay blank.
# The tool's whole list, read from its input schema on 2026-12-16:
INDEED_COUNTRIES = frozenset(
    "ar au at bh be br ca cl cn co cr cz dk ec eg fi fr de gr hk hu in id ie il it jp kw lu my mx ma nl nz ng no om "
    "pk pa pe ph pl pt qa ro sa sg za kr es se ch tw th tr ua ae uk us uy ve vn".split())
INDEED_ALIASES = {"gb": "uk"}


def indeed_max_charge(jobs_per_title):
    """The most one job search (one title) may charge: the cap passed to Apify, and the estimate when unmeasured."""
    return 0.01 + 0.0003 * jobs_per_title


def indeed_country(code):
    """The job-search tool's name for a two-letter country code, or '' when the tool does not cover it."""
    c = (code or "").strip().lower()
    c = INDEED_ALIASES.get(c, c)
    return c if c in INDEED_COUNTRIES else ""


# A run in any other state may still be charging, so the cost Apify shows for it is not its bill yet.
ENDED = ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")


class ApifyError(RuntimeError):
    pass


def read(parse, *args):
    """parse(*args), for the functions that read a tool's results: whatever goes wrong inside raises ApifyError.

    WHY: these tools are other people's programs and change what they send. run() below turns an odd answer from
    Apify into ApifyError; the records inside are read later, by the caller, and there one odd field would crash
    the whole run after everything was paid for, again at every retry."""
    try:
        return parse(*args)
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        raise ApifyError("the tool's results could not be read (%s)" % type(exc).__name__) from exc


def _auth(token):
    return {"Authorization": "Bearer " + token}


def account_left(token):
    """Dollars left this month on the user's Apify plan, or None when Apify did not say."""
    try:
        d = common.object_in(common.http_json(API + "/users/me/limits", headers=_auth(token), retries=2), "data")
    except common.HttpError:
        return None
    used = common.number_in(common.object_in(d, "current"), "monthlyUsageUsd")
    cap = common.number_in(common.object_in(d, "limits"), "maxMonthlyUsageUsd")
    return None if used is None or cap is None else round(cap - used, 4)


def check_token(token):
    """(ok, message) without spending anything."""
    try:
        d = common.http_json(API + "/users/me", headers=_auth(token), retries=2).get("data")
        plan = d.get("plan") if isinstance(d, dict) else None
        return True, "the token works (%s)" % ((plan.get("id") if isinstance(plan, dict) else "") or "unknown plan")
    except common.HttpError as exc:
        return False, "Apify refused the token (HTTP %s)" % exc.code


def _fresher(run, answer):
    """The run's newer state from a status answer, or the state we had when the answer holds none we can read."""
    got = answer.get("data") if isinstance(answer, dict) else None
    if isinstance(got, dict) and got.get("id"):
        got.setdefault("cap_usd", run.get("cap_usd"))
        return got
    return run


class Apify:
    def __init__(self, token, budgets):
        self.token = token
        self.budgets = budgets
        self.runs = []                            # what each run cost, for the run record and the estimate

    def can_spend(self, usd):
        room = costs.apify_room(self.budgets)
        if not self.token:
            return False, "no Apify key (apify-key.txt)"
        if room < usd:
            return False, ("your Apify cap for this month leaves $%.2f, and this check may cost up to $%.2f"
                           % (room, usd))
        left = account_left(self.token)
        if left is not None and left < usd:
            return False, "your Apify account has $%.2f left this month" % left
        return True, ""

    def start(self, actor, actor_input, max_charge_usd, timeout_s=1200):
        q = "maxTotalChargeUsd=%.4f&timeout=%d" % (max_charge_usd, timeout_s)
        # once_only: after a timeout Apify may have started the run anyway, and a second start would be a second
        # paid run that nothing records (common.http_json says when it is safe to send again).
        try:
            started = common.http_json("%s/acts/%s/runs?%s" % (API, actor, q), actor_input,
                                       headers=_auth(self.token), retries=2, once_only=True)
        except common.HttpError as exc:
            if exc.maybe_sent:
                self._count_at_cap(actor, max_charge_usd)
            raise
        run = started.get("data")
        if not isinstance(run, dict) or not run.get("id"):
            self._count_at_cap(actor, max_charge_usd)
            raise ApifyError("%s may have started, but its answer could not be read (counted at its cap, $%.2f)"
                             % (actor, max_charge_usd))
        run["cap_usd"] = max_charge_usd
        return run

    def _count_at_cap(self, actor, max_charge_usd):
        """A run that may have started without our knowing its id: its real cost cannot be read, so it is counted at
        the most it can cost (the maxTotalChargeUsd Apify enforces). WHY: the month's record must never fall below
        the bill, or the cap would let the next runs spend past it."""
        costs.add_apify(max_charge_usd)
        self.runs.append({"actor": actor, "run": None, "status": "UNKNOWN (counted at its cap)",
                          "usd": round(max_charge_usd, 4), "events": {}})

    def wait(self, run, timeout_s=1500):
        """Wait for the run to end. A run still going at the deadline is stopped (aborted), so it cannot keep
        charging after Leadvark has moved on, and its final cost is read so finish() records all of it."""
        deadline = time.time() + timeout_s
        while run.get("status") in ("READY", "RUNNING") and time.time() < deadline:
            time.sleep(8)
            try:
                run = _fresher(run, common.http_json("%s/actor-runs/%s" % (API, run["id"]),
                                                     headers=_auth(self.token), retries=3))
            except common.HttpError:
                continue                          # a network blip while waiting is not a failed run
        if run.get("status") in ("READY", "RUNNING"):
            try:
                common.http_json("%s/actor-runs/%s/abort" % (API, run["id"]), {}, headers=_auth(self.token),
                                 retries=3)
                # The cost is final only once the run has stopped (ABORTING can still add charges).
                for _ in range(10):
                    time.sleep(3)
                    run = _fresher(run, common.http_json("%s/actor-runs/%s" % (API, run["id"]),
                                                         headers=_auth(self.token), retries=3))
                    if run.get("status") in ENDED:
                        break
            except common.HttpError:
                pass                              # the run's own timeout (set at start) still ends it
        return run

    def finish(self, actor, run):
        """Record the cost; return the items, or raise when the run did not succeed.

        Counted at the run's cap (the most Apify lets it charge) when its cost cannot be read, or when the run has
        not ended as far as we know: Apify could not be reached, say, and it is still working and charging."""
        cap = float(run.get("cap_usd") or 0.0)
        usd = common.number_in(run, "usageTotalUsd", -1.0)
        if usd < 0:
            usd = cap
        if run.get("status") not in ENDED:
            usd = max(usd, cap)
        costs.add_apify(usd)
        self.runs.append({"actor": actor, "run": run.get("id"), "status": run.get("status"), "usd": round(usd, 4),
                          "events": run.get("chargedEventCounts") or {}})
        if run.get("status") != "SUCCEEDED":
            raise ApifyError("%s ended %s" % (actor, run.get("status")))
        if not isinstance(run.get("defaultDatasetId"), str):
            raise ApifyError("%s finished, but Apify did not say where its results are" % actor)
        return self.items(run["defaultDatasetId"])

    def items(self, dataset_id):
        out, offset = [], 0
        while True:
            url = "%s/datasets/%s/items?clean=true&format=json&offset=%d&limit=1000" % (
                API, urllib.parse.quote(dataset_id), offset)
            # expect=list: an error answer in place of the list raises, so paid results are never cut short silently.
            batch = common.http_json(url, headers=_auth(self.token), retries=3, expect=list)
            if not batch:
                break
            out.extend(it for it in batch if isinstance(it, dict))      # a result is a record; anything else is noise
            if len(batch) < 1000:
                break
            offset += 1000
        return out

    def run(self, actor, actor_input, max_charge_usd):
        ok, why = self.can_spend(max_charge_usd)
        if not ok:
            raise ApifyError(why)
        try:
            return self.finish(actor, self.wait(self.start(actor, actor_input, max_charge_usd)))
        except (ApifyError, common.HttpError):
            raise
        # The boundary rule (common.http_json): callers handle ApifyError and HttpError only, so an answer of an odd
        # shape costs this one check, never the run.
        except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            raise ApifyError("%s gave an answer that could not be read (%s)" % (actor, type(exc).__name__)) from exc

    def spent_this_run(self):
        return round(sum(r["usd"] for r in self.runs), 4)
