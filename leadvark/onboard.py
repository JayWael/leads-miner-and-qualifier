"""Small tools onboarding uses to check the user's answers against Google before anything real runs.

    python -m leadvark try-area "Manchester, UK"
    python -m leadvark try-category --area "Manchester, UK" --type restaurant --query "restaurant"

WHY
---
A user says "cafés in Porto". Claude turns that into a Google place type and a search phrase, but only Google can
say whether that pair catches the right businesses (a type may be too wide, a phrase in the wrong language may miss
half). So onboarding tries each category on ONE small square in the user's area and shows the user the names that
came back. These calls use the Pro price type (5,000 free a month), never the review-carrying type the daily run
uses, and each costs two to four requests (the area lookup, then one per square).

WHY THE SQUARE GROWS
--------------------
Trades that visit their customers (plumbers, electricians, cleaners) are spread thin on Google's map: a small
square at a city's centre can hold none of them while a wider one holds several. "Found nothing" would send the
user and Claude off to change a category that was right. So the test widens the square
(1.5, then 5, then 15 km) until it finds at least 5 places, and says when it had to.
"""
import json

from . import common, costs, places, settings as settings_mod, sweep


def _pro_budget_left(s, need):
    """True when this month's budget for area lookups and setup tests (places_monthly.pro) has `need` left."""
    if costs.places_left("pro", s["budgets"]) >= need:
        return True
    print("This month's budget for area lookups and setup tests (places_monthly.pro) is used up. It resets next "
          "month, or the user can raise it in settings.json (5,000 a month are free).")
    return False


def try_area(name):
    s = settings_mod.load()
    key = common.read_key("places")
    if not key:
        print("No Google Places key yet (google-places-key.txt).")
        return 1
    if not _pro_budget_left(s, 1):
        return 1
    try:
        found = places.area_viewport(key, name, s["area"].get("language") or "en",
                                     (s["area"]["country_codes"] or [""])[0])
    except places.PlacesError as exc:
        print("Google could not find it: %s" % exc)
        return 1
    vp = found["viewport"]
    h = (vp["high"]["latitude"] - vp["low"]["latitude"]) * 111.32
    roots = len(sweep.roots_for(vp))
    # The centre is printed so a "5 km around <place>" area uses Google's coordinates. Without it, a centre typed
    # from an AI model's memory may be right for a famous place, but a guessed point for a less famous one would
    # send every search to the wrong streets.
    center = [round((vp["low"]["latitude"] + vp["high"]["latitude"]) / 2, 5),
              round((vp["low"]["longitude"] + vp["high"]["longitude"]) / 2, 5)]
    print(json.dumps({"matched": found["matched"], "types": found["types"][:4], "center": center,
                      "height_km": round(h, 1), "root_squares": roots}, ensure_ascii=False, indent=1))
    return 0


TRY_SQUARES_KM = (1.5, 5.0, 15.0)
ENOUGH_TO_SHOW = 5


def try_category(area, included_type, query, box_km=None):
    s = settings_mod.load()
    key = common.read_key("places")
    if not key:
        print("No Google Places key yet (google-places-key.txt).")
        return 1
    if not _pro_budget_left(s, 1 + (1 if box_km else len(TRY_SQUARES_KM))):
        return 1
    try:
        vp = places.area_viewport(key, area, s["area"].get("language") or "en",
                                  (s["area"]["country_codes"] or [""])[0])["viewport"]
    except places.PlacesError as exc:
        print("Google could not find the area: %s" % exc)
        return 1
    clat = (vp["low"]["latitude"] + vp["high"]["latitude"]) / 2
    clng = (vp["low"]["longitude"] + vp["high"]["longitude"]) / 2
    cat = {"label": query or included_type, "included_type": included_type or "", "query": query or included_type}
    requests, found, km = 1, [], 0            # the area lookup above was one request
    for km in ([box_km] if box_km else TRY_SQUARES_KM):
        step = km / 111.32
        box = {"lat": clat - step / 2, "lng": clng - step / 2, "step": step}
        try:
            found, n = places.search_box(key, box, cat, s, mask_name="pro", max_pages=1)
        except places.PlacesError as exc:
            print("Google refused the search: %s" % exc)
            return 1
        requests += n
        if len(found) >= ENOUGH_TO_SHOW:
            break
    rows = [{"name": common.text_in(p, "displayName", "text"), "type": common.text_in(p, "primaryType"),
             "status": common.text_in(p, "businessStatus")} for p in found]
    out = {"box": "%g km square at the centre of %s" % (km, area),
           "requests": "%d (Pro searches, 5,000 free a month)" % requests,
           "found_first_page": len(rows), "places": rows}
    if not rows:
        out["note"] = ("Nothing of this kind in a %g km square at the centre. Check the type and the words, or try "
                       "an area where these businesses are." % km)
    elif not box_km and km > TRY_SQUARES_KM[0]:
        # Sparse is not only "visits customers": some trades gather in industrial districts, so the useful question
        # is whether that district belongs in the area.
        out["note"] = ("Fewer than %d in the smaller squares, so the square was widened to %g km. This kind of "
                       "business is spread thin here. That is normal for trades that visit their customers and does "
                       "not mean the category is wrong. For businesses with a shop, it can mean they gather in another "
                       "part of town (an industrial district, a market street): ask whether that part should be "
                       "added as an area." % (ENOUGH_TO_SHOW, km))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0
