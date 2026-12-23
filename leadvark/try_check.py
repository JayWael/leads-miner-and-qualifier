"""`python -m leadvark try-check "<name>"`: try one AI check on businesses Leadvark has already found, before it is used.

WHY
---
A question that reads well can still sort badly, and nobody sees that by looking at the question. So a check is tried on
real businesses from the user's own area, and its answers are held against the user's: that is how the built-in checks got
their wording and their limits too (docs/DECISIONS.md, part 6). docs/IDEAL-CUSTOMER.md walks the user's agent through it.

HOW THE COMPARING WORKS
-----------------------
The first time, the businesses and Jev's answers go into data\\checks\\<name>.json, each with an empty "should_be". The
user (or their agent, with the user) fills those in. Every later try asks about the SAME businesses, so a change of
wording is measured and not guessed, and prints where Jev and the user differ, and what each value of "sure" would have
done. Writes nothing to the user's list and changes no setting. It costs a tiny amount of the Jev budget.
"""
import os
import re
from collections import Counter

from . import checks, common, db, filters, geo, jev, leadnorm, run, settings as settings_mod, sweep, website

TEXT_KEPT = 20000               # characters of a website kept for the next try, so no site is read again for a new wording
EITHER = "either"               # a should_be for a business that could go both ways: counted nowhere
# Left out for something no question about the ideal customer changes.
SETTLED = ("already known", "outside your area", "outside your countries", "not operating")
UNREAD = {"heading": ["", ""], "text": "", "links": []}         # a website that could not be read


def file_of(name):
    # A name in another alphabet keeps its letters; only what a Windows file name cannot hold is replaced.
    return common.data_dir("checks", "%s.json" % re.sub(r"[^\w\-]+", "-", name.lower()).strip("-")[:60])


def has_site(rec):
    """Does Google list a website for it that is not a Facebook page or a directory?"""
    url = leadnorm.normalise_url(rec.get("website"))
    return bool(url) and not website.directory_kind(url)


def pick_places(s, count, left_out, need_site=False):
    """{place id: why it was left out ("" when it was not)} for a first try: businesses that passed the rules (leads already
    written included), or, with `left_out`, the ones the rules or an AI check turned down. `need_site`: only those with a
    website, for a check that reads it (in some trades most have none, and a try on those says nothing)."""
    found, rows = {}, []
    for pid, verdict in db.verdicts([sweep.category_key(c) for c in s["categories"]]):
        reason = filters.bucket(verdict)
        if (bool(reason) and reason not in SETTLED) if left_out else (not reason or reason == "already known"):
            rows.append((pid, verdict if left_out else ""))
    for i in range(0, len(rows), 200):             # a few at a time: a big area has tens of thousands
        recs = db.get_places([pid for pid, _ in rows[i:i + 200]]) if need_site else {}
        for pid, why in rows[i:i + 200]:
            if not need_site or has_site(recs.get(pid) or {}):
                found[pid] = why
                if len(found) == count:
                    return found
    return found


def read_texts(recs, s, have):
    """{place id: {"heading", "text", "links"}} for the places whose website is not read yet, added to `have`."""
    towns = [geo.town_of(a["name"]) for a in s["area"]["areas"] if a.get("name")]
    todo = [r for r in recs if "links" not in have.get(r["place_id"], {})]
    if todo:
        common.say("Reading %s" % common.count(len(todo), "website"))

    def one(rec):
        try:
            site = website.read_site(rec, area_towns=towns, want_links=True)
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            return dict(UNREAD)                                # one odd website must not end the try
        return {"heading": list(site["heading"]), "text": site["text"][:TEXT_KEPT], "links": site.get("links") or []}
    for rec, got in zip(todo, common.map_with_deadline(one, todo, int(s["speed"]["website_workers"]), run.SITE_HARD_SECONDS,
                                                       lambda r: dict(UNREAD))):
        have[rec["place_id"]] = got
    return have


def compare(places, acts, answers):
    """The lines that hold Jev's answers against the ones filled in. `acts` = the answers that do something."""
    filled = [p for p in places if p.get("should_be") and p["should_be"] != EITHER and p["answer"]]
    unknown = sorted({p["should_be"] for p in filled} - set(answers))
    if unknown:
        return ["should_be has words that are not answers of this check: %s. Use: %s, or %s." % (
            ", ".join(unknown), ", ".join(answers), EITHER)]
    if not filled:
        return ["Next: fill in \"should_be\" for each of them in that file (one of: %s, or %s), then run this command again: "
                "it asks about the same businesses and compares." % (", ".join(answers), EITHER)]
    wrong = [p for p in filled if p["answer"] != p["should_be"]]
    lines = ["Jev and you agree on %d of %d." % (len(filled) - len(wrong), len(filled))]
    lines += ["  %s: Jev says %s (%.2f), you say %s" % (p["name"][:50], p["answer"], p["sure"], p["should_be"])
              for p in sorted(wrong, key=lambda p: -p["sure"])]
    lines.append("What each value of \"sure\" would have done with the answers that count (%s):" % ", ".join(acts))
    wanted = sum(p["should_be"] in acts for p in filled)
    for bar in (0.5, 0.6, 0.7, 0.8, 0.9):
        hit = [p for p in filled if p["answer"] in acts and p["sure"] >= bar]
        right = sum(p["answer"] == p["should_be"] for p in hit)
        lines.append("  %.1f: right %d of the %d there are, wrong %d" % (bar, right, wanted, len(hit) - right))
    return lines


def main(name, count=30, left_out=False, fresh=False):
    s = settings_mod.load()
    own = {c["name"].lower(): c for c in checks.own_checks(s, only_on=False) if isinstance(c.get("name"), str)} \
        if isinstance(s["checks"].get("own"), list) else {}
    check = own.get(name.lower())
    if not check and name.lower() != "business":
        print("There is no check called %r in settings.json (checks.own). There are: %s" % (
            name, ", ".join(["business"] + [c["name"] for c in own.values()])))
        return 1
    probs = checks.problems(s)
    if probs or not common.read_key("openrouter") or float(s["budgets"]["jev_monthly_usd"] or 0) <= 0:
        print("Not tried: %s" % ("; ".join(probs) or "this needs an OpenRouter key (python -m leadvark key openrouter) and a "
                                 "budget above 0 in budgets.jev_monthly_usd"))
        return 1
    need_site = bool(check) and check["looks_at"] == "website"
    path = file_of(name + (" left out" if left_out else ""))
    before = {} if fresh else common.load_json(path, {}, damaged={})
    seen = {p["place_id"]: p for p in before.get("places") or []}
    if fresh and os.path.exists(path):
        # Other businesses than last time: skip those, keep the old file's answers aside.
        old = common.load_json(path, {}, damaged={}).get("places") or []
        skip = {p["place_id"] for p in old}
        common.replace_file(path, path[:-5] + "-before.json")
        ids = {p: why for p, why in pick_places(s, count + len(skip), left_out, need_site).items() if p not in skip}
    else:
        ids = {p: x.get("left_out_because", "") for p, x in seen.items()} or pick_places(
            s, count, left_out, need_site)
    recs = list(db.get_places(list(ids)).values())[:count if fresh else None]
    if not recs:
        print("No businesses%s to try it on yet: run a dry run first (python -m leadvark run --count 10 --dry-run)."
              % (" with a website" if need_site else ""))
        return 1
    ask = checks.Checks(common.read_key("openrouter"), s)
    texts = {}
    if check and check["looks_at"] == "website":
        # Kept beside the answers, so the file the user opens stays short.
        kept = path[:-5] + "-websites.json"
        texts = read_texts(recs, s, common.load_json(kept, {}, damaged={}))
        common.save_json(kept, texts)
    question = checks.own_question(check) if check else ask.fits

    def one(rec):
        site = texts.get(rec["place_id"]) or UNREAD
        state = checks.own_state(rec, check, site["heading"], site["text"], site["links"]) if check else checks.listing(rec)
        if check and check["looks_at"] == "website" and not site["text"]:
            return "", 0.0, "the website could not be read"
        if not state:
            return "", 0.0, "none of the check's words on the website, so Jev is not asked"
        answer, sure = ask.ask(state, {"q": question})["q"]
        return answer or "", sure, "" if answer else "no answer (%s)" % ask.problem
    got = common.map_with_deadline(one, recs, jev.WORKERS, 60, lambda r: ("", 0.0, "no answer in time"))
    places = [{"place_id": r["place_id"], "name": r["name"], "category": r.get("category", ""), "city": r.get("city", ""),
               "website": r.get("website", ""), "google_maps": r.get("maps_url", ""), "answer": answer,
               "sure": round(sure, 2), "why_no_answer": why, "left_out_because": ids[r["place_id"]],
               "should_be": (seen.get(r["place_id"]) or {}).get("should_be", "")}
              for r, (answer, sure, why) in zip(recs, got)]
    common.save_json(path, {"check": name, "question": question.ask, "answers": question.options, "places": places})
    for answer, n in Counter(p["answer"] or "no answer" for p in places).most_common():
        print("%s: %d" % (answer, n))
        for p in sorted((p for p in places if (p["answer"] or "no answer") == answer), key=lambda p: -p["sure"]):
            print("  %s  %s, %s%s" % ("%.2f" % p["sure"] if p["answer"] else "    ", p["name"][:60], p["city"], "".join(
                " (%s)" % x for x in (p["why_no_answer"], p["left_out_because"] and "left out: " + p["left_out_because"])
                if x)))
    acts = [a for a in question.options if check["do"].get(a)] if check else [a for a in question.options if a != "fits"]
    print("\n".join(["", "Saved in %s" % path] + compare(places, acts, list(question.options))))
    print("Cost: %s. Nothing was written to your list." % ("under $0.01" if ask.usd < 0.005 else "$%.2f" % ask.usd))
    return 0
