"""Find NEW businesses: cut the map into squares, search each square once, and never pay twice for a place.

WHY SQUARES
-----------
Google returns at most 60 places per search. A search for a whole town or region by name reads its first 60
places and stops there: every later run meets the same places again, pays to check them and throws them away as
duplicates, and the rest of the region is never reached. So:

* **The map is cut into squares** on a fixed world grid (0.1 degree, about 11 km). Each square is searched once
  per category and remembered with the date. A later run never asks for it again until it is REFRESH_DAYS old
  (to catch businesses that opened since).
* **A square that hits Google's 60-result ceiling is split into four**, down to about 280 m, so a dense city
  centre is covered completely instead of stopping at its first 60 places. The split squares are searched next,
  so a dense area is finished before the sweep moves on.
* **Squares are shared by every area.** A square on the line between two named areas is searched once.
* **Only the user's area counts** (geo.py): a square is searched for an area only when it touches it, and a place
  found outside every area is stored but never becomes a candidate.
* **Every place keeps Google's permanent place id**, and every place already in the output or already handled is
  dropped HERE (filters.verdict + known.py), before any paid step.
* **The free answer is kept.** Every place Google returns is stored (db.py), so a place that does not pass today's
  rules is never bought again if the rules change.

WHY THE RULES RUN ON NEW PLACES ONLY
------------------------------------
The free rules (filters.verdict) are applied to a place once, and the verdict is stored with a key of the rules it
was made under (rules_key). A run checks again only the places with no verdict under today's rules, and the
candidates (a candidate can become a chain or a known business at any time). After each square, only the places
that square brought, and the candidates that share a name or website with them, are checked. Checking the whole
store after every square took seconds a square at 20,000 places and would take minutes at a million. Candidates
are held as small entries (`_light`); a full record is read from the database only for the leads a run takes.

STOPPING
--------
Every category first gets its share of the run (the count divided by the number of categories), then any category
fills what is left. The sweep stops at the first of: enough new candidates; the per-run request ceiling; the
monthly budget of the price type in use; Google's own daily limit; or every square in reach searched. The last one
is a finding ("nothing new to add"), not a failure: a city holds a finite number of gyms.
"""
import datetime as dt
import hashlib
import itertools
import json
import math
from collections import Counter

from . import checks, common, costs, db, filters, geo, jev, leadnorm, places

ROOT_STEP = 0.1        # degrees; a root square is about 11 km tall
MIN_STEP = 0.0025      # never split below about 280 m
RESULT_CAP = 60        # Google stops at 60 results per search
REFRESH_DAYS = 120
# Squares in a row that Google did not answer before the search stops for this attempt. WHY: during an outage every
# square fails the same way, each after three slow retries, and each may still be counted against the month; a
# few in a row are enough to know. The squares stay open, and `daily` tries again at its next firing.
MAX_FAILURES_IN_A_ROW = 5
CHECK_CHUNK = 1000     # places read from the database at a time when the rules are applied


def backfill_store_keys():
    """Once, for a database made before the shared-site columns: fill them from the stored records, a page at a
    time (db.connect marks such a database). Cheap to call: it returns at once when there is nothing to do."""
    if not db.needs_backfill():
        return
    # Recounted from nothing, every time: a fill cut off halfway (a power cut) and started again must not count the
    # pages it had already done twice.
    db.clear_name_words()
    for page in db.iter_place_pages():
        db.set_store_keys([(pid, filters.store_keys(rec)) for pid, rec in page])
    db.backfill_done()


def load_sweep(settings=None):
    """{"areas": {name: info}, "squares": {category_key: {sq_id: info}}}, from the database (db.py). With
    `settings`, only the squares of its categories are read."""
    return db.load_sweep(None if settings is None else [category_key(c) for c in settings["categories"]])


def category_key(cat):
    return (cat.get("included_type") or "") + "|" + (cat.get("query") or cat.get("label") or "").lower()


# --- squares ---------------------------------------------------------------------------------------------

def sq_id(sq):
    return "%.4f,%.4f,%.4f" % (sq["lat"], sq["lng"], sq["step"])


def make_sq(lat, lng, step):
    return {"lat": round(lat, 6), "lng": round(lng, 6), "step": step}


def children(sq):
    h = sq["step"] / 2.0
    return [make_sq(sq["lat"] + dy, sq["lng"] + dx, h) for dy in (0, h) for dx in (0, h)]


def roots_for(viewport):
    lo, hi = viewport["low"], viewport["high"]
    lat0 = math.floor(lo["latitude"] / ROOT_STEP + 1e-9) * ROOT_STEP
    lng0 = math.floor(lo["longitude"] / ROOT_STEP + 1e-9) * ROOT_STEP
    out, lat = [], lat0
    while lat < hi["latitude"]:
        lng = lng0
        while lng < hi["longitude"]:
            out.append(make_sq(lat, lng, ROOT_STEP))
            lng += ROOT_STEP
        lat += ROOT_STEP
    return out


def circle_viewport(center, radius_km):
    lat, lng = center
    dlat = radius_km / 111.32
    dlng = radius_km / (111.32 * max(0.05, math.cos(math.radians(lat))))
    return {"low": {"latitude": lat - dlat, "longitude": lng - dlng},
            "high": {"latitude": lat + dlat, "longitude": lng + dlng}}


def _stale(state, today):
    try:
        done = dt.date.fromisoformat((state.get("fetched_at") or "")[:10])
    except ValueError:
        return True
    return (today - done).days >= REFRESH_DAYS


def open_squares(sq, squares, today, shape=None):
    """Squares under `sq` that still need searching, in tree order. With `shape` (geo.py), only squares that touch
    it: the grid is coarser than a small area, and a square wholly outside would spend a search on nothing."""
    if shape is not None and not geo.touches(shape, sq):
        return []
    st = squares.get(sq_id(sq))
    if st is None or st.get("state") == "todo":
        return [sq]
    if st.get("split"):
        out = []
        for c in children(sq):
            out.extend(open_squares(c, squares, today, shape))
        return out
    return [sq] if _stale(st, today) else []


# --- one Google place -> one flat record -----------------------------------------------------------------

# Every field of Google's answer is read through one of common's readers, so the rest of the miner can trust a stored
# place: a field of the wrong kind is an empty field.
_text, _dicts, _number, _object, _texts = (common.text_in, common.dicts_in, common.number_in, common.object_in,
                                           common.texts_in)


def _component(place, kind, short=False):
    for c in _dicts(place, "addressComponents"):
        if kind in _texts(c, "types"):
            return (_text(c, "shortText") if short else "") or _text(c, "longText")
    return ""


def _is_period(period):
    """One opening period that can be counted: an opening moment, and a closing one when there is any."""
    def moment(point):
        return all(_number(point, k, 0 if k not in point else None) is not None for k in ("day", "hour", "minute"))
    start, end = period.get("open"), period.get("close")
    return isinstance(start, dict) and moment(start) and (end is None or isinstance(end, dict) and moment(end))


def to_record(place, sq, cat, today):
    number, route = _component(place, "street_number"), _component(place, "route")
    street = " ".join(x for x in (number, route) if x)
    if not street and not place.get("pureServiceAreaBusiness"):
        street = _text(place, "formattedAddress").split(",")[0]
    periods = _dicts(_object(place, "regularOpeningHours"), "periods")
    if not all(_is_period(p) for p in periods):
        periods = []                                    # unknown hours, not the hours of the readable half
    reviews = []
    for rv in _dicts(place, "reviews"):
        text = (_text(rv, "originalText", "text") or _text(rv, "text", "text")).strip()
        if text:
            # The reviewer's name is never kept: the quote and its date are what a seller needs, and a private
            # person's name has no place in a sales list.
            reviews.append({"text": text, "rating": _number(rv, "rating"),
                            "when": _text(rv, "relativePublishTimeDescription"),
                            "published": _text(rv, "publishTime")[:10]})
    return {
        "place_id": _text(place, "id"),
        "name": leadnorm.clean_text(_text(place, "displayName", "text")),
        "category": cat.get("label") or _text(place, "primaryTypeDisplayName", "text"),
        "category_key": category_key(cat),
        "primary_type": _text(place, "primaryType"),
        "types": _texts(place, "types"),
        "status": _text(place, "businessStatus"),
        "phone": _text(place, "nationalPhoneNumber"),
        "phone_intl": leadnorm.phone_international(_text(place, "internationalPhoneNumber")),
        "website": _text(place, "websiteUri"),
        "rating": _number(place, "rating", ""),
        "reviews": int(_number(place, "userRatingCount", 0)),
        "street": leadnorm.clean_text(street),
        "city": (_component(place, "locality") or _component(place, "postal_town")
                 or _component(place, "administrative_area_level_3") or _component(place, "sublocality")),
        "region": _component(place, "administrative_area_level_1"),
        "postal_code": _component(place, "postal_code"),
        "country": _component(place, "country", short=True).upper(),
        "service_area": bool(place.get("pureServiceAreaBusiness")),
        "periods": periods,
        "maps_url": _text(place, "googleMapsUri"),
        "lat": _number(_object(place, "location"), "latitude"),
        "lng": _number(_object(place, "location"), "longitude"),
        "google_reviews": reviews,
        "square": sq_id(sq),
        "first_seen": today.isoformat(),
        "last_seen": today.isoformat(),
    }


def to_records(found, sq, cat, today):
    """to_record for each place found, without the ones that have no id."""
    return [r for r in (to_record(p, sq, cat, today) for p in found) if r["place_id"]]


# --- the sweep -------------------------------------------------------------------------------------------

def _pick_mask(budgets):
    """The cheapest price type with free budget left: reviews ride along while 'atmosphere' has budget."""
    if costs.places_left("atmosphere", budgets) >= 3:
        return "atmosphere"
    if costs.places_left("enterprise", budgets) >= 3:
        return "enterprise"
    return ""


def area_shapes(settings, sweep_state):
    """The user's areas as geo.py shapes (a named area counts once its Google box is known)."""
    out = []
    for area in settings["area"]["areas"]:
        shape = geo.shape_of(area, (sweep_state["areas"].get(area["name"]) or {}).get("viewport"))
        if shape:
            out.append(shape)
    return out


def rules_key(settings, shapes):
    """A short fingerprint of everything filters.verdict depends on, apart from the known businesses and the chain
    counts (those are checked again for every candidate, see the header)."""
    parts = {"rules": filters.RULES_VERSION, "leads": settings["leads"],
             "countries": settings["area"]["country_codes"], "shapes": shapes}
    # Only when an AI check can leave a place out: with the checks off, the key and every stored verdict stay as they were.
    ai = checks.gate_rules(settings)
    if ai:
        parts["ai"] = ai
    blob = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _light(rec, settings):
    """What the sweep keeps in memory about a candidate: enough to count it and put it in order (see mixed)."""
    return {"place_id": rec["place_id"], "category_key": rec.get("category_key"), "keys": filters.chain_keys(rec),
            "hint": review_hint(rec, settings), "reviews": int(rec.get("reviews") or 0),
            "branch": filters.branch_page(rec),
            "idents": leadnorm.identities("", rec.get("phone_intl", ""), rec.get("name", ""), rec.get("street", ""))}


def check(place_ids, settings, known, shapes, rules):
    """Apply the free rules to the stored places `place_ids`, store each verdict, and return the candidates among
    them as `_light` entries. Reads CHECK_CHUNK places at a time, so a store of any size fits in memory (`place_ids`
    may be a generator, as db.ids_to_check is: it is never turned into one list)."""
    ids = iter(place_ids)
    found = []
    while True:
        chunk = list(itertools.islice(ids, CHECK_CHUNK))
        if not chunk:
            break
        recs = list(db.get_places(chunk).values())
        chains = db.key_counts({k for r in recs for k in filters.chain_keys(r)})
        verdicts = []
        for r in recs:
            v = filters.verdict(r, settings, known, chains, shapes)
            verdicts.append((r["place_id"], v))
            if not v:
                found.append(_light(r, settings))
        db.set_verdicts(verdicts, rules)
    return found


def candidates_now(settings, known, report=None, sweep_state=None):
    """Every stored place that passes the free rules, in the order leads are taken (see mixed), as full records."""
    sweep_state = sweep_state if sweep_state is not None else load_sweep(settings)
    shapes = area_shapes(settings, sweep_state)
    rules = rules_key(settings, shapes)
    wanted = [category_key(c) for c in settings["categories"]]
    found = mixed(check(db.ids_to_check(wanted, rules), settings, known, shapes, rules), settings)
    if report is not None:
        report["not_candidates_by_reason"] = reasons(wanted, rules)
    full = db.get_places([e["place_id"] for e in found])
    return [full[e["place_id"]] for e in found if e["place_id"] in full]


def turn_down(settings, items):
    """Remember that an AI check left these places out: `items` = [(place id, reason)].

    WHY A STORED VERDICT, NOT THE LEDGER: the ledger keeps a place out for good. A verdict lasts as long as the rules
    it was made under (rules_key), so when the user changes the question, these places get a new chance."""
    db.set_verdicts(items, rules_key(settings, area_shapes(settings, load_sweep(settings))))


def reasons(wanted, rules):
    """{reason group: places} for the stored places the rules turned down."""
    why = {}
    for reason, n in db.verdict_counts(wanted, rules).items():
        b = filters.bucket(reason)
        why[b] = why.get(b, 0) + n
    return why


def review_hint(rec, settings):
    """1 when one of the place's stored Google reviews (free, kept from the search) already has the user's words at
    the user's star ratings, else 0. Only an ordering hint: the AI screener still reads the review."""
    cfg = settings["signals"]["review_complaints"]
    if not cfg.get("on"):
        return 0
    from . import reviews                           # here, not at the top: reviews.py is the review step itself
    return int(any(reviews.star_ok(rv.get("rating"), cfg.get("stars"))
                   and reviews.keyword_hit(rv.get("text") or "", cfg.get("keywords"))
                   for rv in rec.get("google_reviews") or []))


def mixed(recs, settings):
    """Within each category, places whose stored reviews already match the user's words first, then busiest first;
    the categories take turns in the user's order. `recs` are full records or `_light` entries.

    WHY THE CATEGORIES TAKE TURNS: sorted busiest-first as one list, every lead would come from the busiest
    category. Restaurants have thousands of reviews where cafes have hundreds, and a city centre has hundreds of
    restaurants: a user who also asked for cafes would wait months for the first one.
    WHY MATCHING REVIEWS FIRST: a place whose free Google reviews already mention the user's problem is the strongest
    call, and the busiest places often have nothing to say about it. The reviews are already stored, so putting
    those places first costs nothing. Places whose website is a chain's branch page (filters.branch_page) come after
    all the others."""
    groups = [[] for _ in settings["categories"]]
    index = {category_key(c): i for i, c in enumerate(settings["categories"])}

    def order(r):
        hint = r["hint"] if "hint" in r else review_hint(r, settings)
        branch = r["branch"] if "branch" in r else filters.branch_page(r)
        return branch, -hint, -int(r.get("reviews") or 0)
    for r in sorted(recs, key=order):
        groups[index.get(r.get("category_key"), 0)].append(r)
    out = []
    for i in range(max((len(g) for g in groups), default=0)):
        out.extend(g[i] for g in groups if i < len(g))
    return out


def squares_open(settings, sweep_state=None, today=None):
    """Map squares still to search in the user's areas and categories (an area not looked up yet counts as one)."""
    sweep_state = sweep_state if sweep_state is not None else load_sweep(settings)
    today = today or common.today()
    total = 0
    for area in settings["area"]["areas"]:
        vp = (sweep_state["areas"].get(area["name"]) or {}).get("viewport")
        if not vp:
            total += 1
            continue
        shape = geo.shape_of(area, vp)
        for cat in settings["categories"]:
            sq = sweep_state["squares"].get(category_key(cat), {})
            total += sum(len(open_squares(r, sq, today, shape)) for r in roots_for(vp))
    return total


class _Pool:
    """The candidates found so far in one sweep, with a count per category.

    WHY ONE ENTRY PER PHONE: Google lists some businesses more than once (a hotel and the bar inside it, both on
    the hotel's number). Both would pass the free rules, both would be paid for, and the writer would then drop one
    as the same business: fewer leads than asked. The pool keeps the listing with more reviews (the main one); the
    others wait, and one comes back if that listing leaves the pool (a new branch turned it into a chain, say)."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.entries = {}
        self.per_cat = Counter()
        self.by_ident = {}                          # phone or name+street -> the place id holding it
        self.waiting = {}                           # place id -> a twin set aside for a busier listing

    def add(self, entries):
        for e in entries:
            self._add(e)

    def _add(self, e):
        pid = e["place_id"]
        if pid in self.entries:
            return
        # Every entry sharing any identity: a listing can match one entry by phone and another by name and street.
        holders = {self.by_ident[i] for i in e.get("idents", ()) if self.by_ident.get(i) in self.entries}
        if any(self.entries[h]["reviews"] >= e["reviews"] for h in holders):
            self.waiting[pid] = e
            return
        for h in holders:
            self.waiting[h] = self._remove(h)
        self.waiting.pop(pid, None)
        self.entries[pid] = e
        self.per_cat[e["category_key"]] += 1
        for i in e.get("idents", ()):
            self.by_ident[i] = pid

    def _remove(self, place_id):
        e = self.entries.pop(place_id, None)
        if e:
            self.per_cat[e["category_key"]] -= 1
            for i in e.get("idents", ()):
                if self.by_ident.get(i) == place_id:
                    del self.by_ident[i]
        return e

    def drop(self, place_id):
        """Out of the pool (the caller checks it again); a twin that waited for it is taken back."""
        self.waiting.pop(place_id, None)
        e = self._remove(place_id)
        if e:
            mine = set(e.get("idents", ()))
            for w in [w for w in self.waiting.values() if mine & set(w.get("idents", ()))]:
                self.waiting.pop(w["place_id"], None)
                self._add(w)

    def __len__(self):
        return len(self.entries)


def discover(settings, key, known, want, report, max_requests=None, fit=None):
    """Search squares until `want` new candidates exist. Returns the candidate records (at most `want`).
    `fit` = the AI checks (checks.Checks) when one of them can leave a place out."""
    today = common.today()
    budgets = settings["budgets"]
    max_requests = max_requests if max_requests is not None else int(budgets.get("places_per_run") or 120)
    sweep = load_sweep(settings)
    report.update({"requests_this_run": {}, "squares_searched": 0, "warnings": report.get("warnings", []),
                   "areas": []})
    used = report["requests_this_run"]
    wanted = [category_key(c) for c in settings["categories"]]
    # A circle's box always comes from the settings, never only from the saved copy: a centre or radius changed
    # under the same name must move the search with it, even on a run that searches nothing.
    for area in settings["area"]["areas"]:
        if area.get("center"):
            circle = circle_viewport(area["center"], float(area["radius_km"]))
            ainfo = sweep["areas"].setdefault(area["name"], {})
            if ainfo.get("viewport") != circle:
                ainfo.update(viewport=circle, matched=area["name"])
                db.save_area(area["name"], ainfo)
    pool = _Pool()
    state = {}
    asked, misfits = set(), {}                          # places the AI checks were asked about; {place id: why not}

    def take(entries):
        """Into the pool, without the places an AI check has already left out in this run (the rules pass them again
        when a square brings a neighbour, check_new)."""
        back = [e["place_id"] for e in entries if e["place_id"] in misfits]
        if back:
            db.set_verdicts([(pid, misfits[pid]) for pid in back], state["rules"])
        pool.add(e for e in entries if e["place_id"] not in misfits)

    def check_all():
        """Every stored place of the wanted categories that needs the rules (all of them after a rules change)."""
        state["shapes"] = area_shapes(settings, sweep)
        state["rules"] = rules_key(settings, state["shapes"])
        pool.clear()
        take(check(db.ids_to_check(wanted, state["rules"]), settings, known, state["shapes"], state["rules"]))

    def check_new(recs):
        """The rules for the places one square brought, and for the candidates sharing a name or website with
        them (a new branch can turn a candidate into a chain)."""
        keys = {k for r in recs for k in filters.chain_keys(r) if k}
        held = list(pool.entries.items()) + list(pool.waiting.items())
        affected = [pid for pid, e in held if keys & set(e["keys"])]
        for pid in affected:
            pool.drop(pid)
        ids = list(dict.fromkeys([r["place_id"] for r in recs] + affected))
        take(check(ids, settings, known, state["shapes"], state["rules"]))

    check_all()
    report["candidates_before_search"] = len(pool)
    stop = ""
    failures, unanswered = [0], set()                  # squares in a row Google did not answer; which ones

    def total_used():
        return sum(used.values())

    cats = settings["categories"]
    per_cat = -(-want // max(1, len(cats)))            # each category's share, rounded up
    failed_areas, summaries = set(), {}
    not_looked_up = []                                 # areas whose outline Google did not give for a passing reason

    def search_pass(enough):
        """Search the areas' open squares, category by category, until enough(category_key) says stop."""
        nonlocal stop
        for area in settings["area"]["areas"]:
            if stop:
                return
            name = area["name"]
            if name in failed_areas:
                continue
            ainfo = sweep["areas"].setdefault(name, {})
            if not ainfo.get("viewport"):
                if costs.places_left("pro", budgets) <= 0:
                    failed_areas.add(name)
                    report["warnings"].append("area %r was not looked up: this month's budget for area lookups "
                                              "(places_monthly.pro) is used up" % name)
                    continue
                asked = []
                try:
                    found = places.area_viewport(key, name, settings["area"].get("language") or "en",
                                                 (settings["area"]["country_codes"] or [""])[0], asked)
                    ainfo.update(found)
                except places.PlacesError as exc:
                    failed_areas.add(name)
                    report["warnings"].append("area %r: %s" % (name, exc))
                    if exc.fatal or exc.daily_cap:
                        stop = report["error"] = str(exc)
                    elif exc.passing:
                        not_looked_up.append(name)
                    continue
                finally:
                    used["pro"] = used.get("pro", 0) + len(asked)
                db.save_area(name, ainfo)
                check_all()                         # the area's shape is new: the rules changed
            vp = ainfo["viewport"]
            if vp["low"]["longitude"] > vp["high"]["longitude"] or vp["high"]["longitude"] > 180 \
                    or vp["low"]["longitude"] < -180:
                # The box crosses the 180° line (Fiji, the Aleutians): the square grid cannot cover it yet, and
                # saying so beats a silent "every square searched" (ROADMAP).
                report["warnings"].append("area %r crosses the 180° line of longitude, which the miner cannot search"
                                          " yet" % name)
                continue
            shape = geo.shape_of(area, vp)
            centre = ((vp["low"]["latitude"] + vp["high"]["latitude"]) / 2,
                      (vp["low"]["longitude"] + vp["high"]["longitude"]) / 2)
            for cat in settings["categories"]:
                if stop:
                    return
                ck = category_key(cat)
                if enough(ck):
                    continue
                squares = sweep["squares"].setdefault(ck, {})
                queue = []
                for r in roots_for(vp):
                    queue.extend(open_squares(r, squares, today, shape))
                queue.sort(key=lambda s, c=centre: (s["lat"] + s["step"] / 2 - c[0]) ** 2
                           + (s["lng"] + s["step"] / 2 - c[1]) ** 2)
                summary = summaries.get((name, ck))
                if summary is None:
                    summary = summaries[(name, ck)] = {"area": name, "category": cat.get("label"),
                                                       "squares_open_at_start": len(queue), "squares_searched": 0}
                    report["areas"].append(summary)
                while queue:
                    if enough(ck):
                        break
                    if total_used() >= max_requests:
                        stop = "the per-run request ceiling (%d) was reached" % max_requests
                        break
                    mask = _pick_mask(budgets)
                    if not mask:
                        stop = ("this month's Google search budget is used up (%s); the search continues next month"
                                % ", ".join("%s %d" % (k, costs.places_used(k)) for k in ("atmosphere", "enterprise")))
                        break
                    sq = queue.pop(0)
                    try:
                        found, n = places.search_box(key, sq, cat, settings, mask_name=mask)
                    except places.PlacesError as exc:
                        report["warnings"].append("square %s: %s" % (sq_id(sq), exc))
                        # Pages answered before the failure were paid for: count them and keep their places.
                        # The square stays open, so the next run reads it whole. The failed request itself is in
                        # the report when it went into the month's count, so the two never disagree.
                        got, paid = getattr(exc, "partial", ([], 0))
                        used[mask] = used.get(mask, 0) + paid + int(exc.counted)
                        recs = [r for r in to_records(got, sq, cat, today)
                                if not db.has_place(r["place_id"])]
                        if recs:
                            with db.transaction():
                                db.put_places([(r, filters.store_keys(r)) for r in recs])
                                check_new(recs)
                        if exc.fatal or exc.daily_cap:
                            stop = report["error"] = str(exc)
                            break
                        failures[0] = 0 if paid else failures[0] + 1
                        unanswered.add(sq_id(sq))
                        if failures[0] >= MAX_FAILURES_IN_A_ROW:
                            stop = report["error"] = ("Google did not answer %d searches in a row (last: %s); the "
                                                      "squares stay open for the next attempt"
                                                      % (failures[0], exc))
                            break
                        continue                     # a busy answer: the square stays open for the next run
                    failures[0] = 0
                    unanswered.discard(sq_id(sq))
                    used[mask] = used.get(mask, 0) + n
                    summary["squares_searched"] += 1
                    report["squares_searched"] += 1
                    recs = list({r["place_id"]: r for r in to_records(found, sq, cat, today)}.values())
                    countries = settings["area"]["country_codes"]
                    in_country = sum(1 for r in recs if not countries or r["country"] in countries)
                    capped = len(found) >= RESULT_CAP
                    # A full square is split only when some of it is in the user's countries (one over the sea or
                    # across a border is not worth four more searches).
                    split = capped and sq["step"] > MIN_STEP + 1e-9 and in_country > 0
                    changed = {sq_id(sq): {"state": "done", "fetched_at": today.isoformat(), "requests": n,
                                           "places": len(found), "capped": capped, "split": split}}
                    if capped and not split and sq["step"] <= MIN_STEP + 1e-9:
                        report["warnings"].append("square %s still had 60+ places at the smallest size; "
                                                  "some places there may be missed" % sq_id(sq))
                    if split:
                        kids = children(sq)
                        for k in kids:
                            if sq_id(k) not in squares:
                                changed[sq_id(k)] = {"state": "todo"}
                        queue[:0] = [k for k in kids if geo.touches(shape, k)]
                    squares.update(changed)
                    # The places, their verdicts and the square are saved together: after a crash the square is
                    # either done with its places stored, or still open.
                    with db.transaction():
                        db.put_places([(r, filters.store_keys(r)) for r in recs])
                        db.save_squares(ck, changed)
                        check_new(recs)
                summary["squares_open_now"] = sum(len(open_squares(r, squares, today, shape)) for r in roots_for(vp))

    def search():
        """Every category gets its share first, then any category fills what is left (one ran out of places, say)."""
        search_pass(lambda ck: pool.per_cat[ck] >= per_cat)
        if not stop and len(pool) < want:
            search_pass(lambda ck: len(pool) >= want)

    def ask_who_fits():
        """Ask the AI checks about the places this run would take, and drop those that do not fit. False when there was
        nobody new to ask."""
        ids = [e["place_id"] for e in mixed(list(pool.entries.values()), settings)[:want] if e["place_id"] not in asked]
        if not ids:
            return False
        common.say("Asking Jev which of %s fit" % common.count(len(ids), "new place"))
        asked.update(ids)
        for i in range(0, len(ids), CHECK_CHUNK):
            recs = list(db.get_places(ids[i:i + CHECK_CHUNK]).values())
            why = common.map_with_deadline(fit.turn_down, recs, jev.WORKERS, 60, lambda r: "")
            out = {r["place_id"]: w for r, w in zip(recs, why) if w}
            misfits.update(out)
            db.set_verdicts(list(out.items()), state["rules"])
            left_out.extend({"name": r["name"], "why": out[r["place_id"]]} for r in recs if r["place_id"] in out)
            for pid in out:
                pool.drop(pid)
        return True

    # WHY ASKED HERE AND AGAIN: a place left out is replaced by the next one, searching further when the pool is short, so
    # the run still brings the number of leads the user asked for, and all of them fit.
    left_out = []
    search()
    while fit and ask_who_fits():
        if not stop and len(pool) < want:
            search()
    if fit:
        report["left_out_by_ai"] = left_out
    report["not_candidates_by_reason"] = reasons(wanted, state["rules"])
    ordered = mixed(list(pool.entries.values()), settings)
    open_left = squares_open(settings, sweep, today)
    if not stop:
        if len(ordered) >= want:
            stop = "enough new candidates"
        elif not_looked_up:
            stop = report["error"] = ("%s could not be looked up this time (Google did not answer), so nothing was "
                                      "searched there; the next attempt tries again"
                                      % ", ".join("area %r" % a for a in not_looked_up[:3]))
        elif unanswered and open_left:
            # Squares Google did not answer stay open: "every square searched" would be false, and `daily` would
            # record the day as finished.
            stop = report["error"] = ("%s could not be searched this time (Google did not answer) and stay open "
                                      "for the next attempt" % common.count(len(unanswered), "square"))
        else:
            stop = "every square in reach has been searched"
    report.update({
        "stop_reason": stop,
        "squares_open_left": open_left,
        "candidates_found": min(len(ordered), want),
        "candidates_left_for_next_run": max(0, len(ordered) - want),
        "state": "OK" if ordered else ("EXHAUSTED" if open_left == 0 else "PAUSED"),
        "places_requests_this_month": {k: costs.places_used(k) for k in ("atmosphere", "enterprise", "pro")},
    })
    chosen = [e["place_id"] for e in ordered[:want]]
    full = db.get_places(chosen)
    return [full[pid] for pid in chosen if pid in full]
