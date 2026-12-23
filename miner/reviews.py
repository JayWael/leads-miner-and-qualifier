"""The review signal: does a business's own reviews show the problem the user's offer fixes?

WHY REVIEWS
-----------
A customer's review that names the problem is a public, specific reason to start a conversation: it is about that
business, it is free to read, and it is in the customer's own words. The miner puts the sentence that shows it next
to the lead.

WHERE THE REVIEWS COME FROM
---------------------------
* **google** (free, the default): the up-to-5 reviews Google already returned with the search (places.py explains
  why they cost nothing extra). Google picks them by "relevance", so this finds a problem only when it is in one of
  those five. A "0" here means "none of the 5 reviews Google showed".
* **apify** (paid, optional): an Apify actor searches EACH place's reviews for the user's keywords and star ratings.
  Both filters are needed: stars alone return the worst reviews (often about price), keywords alone return praise
  that uses the word. Together they are precise. One actor run per
  keyword covers every place at once; the runs are started together and waited on as a set.
* **both**: the two lists merged.

THEN THE AI SCREENS
-------------------
Reviews pass a free keyword and star filter first (the AI only sees reviews that might be about the problem), then
screener.py sorts each into the user's answers ("clear", "hint", "no") and points at the sentence that shows it.
The cell shows how many reviews were screened as `count_levels` (default: "clear" only) and the best one's sentence.

ONE ANSWER PER REVIEW
---------------------
Every answer is kept in the database (db.py, table `screened`), keyed by the review's text, the problem, the user's
answers and, with Jev, its version. The model
is not fully repeatable even at temperature 0: a borderline review can count in a dry run and not in the real run an
hour later, and asking again spends the free daily AI allowance again. The first answer
now sticks until the user changes the problem or the answers (that changes the key). Answers older than
SCREEN_CACHE_DAYS are dropped, so the file stays small.

BLANK IS NOT ZERO
-----------------
`Review Signal` blank = never checked (no reviews could be read, or the AI could not be asked). 0 = checked, none
found. A number = how many reviews show the problem. Mixing blank and 0 hides leads nobody looked at.
"""
import datetime as dt
import hashlib
import json
import os
import re
import time
import unicodedata

from . import apify as apify_mod
from . import common, db, jev, screener


SCREEN_CACHE_DAYS = 180


def screen_key(text, cfg):
    """The same review, problem and answers always give the same key. The review goes in as the sentences the AI
    picks its quote from, so when the way reviews are cut into sentences changes, the review is screened again
    rather than keeping a quote cut the old way."""
    parts = [cfg.get("problem"), cfg.get("levels"), screener.sentences(text)]
    if cfg.get("screener") == "jev":
        # Another screener, another answer: switching asks again. Gemini's key stays as it always was, so nobody's
        # saved answers are lost by an update.
        parts.append(jev.MODEL)
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:24]


def _fold(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def keyword_hit(text, keywords):
    if not keywords:
        return True
    t = _fold(text)
    return any(_fold(k) in t for k in keywords if k)


def star_ok(rating, stars):
    if not stars or rating in (None, ""):
        return True
    try:
        return int(round(float(rating))) in set(int(s) for s in stars)
    except (OverflowError, TypeError, ValueError):
        return True


def clean(text):
    text = re.sub(r"</?b>", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


# --- Apify keyword search -----------------------------------------------------------------------------------

def _cache_path(place_ids, cfg, language):
    key = json.dumps([sorted(place_ids), cfg["keywords"], cfg["stars"], cfg["apify_per_place"], language])
    return common.data_dir("apify_cache", hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:20] + ".json")


# Places per Apify review search. One search over thousands of places would outlast Apify's run time limit, and a
# run that fails loses everything it was paid for; in runs of this size a failure costs one batch, the rest stand.
PLACES_PER_APIFY_RUN = 200


def prune_cache(days=7):
    """Delete saved Apify answers older than `days`: they are only kept so a resumed run does not pay twice (3 days
    at most), and on a big daily run they would pile up by the dozen every day."""
    folder = common.data_dir("apify_cache")
    if not os.path.isdir(folder):
        return
    oldest = time.time() - days * 86400
    for entry in os.scandir(folder):
        if entry.is_file() and entry.stat().st_mtime < oldest:
            os.remove(entry.path)


def apify_reviews(place_ids, cfg, language, client, report):
    """{place_id: [review]}, searched PLACES_PER_APIFY_RUN places at a time. Places whose search failed are listed
    in report["apify_review_unread"], places whose search missed a keyword in report["apify_review_partial"]:
    apply() leaves those without a matching review blank (not checked), never "none found"."""
    ids = list(place_ids)
    by_place, unread, partial = {}, [], []
    report["apify_review_errors"] = []
    prune_cache()
    for i in range(0, len(ids), PLACES_PER_APIFY_RUN):
        chunk = ids[i:i + PLACES_PER_APIFY_RUN]
        sub = {}
        try:
            by_place.update(_apify_reviews_batch(chunk, cfg, language, client, sub))
        except (apify_mod.ApifyError, common.HttpError) as exc:
            unread.extend(chunk)
            report["apify_review_errors"].append(str(exc)[:300])
            continue
        if sub.get("apify_review_errors"):
            partial.extend(chunk)
            report["apify_review_errors"].extend(sub["apify_review_errors"])
        report.setdefault("warnings", []).extend(sub.get("warnings") or [])
        if sub.get("apify_reviews"):
            report["apify_reviews"] = sub["apify_reviews"]
    report["apify_review_unread"] = unread
    report["apify_review_partial"] = partial
    if ids and len(unread) == len(ids):
        raise apify_mod.ApifyError("; ".join(report["apify_review_errors"])[:300])
    if unread:
        report.setdefault("warnings", []).append(
            "Apify review search not run for %s (left blank): %s"
            % (common.count(len(unread), "place"), report["apify_review_errors"][0]))
    return by_place


def _apify_reviews_batch(place_ids, cfg, language, client, report):
    """{place_id: [review]} from one Apify run per keyword. Reviews already bought in the last 3 days are read
    back from data/apify_cache/ (a stopped run that is resumed must not pay again)."""
    if not place_ids:
        return {}
    path = _cache_path(place_ids, cfg, language)
    cached = common.load_json(path, None, damaged=None)           # a damaged copy is bought again (within the cap)
    if isinstance(cached, dict) and isinstance(cached.get("by_place"), dict) \
            and common.today().toordinal() - int(cached.get("day_ordinal") or 0) <= 3:
        report["apify_reviews"] = "read back from the cache (already paid for)"
        return cached["by_place"]
    per = int(cfg.get("apify_per_place") or 10)
    each = 0.003 + 0.0005 * per * len(place_ids)   # as Apify billed it in the miner's tests: about $0.002 a run + $0.0004 a review
    total = each * len(cfg["keywords"])
    ok, why = client.can_spend(total)
    if not ok:
        raise apify_mod.ApifyError(why)

    def payload(kw):
        # include_personal False: the reviewer's name and profile are not asked for (see sweep.to_record).
        p = {"place_ids": list(place_ids), "searchKeyword": kw, "limit": per, "include_personal": False,
             "lang": language or "en", "source": "google"}
        if cfg.get("stars"):
            p["filter_stars"] = [str(s) for s in cfg["stars"]]
        return p

    # Start every keyword pass, then wait for the set. Apify's free plan limits the memory of runs in flight: with
    # many passes started together, some are refused (HTTP 402) every time, and their words would never be
    # searched. A refused pass waits for a second wave, after the first wave has freed its memory.
    waiting, by_place, seen, errors = list(cfg["keywords"]), {}, set(), []
    for _wave in range(3):
        started, refused = [], []
        for kw in waiting:
            try:
                started.append((kw, client.start(apify_mod.REVIEWS_ACTOR, payload(kw), each)))
            except common.HttpError as exc:
                (refused if exc.code == 402 else errors).append(kw if exc.code == 402 else "%s: %s" % (kw, exc))
            except apify_mod.ApifyError as exc:   # an answer that could not be read (start counts it at its cap)
                errors.append("%s: %s" % (kw, exc))
        for kw, run in started:
            try:
                items = client.finish(apify_mod.REVIEWS_ACTOR, client.wait(run))
            except (apify_mod.ApifyError, common.HttpError) as exc:
                errors.append("%s: %s" % (kw, exc))
                continue
            for it in items:
                # Each field is taken only when it has the expected type (common.http_json's boundary rule): an odd
                # record is skipped, never a crash after the run was paid for.
                rid, pid, fid = (common.text_in(it, field) for field in ("review_id", "place_id", "fid"))
                if rid and rid in seen:
                    continue                      # one review can match two keywords
                seen.add(rid)
                pid = pid if pid in place_ids else fid
                text = clean(common.text_in(it, "content"))
                if pid in place_ids and text:
                    by_place.setdefault(pid, []).append({
                        "text": text, "rating": it.get("rating"),       # star_ok reads any kind
                        "when": common.text_in(it, "reviewed_at").strip(), "seen": common.text_in(it, "scraped_at")[:10],
                        "published": "", "source": "apify"})
        waiting = refused
        if not waiting:
            break
    if waiting:
        errors.append("refused in three waves (Apify plan memory or credit): %s" % ", ".join(waiting))
    report["apify_review_errors"] = errors
    if len(errors) == len(cfg["keywords"]):
        raise apify_mod.ApifyError("every keyword search failed: %s" % "; ".join(errors)[:300])
    if errors:
        # Some words were not searched, so "no matching review" is not known for any place: apply() leaves places
        # without a match blank, and nothing is cached, so the next run searches every word again.
        report.setdefault("warnings", []).append(
            "Apify review search incomplete (places without a match are left blank): %s" % "; ".join(errors)[:300])
        return by_place
    common.save_json(path, {"day_ordinal": common.today().toordinal(), "by_place": by_place})
    return by_place


# --- the signal -------------------------------------------------------------------------------------------

def when_text(rv):
    """Google's API gives an exact publish date; Apify only "N years ago" plus the day it read it (so the cell
    never pretends to know a date it does not)."""
    if rv.get("published"):
        return rv["published"]
    if rv.get("when"):
        return "%s (seen %s)" % (rv["when"], rv.get("seen") or common.today().isoformat())
    return ""


def quote_cell(rv, sentence, max_len=280):
    s = sentence or rv["text"]
    if len(s) > max_len:
        s = s[:max_len - 1].rstrip() + "…"
    when = when_text(rv)
    return '"%s" (Google review%s)' % (s, (", " + when) if when else "")


def apply(records, settings, screener, apify_client, report):
    """Fill rec["review_signal"] (int or None) and rec["review_quote"] for every record."""
    cfg = settings["signals"]["review_complaints"]
    out = {"places": len(records), "checked": 0, "with_signal": 0, "not_checked": 0, "reviews_screened": 0,
           "ai_calls": 0}
    report["review_signal"] = out
    if not cfg.get("on"):
        return
    source = cfg.get("source") or "google"
    lists = {r["place_id"]: [] for r in records}
    readable = {r["place_id"]: False for r in records}
    unsure = set()                                  # a keyword search that failed might have matched these
    if source in ("google", "both"):
        for r in records:
            for rv in r.get("google_reviews") or []:
                lists[r["place_id"]].append(dict(rv, source="google"))
            readable[r["place_id"]] = True        # Google's answer was read, even when it held no reviews
    if source in ("apify", "both"):
        try:
            got = apify_reviews([r["place_id"] for r in records], cfg, settings["area"].get("language"),
                                apify_client, report)
            for pid, rvs in got.items():
                lists[pid].extend(rvs)
            unread = set(report.get("apify_review_unread") or [])
            for pid in readable:
                readable[pid] = readable[pid] or pid not in unread
            unsure = unread | set(report.get("apify_review_partial") or [])
        except (apify_mod.ApifyError, common.HttpError) as exc:
            unsure = set(lists)
            report.setdefault("warnings", []).append("Apify review search not run: %s" % exc)
    # Free filter first: only reviews with a keyword and an allowed star rating go to the AI.
    to_screen = []
    for pid, rvs in lists.items():
        for i, rv in enumerate(rvs):
            if star_ok(rv.get("rating"), cfg.get("stars")) and keyword_hit(rv["text"], cfg.get("keywords")):
                rv["id"] = "%s#%d" % (pid, i)
                to_screen.append(rv)
    answers = {}
    if to_screen:
        keys = {rv["id"]: screen_key(rv["text"], cfg) for rv in to_screen}
        cache = db.screened_get(set(keys.values()))
        answers = {i: {"answer": cache[k]["answer"], "quote": cache[k]["quote"]} for i, k in keys.items()
                   if k in cache}
        fresh = [rv for rv in to_screen if rv["id"] not in answers]
        if fresh:
            today = common.today()
            oldest = (today - dt.timedelta(days=SCREEN_CACHE_DAYS)).isoformat()

            saved = {}

            def save(got):
                # Each batch is saved as it comes back: a big run's AI step takes over an hour, and answers kept
                # only until its end would all be lost (and paid for again) if the run stopped halfway.
                db.screened_put({keys[i]: {"answer": a["answer"], "quote": a["quote"]} for i, a in got.items()},
                                today.isoformat(), oldest)
                saved.update(got)
            try:
                got = screener.screen([{"id": rv["id"], "text": rv["text"]} for rv in fresh],
                                      cfg["problem"], cfg["levels"], on_batch=save)
            # Any failure means "not checked", never "none found".
            except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                got = getattr(exc, "partial", None)        # the batches answered before the failure
                got = got if isinstance(got, dict) else {}  # (another error's "partial" may be something else)
                report.setdefault("warnings", []).append("AI screening not done: %s" % common.redact(exc))
            rest = {i: a for i, a in got.items() if i not in saved}
            if rest:
                save(rest)                          # whatever did not come through on_batch
            answers.update(saved)                   # every batch that came back, including those saved on the way
    out["reviews_screened"] = len(answers)
    out["ai_calls"] = screener.calls if screener else 0
    rank = {lv: i for i, lv in enumerate(cfg["levels"])}
    counted = set(cfg.get("count_levels") or ["clear"])
    for r in records:
        pid = r["place_id"]
        mine = [rv for rv in lists[pid] if rv.get("id")]
        # A review with no answer (the AI failed, or skipped it) leaves its place not checked; a place whose
        # reviews were all answered, now or from earlier runs (db.screened_get), is checked.
        if not readable[pid] or (mine and any(rv["id"] not in answers for rv in mine)):
            r["review_signal"], r["review_quote"] = None, ""
            out["not_checked"] += 1
            continue
        hits = [(rv, answers[rv["id"]]) for rv in mine if answers[rv["id"]]["answer"] in counted]
        if not hits and pid in unsure:
            r["review_signal"], r["review_quote"] = None, ""    # a word that failed might have matched
            out["not_checked"] += 1
            continue
        out["checked"] += 1
        r["review_signal"] = len(hits)
        r["review_quote"] = ""
        if hits:
            out["with_signal"] += 1
            # Strongest answer first; among equals the newest dated review (two sorts: Python's sort is stable).
            hits.sort(key=lambda h: h[0].get("published") or "", reverse=True)
            hits.sort(key=lambda h: rank.get(h[1]["answer"], 99))
            best_rv, best = hits[0]
            r["review_quote"] = quote_cell(best_rv, best["quote"])
