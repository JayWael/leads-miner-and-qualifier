"""The user's area as shapes: is a place inside it, and does a map square touch it?

WHY THIS EXISTS
---------------
Map squares sit on a fixed world grid about 11 km tall (sweep.py says why), so the squares that cover a
"3 km around Piccadilly Gardens" circle reach far past it. Without a check on where each place really is, places
several kilometres outside the circle would become leads once the busier places in the centre were used up, and
split squares lying wholly outside it would use the user's free Google allowance. So:

* a place becomes a candidate only when it lies inside one of the user's areas (filters.verdict);
* a square is searched for an area only when it touches that area (sweep.open_squares).

Places outside stay in the store, so widening the area later costs no new search for them.

Shapes: a circle `{"center": (lat, lng), "radius_km": r}` for an area given as a point and a distance, or a box
`{"viewport": {...}}` for a named area (Google's own bounding box of that name, the same one the sweep covers).
Distances use a flat-earth formula: under 0.5% off at the sizes a local search uses (under 100 km).
"""
import math
import re

KM_PER_DEGREE = 111.32


def shape_of(area, viewport):
    """The shape of one entry of `area.areas`, or None while a named area's box is not known yet."""
    if area.get("center") and area.get("radius_km"):
        return {"center": (float(area["center"][0]), float(area["center"][1])),
                "radius_km": float(area["radius_km"])}
    if viewport:
        return {"viewport": viewport}
    return None


def town_of(area_name):
    """The town in an area name as a page would write it: "Scarborough, Toronto, ON" -> "Scarborough",
    "Brisbane City QLD 4000" -> "Brisbane City". Postcodes and short capital state codes (QLD, NSW, ON, TX) are
    dropped: pages say "Brisbane City", not "Brisbane City QLD 4000"."""
    first = (area_name or "").split(",")[0].strip()
    words = [w for w in first.split() if not re.search(r"\d", w) and not (w.isupper() and len(w) <= 3)]
    return " ".join(words) or first


def km_between(lat1, lng1, lat2, lng2):
    dy = (lat1 - lat2) * KM_PER_DEGREE
    dx = (lng1 - lng2) * KM_PER_DEGREE * math.cos(math.radians((lat1 + lat2) / 2.0))
    return math.hypot(dx, dy)


def contains(shape, lat, lng):
    if "center" in shape:
        return km_between(lat, lng, shape["center"][0], shape["center"][1]) <= shape["radius_km"]
    lo, hi = shape["viewport"]["low"], shape["viewport"]["high"]
    if not lo["latitude"] <= lat <= hi["latitude"]:
        return False
    if lo["longitude"] <= hi["longitude"]:
        return lo["longitude"] <= lng <= hi["longitude"]
    return lng >= lo["longitude"] or lng <= hi["longitude"]      # a box across the 180th meridian


def touches(shape, sq):
    """Does the square `sq` ({"lat", "lng", "step"}: south-west corner and size in degrees) touch the shape?"""
    lat0, lng0, step = sq["lat"], sq["lng"], sq["step"]
    if "center" in shape:
        clat, clng = shape["center"]
        near_lat = min(max(clat, lat0), lat0 + step)                # the square's point nearest the centre
        near_lng = min(max(clng, lng0), lng0 + step)
        return km_between(near_lat, near_lng, clat, clng) <= shape["radius_km"]
    lo, hi = shape["viewport"]["low"], shape["viewport"]["high"]
    if lat0 > hi["latitude"] or lat0 + step < lo["latitude"]:
        return False
    if lo["longitude"] > hi["longitude"]:
        return True       # across the 180th meridian: rare; searching one square too many beats leaving a gap
    return not (lng0 > hi["longitude"] or lng0 + step < lo["longitude"])
