"""The buying signals besides reviews: website checks, opening hours, rating, paid ads, and hiring.

WHY THESE SIGNALS
-----------------
A lead list sorted by nothing is a phone book. Each signal is a public, checkable reason a business might buy:

* **Website checks** (free): no website at all, no https, no mobile layout, or words the user cares about found or
  missing on the site ("lacks: book online"). The user writes the checks in onboarding.
* **Hours closed per week** (free, from Google): a business closed 118 hours a week cannot answer most of the
  week's calls or messages. Computed from Google's structured periods.
* **Rating range** (free): the user picks the star range that fits their offer, for example places with room to
  improve their rating.
* **Paid ads** (Apify, optional): a business that pays Google or Facebook for customers already spends on finding
  them. Google's Ads Transparency Center is searched by
  the business's own domain (a site on a shared builder domain is not searched: the builder's ads would come
  back); Facebook's Ad Library by its page.
* **Hiring** (Apify, optional): a business advertising a job related to what the user sells has a current need in
  that area. Matched to a lead by the same business name AND the same town: a name alone could pin a job in one
  town on a branch in another.

`Signals Found` counts the signals that fired, so a sheet can be sorted by it. It is a count, not an opinion.
Every check that did not run leaves its cell blank: blank = not checked.
"""
import datetime as dt
import re
import urllib.parse

from . import apify as apify_mod
from . import common, filters, leadnorm, website


# --- free signals -----------------------------------------------------------------------------------------

# A "lacks" check notes that words are missing, so it needs words to look at. WHY: many sites send an empty page
# that the browser fills in with JavaScript; with 0 words read, "no online booking" would be noted anyway. Real
# small-business homepages measured had 628 to 1,685 readable words.
MIN_WORDS_FOR_LACKS = 50
# Chinese, Japanese, Thai, Lao, Khmer and Burmese are written without spaces between words: "予約" (booking) must
# be found inside "ご予約はこちら" (book here), and a Japanese page has too few spaces to reach MIN_WORDS_FOR_LACKS
# when words are counted by spaces.
NO_SPACE_SCRIPTS = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u0e00-\u0eff\u1780-\u17ff\u1000-\u109f"


def readable_words(text):
    """Words on a page. In scripts written without spaces, two characters count as one word (a rough average)."""
    return len(text.split()) + len(re.findall("[%s]" % NO_SPACE_SCRIPTS, text)) // 2


# Arabic and Hebrew write "and", "the", "for", "with" as letters joined to the front of the next word: للحجز is
# "for (the) booking", בהזמנה "in the booking". Without this, a "lacks حجز"
# check would fire on a page that says only للحجز. So in those scripts a few such letters may come first.
ARABIC_PREFIX = "(?:[\u0648\u0641])?(?:\u0627\u0644|\u0644\u0644|[\u0628\u0643]\u0627\u0644|[\u0628\u0644\u0643])?"
HEBREW_PREFIX = "[\u05d5\u05d4\u05d1\u05dc\u05de\u05e9\u05db]{0,3}"


def word_pattern(word):
    """A word counts only where a word starts, except in scripts written without spaces, where that cannot be seen,
    and after the joined prefixes of Arabic and Hebrew."""
    if re.match("[%s]" % NO_SPACE_SCRIPTS, word):
        return re.escape(word)
    if re.match("[\u0600-\u06ff]", word):
        return r"(?<!\w)" + ARABIC_PREFIX + re.escape(word)
    if re.match("[\u05d0-\u05ea]", word):
        return r"(?<!\w)" + HEBREW_PREFIX + re.escape(word)
    return r"(?<!\w)" + re.escape(word)


def website_cell(site, cfg):
    """(cell text, fired?) for the Website Signals column."""
    if not cfg.get("on"):
        return "", False
    if not (site.get("website") or "").strip():
        if cfg.get("no_website_is_signal"):
            why = (" (%s)" % site["dropped"]) if site.get("dropped") else ""
            return "No website of its own%s" % why, True
        return "", False
    if not site.get("pages"):
        return "", False                            # the site could not be read: not checked
    parts, fired = [], False
    if site.get("https") is False:
        parts.append("no https")
        fired = True
    if site.get("mobile") is False:
        parts.append("no mobile layout")
        fired = True
    text = site.get("text") or ""
    html = (site.get("html") or "").lower()
    readable = readable_words(text) >= MIN_WORDS_FOR_LACKS
    for chk in cfg.get("checks") or []:
        words = [w.lower() for w in (chk.get("has") or chk.get("lacks") or [])]
        # A word counts only where a word starts: in the page's code, "book" is inside every "facebook" link, so a
        # "lacks book" check could never fire.
        seen = [w for w in words if re.search(word_pattern(w), text.lower() + "\n" + html)]
        if chk.get("has") and seen:
            parts.append("%s (found %r)" % (chk["label"], seen[0]))
            fired = True
        elif chk.get("lacks") and not seen and not readable:
            parts.append("%s: not checked (the website's text could not be read)" % chk["label"])
        elif chk.get("lacks") and not seen:
            parts.append(chk["label"])
            fired = True
    return ("; ".join(parts) if parts else "None found"), fired


def hours_cell(rec, cfg):
    closed = filters.closed_hours_per_week(rec.get("periods"))
    if closed is None:
        return "", False
    return closed, bool(cfg.get("on")) and closed >= float(cfg.get("min_closed_hours") or 0)


def rating_fired(rec, cfg):
    if not cfg.get("on") or rec.get("rating") in (None, ""):
        return False
    return float(cfg.get("min") or 0) <= float(rec["rating"]) <= float(cfg.get("max") or 5)


# --- ads (Apify) ------------------------------------------------------------------------------------------

def own_domain(url):
    """The business's own domain, or '' when its site lives on a shared builder or listing domain."""
    host = leadnorm.host_of(url)
    if not host or website.directory_kind(url):
        return ""
    return host


def _day(value):
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def google_ad_cells(items, domains, today, running_days=30, lookback_days=365):
    newest = {}
    for it in items or []:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(common.text_of(it.get("startUrl"))).query)
        except ValueError:                          # a malformed address in the tool's answer: that item is skipped
            continue
        dom = ((qs.get("domain") or [""])[0]).lower()
        dom = dom[4:] if dom.startswith("www.") else dom
        last = _day(it.get("lastShown"))
        if dom and last and (dom not in newest or last > newest[dom][0]):
            newest[dom] = (last, re.sub(leadnorm.INVISIBLE, "", common.text_of(it.get("advertiserName"))).strip())
    out = {}
    for dom in domains:
        if dom not in newest:
            out[dom] = "No - no Google ads in the last %d months" % (lookback_days // 30)
            continue
        last, who = newest[dom]
        tail = (", advertiser %s" % who) if who else ""
        out[dom] = ("Yes - ad shown %s%s" if (today - last).days <= running_days else "Past - last ad %s%s") % (
            last.isoformat(), tail)
    return out


def facebook_ad_cells(items, pages):
    ads, none, refused = {}, set(), {}
    for it in items or []:
        url = common.text_of(it.get("url"))
        if it.get("errorCode") == "ADS_NOT_FOUND":
            none.add(url)
        elif it.get("errorCode"):
            # PAGE_PRIVATE and the like: the Ad Library does not show that page at all, which is "not checked",
            # not "no ads". Said in the cell so the user knows why it is not a yes or a no.
            refused[url] = str(it["errorCode"]).replace("_", " ").lower()
        elif it.get("ad_archive_id") and it.get("is_active") is not False:
            ads.setdefault(url, []).append(_day(it.get("start_date_formatted")) or _day(it.get("start_date")))
    out = {}
    for page in pages:
        if ads.get(page):
            starts = [d for d in ads[page] if d]
            out[page] = ("Yes - running ads, the newest since %s" % max(starts).isoformat()) if starts \
                else "Yes - running ads"
        elif page in none:
            out[page] = "No - the page is not running ads"
        elif page in refused:
            out[page] = "Not checked - Facebook's Ad Library does not show this page (%s)" % refused[page]
    return out


# Rows per ad-check run. One Apify run for thousands of websites would outlast the run time limit, and a failed
# run loses everything it was paid for; in runs of this size a failure costs one batch, and the rest stand.
ADS_ROWS_PER_RUN = 200


def check_ads(rows, settings, client, report):
    """Fill Google Ads / Facebook Ads cells in place, ADS_ROWS_PER_RUN rows at a time. A check that cannot run
    leaves its cells blank."""
    if not settings["signals"]["ads"].get("on"):
        return
    for i in range(0, len(rows), ADS_ROWS_PER_RUN):
        _check_ads_batch(rows[i:i + ADS_ROWS_PER_RUN], settings, client, report)


def _check_ads_batch(rows, settings, client, report):
    cfg = settings["signals"]["ads"]
    region = (settings["area"]["country_codes"] or ["US"])[0]
    today = common.today()
    if cfg.get("google"):
        domains = sorted({own_domain(r["Website"]) for r in rows if own_domain(r["Website"])})
        if domains:
            try:
                items = client.run(apify_mod.GOOGLE_ADS_ACTOR, {
                    "queries": [], "domains": domains, "region": region, "resultsLimit": 1, "skipDetails": True,
                    "startDate": (today - dt.timedelta(days=365)).isoformat()}, 0.01 + 0.004 * len(domains))
                cells = apify_mod.read(google_ad_cells, items, domains, today)
                for r in rows:
                    d = own_domain(r["Website"])
                    if d in cells:
                        r["Google Ads"] = cells[d]
            except (apify_mod.ApifyError, common.HttpError) as exc:
                report.setdefault("warnings", []).append("Google ad check not run: %s" % exc)
        for r in rows:
            if not r["Google Ads"] and not own_domain(r["Website"]):
                # A site on a builder's shared domain (shop.blogspot.com) is a website, but Google's ad library
                # searches whole domains: the builder's would answer for everyone on it.
                r["Google Ads"] = ("Not checked - its website is on a shared website builder" if r["Website"]
                                   else "Not checked - no website of its own")
    if cfg.get("facebook"):
        pages = sorted({r["Facebook Page"] for r in rows if r["Facebook Page"]})
        if pages:
            try:
                # A result count under 10 makes this actor "succeed" with no answer at all.
                items = client.run(apify_mod.FACEBOOK_ADS_ACTOR, {
                    "urls": [{"url": p} for p in pages], "limitPerSource": 1, "count": max(10, 3 * len(pages)),
                    "scrapePageAds.activeStatus": "active", "scrapePageAds.countryCode": region},
                    0.01 + 0.012 * len(pages))
                cells = apify_mod.read(facebook_ad_cells, items, pages)
                # WHY A SECOND PASS: the actor may return up to 30 ads more than `limitPerSource` for one page (its
                # own input description says so), and `count` caps the whole run. One big advertiser can use up
                # the run, and a later page gets no answer at all. The pages
                # left silent get one more run of their own, with room for every one of them to overshoot.
                silent = [p for p in pages if p not in cells]
                if silent:
                    try:
                        more = client.run(apify_mod.FACEBOOK_ADS_ACTOR, {
                            "urls": [{"url": p} for p in silent], "limitPerSource": 1, "count": 31 * len(silent),
                            "scrapePageAds.activeStatus": "active", "scrapePageAds.countryCode": region},
                            0.01 + 0.025 * len(silent))
                        cells.update(apify_mod.read(facebook_ad_cells, more, silent))
                    except (apify_mod.ApifyError, common.HttpError) as exc:
                        # The first pass was paid for and its answers stand; the pages left get blank cells.
                        report.setdefault("warnings", []).append("Facebook ad check, second pass: %s" % exc)
                for r in rows:
                    if r["Facebook Page"] in cells:
                        r["Facebook Ads"] = cells[r["Facebook Page"]]
                silent = [p for p in pages if p not in cells]
                if silent:
                    report.setdefault("warnings", []).append(
                        "Facebook ad check: no answer for %s, so those cells stay blank" % common.count(
                            len(silent), "page"))
            except (apify_mod.ApifyError, common.HttpError) as exc:
                report.setdefault("warnings", []).append("Facebook ad check not run: %s" % exc)
        for r in rows:
            if not r["Facebook Ads"] and not r["Facebook Page"]:
                r["Facebook Ads"] = "Not checked - no Facebook page found"


# --- hiring (Apify) ---------------------------------------------------------------------------------------

def hiring_state_path():
    return common.data_dir("hiring.json")


def _named(value, field):
    """The text of a value the job tool sends as text or as an object holding it ({"name": "..."})."""
    return common.text_of(value.get(field) if isinstance(value, dict) else value)


def recent_jobs(items, today, days=60):
    out = {}
    for j in items or []:
        emp = _named(j.get("employer"), "name") or _named(j.get("company"), "name")
        city = _named(j.get("location"), "city")
        title = common.text_of(j.get("title"))
        posted = _day(j.get("datePublished"))
        if not emp.strip() or (posted and (today - posted).days > days) or j.get("expired") is True:
            continue
        key = common.text_of(j.get("key")) or common.text_of(j.get("url")) or (emp + title)
        out[key] = {"employer": emp.strip(), "city": city.split(",")[0].strip(),
                    "title": re.sub(r"\s+", " ", title).strip(),
                    "date": (posted or today).isoformat()}
    return list(out.values())


def hiring_cells(jobs, rows):
    """{row index: cell}. Same name (name_key) AND same town; a job with no town matches only a name that exactly
    one row has."""
    by_name = {}
    for i, r in enumerate(rows):
        by_name.setdefault(leadnorm.name_key(r["Business Name"]), []).append(i)
    hits = {}
    for j in jobs:
        idxs = by_name.get(leadnorm.name_key(j["employer"])) or []
        if j["city"]:
            idxs = [i for i in idxs if rows[i]["City"].strip().lower() == j["city"].lower()]
        elif len(idxs) != 1:
            continue
        for i in idxs:
            hits.setdefault(i, []).append(j)
    out = {}
    for i, js in hits.items():
        js.sort(key=lambda j: j["date"], reverse=True)
        j = js[0]
        more = (" (+%d more)" % (len(js) - 1)) if len(js) > 1 else ""
        out[i] = "%s - %s, %s%s" % (j["title"], j["city"] or "town not given", j["date"], more)
    return out


def check_hiring(rows, settings, client, report):
    """Search the job board for the user's job titles (at most once every `every_days`), then match the rows."""
    cfg = settings["signals"]["hiring"]
    if not cfg.get("on") or not rows:
        return
    fresh = {"last": "", "jobs": []}
    state = common.load_json(hiring_state_path(), fresh, damaged=fresh)    # damaged: searched again (within the cap)
    state = state if isinstance(state, dict) and isinstance(state.get("jobs"), list) else fresh
    today = common.today()
    fresh_needed = not state["last"] or (today - dt.date.fromisoformat(state["last"])).days >= int(
        cfg.get("every_days") or 7)
    if fresh_needed:
        code = (settings["area"]["country_codes"] or ["US"])[0]
        country = apify_mod.indeed_country(code)
        if not country:
            report.setdefault("warnings", []).append(
                "job search: the job board tool does not cover country %s, so the Hiring column stays blank" % code)
            return
        jobs, errors = [], []
        per = int(cfg.get("max_jobs_per_title") or 50)
        for title in cfg["job_titles"]:
            try:
                items = client.run(apify_mod.INDEED_ACTOR, {"country": country, "title": title,
                                                            "location": cfg.get("location") or "", "limit": per},
                                   apify_mod.indeed_max_charge(per))
                jobs.extend(apify_mod.read(recent_jobs, items, today))
            except (apify_mod.ApifyError, common.HttpError) as exc:
                errors.append("%s: %s" % (title, exc))
        if errors:
            report.setdefault("warnings", []).append(
                "job search incomplete (rows without a match are left blank): %s" % "; ".join(errors)[:300])
        if len(errors) == len(cfg["job_titles"]):
            return                                  # nothing was searched: the cells stay blank (not checked)
        state = {"last": today.isoformat(), "jobs": jobs}
        if not errors:
            # Saved only when every title was searched: after a partial search the next run searches again.
            common.save_json(hiring_state_path(), state)
        partial = bool(errors)
    else:
        partial = False
    cells = hiring_cells(state["jobs"], rows)
    for i, r in enumerate(rows):
        # "No" only when every job title was searched: a title that failed might have matched (blank = not checked).
        r["Hiring"] = cells.get(i, "" if partial else "No - no matching job ad in the last 60 days")
    report["hiring"] = {"jobs_known": len(state["jobs"]), "rows_hiring": len(cells),
                        "searched_today": fresh_needed}
