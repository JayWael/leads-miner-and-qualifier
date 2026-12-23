"""Every rule that can be decided from Google's search answer alone, for free, before anything is paid for.

WHY THE ORDER AND THE STYLE
---------------------------
* **Free before paid.** Everything here reads the search answer the run already has. Only businesses that pass
  every rule go on to anything that costs money or time (reviews searches, ad checks, website reads).
* **Cheapest and most common rejections first**, so the report's "why not" counts are easy to read.
* **The user's words, not a trade's.** Hand-written rules for one trade (which names are dealers, which are
  chains) would be wrong for every other trade, so none ship. The user lists words and Google types to skip during
  onboarding, and one generic rule catches chains: the same business name, or the same website, at several places
  is a chain. The website half is needed because Google often names each branch differently ("Example Fitness
  Lyon 3 Vendome", "... Lyon 2"), which the name rule cannot match, while every branch links to the chain's one
  website. A shared website counts only when the business name also carries the
  website's own name: unrelated shops that all link to one booking or listing site the miner does not know
  (a salon booking platform, say) must never look like a chain and be dropped unseen.
* **Conservative by design.** A skip fires only on clear evidence. Anything merely suspicious is kept and gets a
  note in the Flags column, because a few wrong rows cost a salesperson seconds, while a rule that silently throws
  real leads away costs the user leads they never see.
"""
import re

from . import geo, leadnorm, website


def open_hours_per_week(periods):
    """Hours open in a week from Google's structured opening periods, or None when unknown.

    Google gives periods as {"open": {"day", "hour", "minute"}, "close": {...}} with day 0 = Sunday. A place open
    around the clock has one period that opens on day 0 at 00:00 and has no close. The structured periods are used
    rather than the "Monday: 9 AM - 5 PM" text, which changes with the language Google answers in."""
    if not periods:
        return None
    total = 0
    for p in periods:
        o, c = p.get("open"), p.get("close")
        if o is None:
            continue
        if c is None:
            return 168.0                        # open 24/7
        start = o.get("day", 0) * 1440 + o.get("hour", 0) * 60 + o.get("minute", 0)
        end = c.get("day", 0) * 1440 + c.get("hour", 0) * 60 + c.get("minute", 0)
        if end <= start:
            end += 7 * 1440                     # closes after the week wraps (Saturday night to Sunday)
        total += end - start
    return round(min(total, 7 * 1440) / 60.0, 1)


def closed_hours_per_week(periods):
    hours = open_hours_per_week(periods)
    return None if hours is None else round(168.0 - hours, 1)


# The domain helpers live in leadnorm.py (website.py needs them too, and imports nothing from here).
site_domain = leadnorm.site_domain


def site_key(rec):
    """The place's own website host as a chain key, or '' when it cannot say who owns the place: no website, a
    shared builder, listing or social domain, or a website whose name is not in the business name."""
    url = leadnorm.normalise_url(rec.get("website"))
    host = leadnorm.host_of(url)
    if not host or website.directory_kind(url):
        return ""
    if not leadnorm.carries_brand(rec.get("name"), host):
        return ""
    return "site:" + site_domain(host)


# A segment that lists a brand's branches ("/winkels/nieuwegein", "/stores/utrecht/..."): counted only with a
# segment after it, the branch. Plural words only: "/store/" or "/shop/" on a business's own site is usually its
# web shop. Words a single business uses for its own rooms or services (studios, clubs, salons, restaurants) are
# left out.
BRANCH_LIST_WORDS = frozenset((
    "stores", "winkels", "filialen", "filiali", "filiales", "locations", "standorte", "negozi", "tiendas", "magasins",
    "boutiques", "lojas", "branches", "sucursales", "vestigingen", "butiker"))
# What follows a list word but is the list's own page, not a branch ("/stores/index.html").
NOT_A_BRANCH = re.compile(r"^(index|default|home|all|search|list)(\.|$)")
# A store finder anywhere in the path is a branch page on its own.
BRANCH_FINDER_WORDS = frozenset((
    "store-locator", "storelocator", "store-finder", "storefinder", "find-a-store", "filialfinder", "filialsuche",
    "winkelzoeker", "winkel-zoeken", "punti-vendita", "puntos-de-venta", "points-de-vente", "trouver-un-magasin"))


def branch_page(rec):
    """True when the place lists its brand's own website at one branch's page in a list of stores, as chains do
    ("WE Fashion" -> wefashion.com/winkels/nieuwegein). Free, and seen before anything is spent.

    WHY: chain detection otherwise needs several branches among the places found, so a national brand with one
    branch in the first searched squares became a lead (6 of 10 shops in one test area). WHY ONLY THE BRAND'S OWN
    SITE (site_key): a shopping centre lists its tenants the same way (centre.example/winkels/<shop>), and those
    independent shops must stay leads. WHY A FLAG AND THE BACK OF THE QUEUE, NOT A SKIP: a family business with two
    shops links each listing to its own page too, and chain_min_places promises to keep those (see the module
    notes: a skip needs clear evidence). So such places are taken last (sweep.mixed) and flagged."""
    if not site_key(rec):
        return False
    path = leadnorm.normalise_url(rec.get("website")).split("://", 1)[-1].split("?")[0].split("#")[0]
    parts = [p for p in path.lower().split("/")[1:] if p]
    for i, part in enumerate(parts):
        if part in BRANCH_FINDER_WORDS:
            return True
        if part in BRANCH_LIST_WORDS and i + 1 < len(parts) and not NOT_A_BRANCH.match(parts[i + 1]):
            return True
    return False


# Raise by one when a change to verdict() would give a stored place a different answer: every stored place is then
# checked again on the next run (sweep.rules_key). Without it, a stored verdict would outlive the rule that made it.
RULES_VERSION = 3


def chain_keys(rec):
    """(name key, site key) of a place: the two ways places are counted as one chain (site key may be '')."""
    return leadnorm.chain_name(rec.get("name")) or "", site_key(rec)


def store_keys(rec):
    """What the database keeps beside a place (db.put_places): its two chain keys, and what the shared-site check
    needs (website.learn_shared_sites_from_store), worked out once when the place is stored."""
    chain_name, skey = chain_keys(rec)
    return {"chain_name": chain_name, "site_key": skey, "shared_domain": website.shared_domain_of(rec),
            "name_words": sorted(website.name_words(rec.get("name")))}


def chain_counts(places):
    """How many stored places carry each business name (by name_key) and each website (by site_key)."""
    counts = {}
    for r in places.values():
        for k in (leadnorm.chain_name(r.get("name")), site_key(r)):
            if k:
                counts[k] = counts.get(k, 0) + 1
    return counts


def chain_size(rec, chains):
    """The most places sharing this place's name or website (1 when it is alone)."""
    return max(chains.get(leadnorm.chain_name(rec.get("name")), 0), chains.get(site_key(rec), 0) if site_key(rec)
               else 0, 1)


def verdict(rec, settings, known, chains, shapes=None):
    """'' when the place is a candidate, else the reason it is not (one short phrase).

    `shapes` = the user's areas (geo.py); None skips the area rule (tests of the other rules)."""
    leads = settings["leads"]
    if rec.get("status") and rec["status"] != "OPERATIONAL":
        return "not operating (%s)" % rec["status"].lower().replace("_", " ")
    countries = settings["area"]["country_codes"]
    if countries and rec.get("country") and rec["country"] not in countries:
        return "outside your countries (%s)" % rec["country"]
    # A business that only visits customers hides its address, so its map point says little about where it
    # works: it is kept (the include_service_area setting decides about those). A place with no map point is kept
    # too: a skip needs clear evidence.
    if (shapes is not None and not rec.get("service_area") and rec.get("lat") is not None
            and rec.get("lng") is not None and not any(geo.contains(s, rec["lat"], rec["lng"]) for s in shapes)):
        return "outside your area"
    if leads.get("require_phone", True) and not rec.get("phone_intl"):
        return "no phone number listed"
    n = int(rec.get("reviews") or 0)
    if n < int(leads.get("min_reviews") or 0):
        return "too few reviews"
    if leads.get("max_reviews") and n > int(leads["max_reviews"]):
        return "too many reviews (often a chain or tourist spot)"
    if leads.get("require_website") and not rec.get("website"):
        return "no website"
    low = (rec.get("name") or "").lower()
    for word in leads.get("skip_name_words") or []:
        # Whole words only: "inn" must skip "The Railway Inn", not "Winning Smiles Dental".
        if word and re.search(r"(?<!\w)%s(?!\w)" % re.escape(word), low):
            return "name contains %r" % word
    skip_types = set(leads.get("skip_types") or [])
    hit = skip_types & ({rec.get("primary_type")} | set(rec.get("types") or []))
    if hit:
        return "Google type %s" % sorted(hit)[0]
    need = int(leads.get("chain_min_places") or 0)
    if need and chain_size(rec, chains) >= need:
        return "chain (%d places with this name or website)" % chain_size(rec, chains)
    if leads.get("skip_open_24_7") and open_hours_per_week(rec.get("periods")) == 168.0:
        return "open 24/7"
    why = known.match(rec.get("place_id", ""), rec.get("phone_intl", ""), rec.get("name", ""),
                      rec.get("street", ""))
    if why:
        return "already known: %s" % why
    return ""


# An address this long is search words, not an address. Measured on 1,205 real places from nine countries: every
# real address was at most 100 characters; the few over 150 were keyword lists such as "mobile car wash <city>,
# car polishing at home <city>, ..." in place of a street, a known sign of a spam listing.
SPAM_ADDRESS_CHARS = 150


def flags(rec, chains):
    """Notes worth a glance, never a reason to skip."""
    out = []
    if len(rec.get("street") or "") > SPAM_ADDRESS_CHARS:
        out.append("the address is a list of search words (a sign of a spam listing; check before calling)")
    if chain_size(rec, chains) == 2:
        out.append("same name or website at another place (a small chain?)")
    elif branch_page(rec):
        out.append("its website is one branch's page in a list of the brand's stores (a chain?)")
    if rec.get("service_area"):
        out.append("visits customers, no shop address")
    return out


def bucket(reason):
    """Group reasons for the run report: 'already known: ...' variants become one line."""
    if reason.endswith("(AI check)"):               # the user's own words: never read as one of the rules below
        return reason
    for prefix in ("already known", "name contains", "Google type", "chain", "outside your countries",
                   "outside your area", "not operating"):
        if reason.startswith(prefix):
            return prefix
    return reason
