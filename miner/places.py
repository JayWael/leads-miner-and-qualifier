"""Google Places API (New), Text Search: the only way this miner finds businesses.

WHY GOOGLE'S OFFICIAL API, NOT A SCRAPER
----------------------------------------
Services that copy Google Maps pages break whenever Google changes those pages, sometimes for weeks, and nothing
can be fixed from this side. The official API is documented and versioned, every request is counted and billed by
Google itself, and its free allowance covers a small business's daily leads. The user works under Google Maps
Platform's terms, which they accept with their own key (README, "Responsible use").

WHY THE FIELD MASK DECIDES THE PRICE
------------------------------------
Google bills a Text Search request at the price of the most expensive field asked for (Google's "Text Search
(New)" page, read 2026-12-16):

| Field mask | Price type (SKU) | Free a month | After that, per 1,000 |
|---|---|---|---|
| `places.id` only | Essentials (IDs Only) | unlimited | free |
| + names, addresses, types, viewport | Pro | 5,000 | $32 |
| + phone, website, rating, review count, hours | Enterprise | 1,000 | $35 |
| + reviews (up to 5 per place) | Enterprise + Atmosphere | 1,000 | $40 |

A lead needs the Enterprise fields (no phone, no lead). Adding `places.reviews` moves the request to the next type,
which has its OWN 1,000 free requests. So the main search always asks for reviews: they cost nothing extra inside
the free allowance, and they feed the review signal. `MASKS` names each mask by the type it is billed as, and
`costs.add_places` counts every request under that name.

Free uses: the IDs-only search is unlimited and free, so `probe_key` uses it to test a key without spending.
"""
import time

from . import common, costs

ENDPOINT = "https://places.googleapis.com/v1/places:searchText"

_PRO = ["id", "displayName", "formattedAddress", "addressComponents", "location", "types", "primaryType",
        "primaryTypeDisplayName", "businessStatus", "googleMapsUri", "pureServiceAreaBusiness"]
_ENTERPRISE = _PRO + ["nationalPhoneNumber", "internationalPhoneNumber", "websiteUri", "rating",
                      "userRatingCount", "regularOpeningHours"]
_ATMOSPHERE = _ENTERPRISE + ["reviews"]


def _mask(fields, paged=True):
    return ",".join(["places." + f for f in fields] + (["nextPageToken"] if paged else []))


MASKS = {
    "ids": _mask(["id"]),
    "pro": _mask(_PRO),
    "enterprise": _mask(_ENTERPRISE),
    "atmosphere": _mask(_ATMOSPHERE),
    "viewport": "places.id,places.displayName,places.types,places.viewport,places.formattedAddress",
}
SKU_OF_MASK = {"ids": "ids", "pro": "pro", "enterprise": "enterprise", "atmosphere": "atmosphere",
               "viewport": "pro"}


class PlacesError(RuntimeError):
    """`fatal`: Google refused the request itself (bad key, API off, bad request); retrying cannot help, so the run
    stops. `daily_cap`: the project's per-day quota is used up; every further request today gets the same answer,
    so the search stops for today instead of trying square after square. `passing`: no usable answer this time; the
    same request may well work later, so what it was for is still open (run.cut_short)."""

    def __init__(self, message, fatal=False, daily_cap=False, counted=0, passing=False):  # pylint: disable=too-many-arguments
        super().__init__(message)
        self.fatal = fatal
        self.daily_cap = daily_cap
        self.passing = passing
        self.counted = counted                  # how many of its requests went into this month's count (search)


def search(key, body, mask_name, tally=None):
    """One Text Search request, counted under its price type before the answer is read. `tally` (a list) gets one
    entry per request counted, so a report built from it always agrees with the month's record."""
    sku = SKU_OF_MASK[mask_name]
    answers = [0]

    def billed():                               # every answer Google sent is billed, read whole or not
        answers[0] += 1
        if tally is not None:
            tally.append(sku)
        costs.add_places(sku)
    try:
        data = common.http_json(ENDPOINT, body, headers={"X-Goog-Api-Key": key,
                                                         "X-Goog-FieldMask": MASKS[mask_name]}, on_answer=billed)
    except common.HttpError as exc:
        if exc.code not in (0,):
            billed()                            # a refused request may still be counted by Google
        counted = answers[0]
        low = exc.body.lower()
        if exc.code == 429 and ("per day" in low or "perday" in low):
            raise PlacesError("Google's daily request limit for this project is used up", daily_cap=True,
                              counted=counted) from exc
        if exc.code in (400, 401, 403, 404):
            raise PlacesError("Google refused the request (HTTP %s): %s" % (exc.code, exc.body[:300]),
                              fatal=True, counted=counted) from exc
        raise PlacesError("Google did not answer (HTTP %s): %s" % (exc.code, exc.body[:200]),
                          counted=counted, passing=True) from exc
    if not isinstance(data.get("places", []), list):
        # Google leaves "places" out when there are none. Anything else there is not an answer to the question: read
        # as "no places", the square would be saved as searched and skipped for months.
        raise PlacesError("Google's answer could not be read", counted=answers[0], passing=True)
    return data


def _places_of(data):
    """The places in one answer; anything that is not a place is left out (common.http_json's boundary rule: an odd
    answer from Google is a smaller answer, never a crash after the search was paid for)."""
    return [p for p in data.get("places") or [] if isinstance(p, dict)]


def _is_box(viewport):
    """Does Google's outline have the four numbers the map squares are made from?"""
    try:
        return all(common.number_in(viewport[corner], axis) is not None
                   for corner in ("low", "high") for axis in ("latitude", "longitude"))
    except (AttributeError, KeyError, TypeError):
        return False


def probe_key(key, region_code=""):
    """Test a key with the free IDs-only search. Returns (ok, message)."""
    body = {"textQuery": "cafe", "pageSize": 1}
    if region_code:
        body["regionCode"] = region_code
    try:
        search(key, body, "ids")
        return True, "the key works (tested with Google's free IDs-only search)"
    except PlacesError as exc:
        return False, str(exc)


def area_viewport(key, name, language="en", region_code="", tally=None):
    """Google's bounding box for a named area ("Manchester, UK"). One Pro request (5,000 free a month)."""
    body = {"textQuery": name, "pageSize": 3, "languageCode": language}
    if region_code:
        body["regionCode"] = region_code
    data = search(key, body, "viewport", tally)
    for p in _places_of(data):
        if _is_box(p.get("viewport")):
            return {"viewport": p["viewport"], "types": common.texts_in(p, "types"), "matched": (
                common.text_in(p, "formattedAddress") or common.text_in(p, "displayName", "text"))}
    raise PlacesError("Google found no area called %r" % name)


def search_box(key, box, category, settings, mask_name="atmosphere", max_pages=3):
    """Every place of one category inside one box: up to 3 pages of 20 (Google stops at 60 per search).

    Returns (places, requests counted). `box` = {"lat", "lng", "step"} (south-west corner and size in degrees)."""
    area = settings["area"]
    body = {"textQuery": category.get("query") or category.get("label") or category["included_type"],
            "pageSize": 20, "languageCode": area.get("language") or "en",
            "locationRestriction": {"rectangle": {
                "low": {"latitude": box["lat"], "longitude": box["lng"]},
                "high": {"latitude": box["lat"] + box["step"], "longitude": box["lng"] + box["step"]}}}}
    if category.get("included_type"):
        body["includedType"] = category["included_type"]
        body["strictTypeFiltering"] = True
    if settings["leads"].get("include_service_area"):
        # Businesses that hide their address and only visit customers are left out unless asked for: for many
        # sellers a mobile service with no address on show is still a callable lead.
        body["includePureServiceAreaBusinesses"] = True
    if len(area.get("country_codes") or []) == 1:
        body["regionCode"] = area["country_codes"][0]
    out, pages, tally = [], 0, []
    while True:
        try:
            data = search(key, body, mask_name, tally)
        except PlacesError as exc:
            # Pages already answered were paid for: the caller keeps their places and counts their requests.
            exc.partial = (out, len(tally) - int(exc.counted))
            raise
        pages += 1
        out.extend(_places_of(data))
        token = common.text_in(data, "nextPageToken")
        if not token or pages >= max_pages:
            break
        body = dict(body, pageToken=token)
        time.sleep(1.5)                          # a next-page token is not valid for a moment after it is issued
    return out, len(tally)
