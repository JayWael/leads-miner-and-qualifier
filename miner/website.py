"""Read a business's own website: its email, its Facebook page, and the website checks the user asked for.

WHY EVERY RULE HERE EXISTS
--------------------------
Web data trusted as it comes is the biggest source of wrong rows in a tool like this. Block lists only ever catch
the variant already seen. So the rules below are general, and each says why:

* **Emails inside style sheets, scripts and comments are ignored.** Web fonts carry their maker's address in a
  licence line ("Copyright 2016 The Muli Project Authors (contact@...)"), so every site using that font
  "publishes" it: read as the business's email, unrelated shops would all get the font maker's address.
* **A page must belong to the business.** A homepage that shows phone numbers, none of them the business's, and
  never names its town, belongs to another business (usually a same-named one elsewhere). Its website and any
  email from it are dropped.
* **A domain that now serves gambling pages was taken over.** Expired shop domains get bought and turned into casino
  pages, and the casino's address would become the shop's email.
* **A page that came back from another host and names nothing of the business is not its page.** Some internet
  providers put their own notice page in place of a site, which would become the website of every shop behind it. The same rule covers parking pages and redirects.
* **https first.** Plain-http pages are the ones intercepted on the way: an http page that names nothing of the
  business is "not read" (website kept), never "another business's site".
* **Directory and social pages are not the business's website** (Google's listing sometimes gives a Facebook or
  directory page). A Facebook page moves to the Facebook Page column; a directory page is dropped. A site on a
  builder's free subdomain (name.wixsite.com) IS the business's own site and is read like any other.
* **An email is kept only when its domain takes mail** (an MX lookup). A lookup that fails for a network reason is
  "unknown", never "takes no mail": a home router that fails one lookup must not erase a good email.
* **A website builder's own Facebook page in the footer is not the business's page** (facebook.com/wix).

Nothing is invented: an email is written only if that exact text was on the business's own page.
"""
import functools
import html as html_lib
import re
import time
import urllib.parse
import urllib.robotparser
from collections import Counter

from . import common, leadnorm

try:
    import dns.exception
    import dns.resolver
except ImportError:                                # the self-test reports it; reading pages still works
    dns = None

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
ASSET_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".ico", ".woff", ".woff2", ".ttf",
             ".eot", ".mp4", ".pdf", ".bmp", ".avif", ".json", ".xml", ".map")
JUNK_DOMAINS = {
    "example.com", "example.org", "example.net", "domain.com", "yourdomain.com", "yoursite.com", "yourcompany.com",
    "email.com", "mysite.com", "site.com", "sentry.io", "wixpress.com", "wix.com", "godaddy.com", "squarespace.com",
    "shopify.com", "jsdelivr.net", "w3.org", "schema.org", "cloudflare.com", "gravatar.com", "wordpress.org",
    "adobe.com", "fontawesome.com", "bootstrapcdn.com", "placeholder.com", "test.com", "company.com",
    "mystore.com", "yourstore.com", "mywebsite.com", "business.site", "sentry-cdn.com", "weebly.com", "duda.co",
    "doe.com", "sentry.wixpress.com", "sentry-next.wixpress.com",
}
PLACEHOLDER_ADDRESSES = {
    "john@doe.com", "jane@doe.com", "johndoe@example.com", "email@email.com", "name@email.com", "your@email.com",
    "yourname@email.com", "test@test.com", "admin@admin.com", "user@user.com", "info@info.com", "abc@abc.com",
    "sample@email.com", "mail@mail.com", "hi@mystore.com", "user@domain.com", "naam@voorbeeld.nl",
}
JUNK_LOCAL = {"noreply", "no-reply", "donotreply", "do-not-reply", "notifications", "youremail", "your-email",
              "youremailaddress", "name", "firstname", "lastname", "example", "user", "username", "someone",
              "email", "test", "sentry", "abuse", "postmaster", "hostmaster", "mailer-daemon"}
# Data-protection mailboxes (GDPR and its local names, such as rgpd@ in Spain) exist for data requests, not for
# sales. When that is a business's only address, a blank Email cell is better.
PRIVACY_LOCAL = {"rgpd", "gdpr", "dpo", "privacy", "privacidad", "privacidade", "privacite", "datenschutz",
                 "dataprotection", "data-protection", "dataprivacy", "data.protection", "lopd", "protecciondatos",
                 "protecciondedatos", "protezionedati", "avg", "privacyofficer"}
PREFERRED_LOCAL = ["info", "contact", "hello", "office", "sales", "enquiries", "inquiries", "bookings", "booking",
                   "reservations", "admin", "reception", "mail"]
LICENCE_HINTS = re.compile(r"font software|reserved font name|project authors|open font licen[cs]e|\bofl\b"
                           r"|type\s*(co\b|foundry)|copyright\s*\(c\)", re.I)
# Words that point at a contact page, in several languages (the area can be any country).
CONTACT_HINT = re.compile(r"contact|kontakt|contacto|contato|contatti|impressum|about|ueber|uber|nosotros|"
                          r"chi-siamo|a-propos|qui-sommes|over-ons|get-in-touch|reach|location|find-us|visit",
                          re.I)
# Listing, social and booking sites: a page there is not the business's own website. Matched by domain (the host is
# that domain or ends with "." + it), never by substring: "x.com" as a substring would also catch "fix.com".
DIRECTORY_DOMAINS = (
    "facebook.com", "fb.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "tiktok.com", "youtube.com",
    "google.com", "goo.gl", "g.page", "business.site", "linktr.ee", "bbb.org", "manta.com", "waze.com",
    "whatsapp.com", "wa.me", "calendly.com", "squareup.com", "booksy.com", "fresha.com", "opentable.com",
    "thefork.com", "ubereats.com", "deliveroo.co.uk", "doordash.com", "grubhub.com", "glovoapp.com", "zomato.com",
    "trustpilot.com", "mapquest.com", "nextdoor.com", "thumbtack.com", "groupon.com", "foursquare.com",
)
# Brand names that appear in many country domains (yelp.co.uk, tripadvisor.pt, just-eat.ie): matched as a whole
# label of the host, so "yelp" catches "yelp.co.uk" but not "kelp.example".
DIRECTORY_BRANDS = ("yelp", "tripadvisor", "yellowpages", "pagesjaunes", "paginegialle", "gelbeseiten", "treatwell",
                    "justeat", "just-eat", "deliveroo", "thefork", "lafourchette", "trustpilot", "groupon", "zomato")
# Website builders' free subdomains (name.wixsite.com): these ARE the business's own site and are read like any
# other, but the domain is shared, so the ads check skips them (it would find the builder's own ads).
BUILDER_DOMAINS = ("wixsite.com", "weebly.com", "godaddysites.com", "myshopify.com", "square.site", "wordpress.com",
                   "blogspot.com", "carrd.co", "webflow.io", "jimdosite.com", "sites.google.com", "business.page",
                   "site123.me", "strikingly.com", "squarespace.com", "company.site")
_BUILDER_SET = frozenset(BUILDER_DOMAINS)
_DIRECTORY_SET = frozenset(DIRECTORY_DOMAINS)
_BRAND_SET = frozenset(DIRECTORY_BRANDS)
# Words of a gambling site that has taken over an expired domain. "slot" and "bonus" are not here: a booking page
# offers time slots, and a shop offers bonuses. A page counts only with two DIFFERENT words, three times in all.
GAMBLING_WORDS = re.compile(r"\b(casino|poker|betting|sportsbook|jackpot|togel|judi|bonus deposit|slot gacor)\b",
                            re.I)
FACEBOOK_LINK = re.compile(r"facebook\.com/(profile\.php\?id=\d+|p/[A-Za-z0-9][A-Za-z0-9.\-_%]*"
                           r"|people/[A-Za-z0-9.\-_%]+/\d+|[A-Za-z0-9][A-Za-z0-9.\-_]*)", re.I)
FACEBOOK_NOT_A_PAGE = {"sharer", "sharer.php", "share", "share.php", "dialog", "plugins", "tr", "groups", "events",
                       "watch", "photo", "photo.php", "photos", "login", "login.php", "policies", "privacy", "help",
                       "l.php", "hashtag", "pages", "story.php", "permalink.php", "home.php", "ads", "business",
                       "legal", "terms", "marketplace", "gaming", "reel", "reels", "video.php", "media", "people",
                       "public", "search", "settings", "notes", "profile.php", "v2.0", "v3.0", "p"}
FACEBOOK_VENDOR_PAGES = {"wix", "wixcom", "squarespace", "weebly", "godaddy", "shopify", "wordpress",
                         "wordpressdotcom", "webflow", "duda", "jimdo", "strikingly", "site123", "facebook", "meta",
                         "yourpage", "yourpagename", "pagename", "username", "yourusername", "yourname",
                         "yourbusiness", "yourcompany", "example", "page", "facebookpage"}


def strip_code(html):
    """The page without comments, <style> blocks and <script> blocks (JSON-LD scripts are kept: they hold the
    business's own name, phone and address).

    WHY A SCANNER, NOT A REGEX: a pattern like `<style\b.*?</style>` starts again at every "<style" that is never
    closed, so its time grows with the square of the page size: a page of unclosed tags took minutes, and one such
    page could stall a whole run. This looks at each character about once; an unclosed block runs to the page's end.
    """
    low, n, out, i = html.lower(), len(html), [], 0
    while i < n:
        j = low.find("<", i)
        if j < 0:
            out.append(html[i:])
            break
        out.append(html[i:j])
        if low.startswith("<!--", j):
            end = low.find("-->", j + 4)
            i = n if end < 0 else end + 3
            out.append(" ")
            continue
        tag = next((t for t in ("style", "script") if low.startswith("<" + t, j)
                    and not low[j + 1 + len(t): j + 2 + len(t)].isalnum()), None)
        if not tag:
            out.append("<")
            i = j + 1
            continue
        opened = low.find(">", j)
        close = low.find("</" + tag, opened) if opened >= 0 else -1
        end = low.find(">", close) if close >= 0 else -1
        i = n if end < 0 else end + 1
        if tag == "script" and opened >= 0 and "application/ld+json" in low[j:opened]:
            out.append(html[j:i])                  # structured data: kept
        else:
            out.append(" ")
    return "".join(out)


def has_mobile_layout(html):
    """True when the page tells phones how to lay it out (the "viewport" tag), also when a script adds that tag.

    WHY THE SCRIPT CASE: some WordPress themes add the tag with JavaScript and have dozens of mobile style rules, yet
    the downloaded page has no tag. A
    wrong signal costs the user a wrong pitch; a missed one costs a hint. So "no mobile layout" is noted only when
    the page names a viewport nowhere."""
    # One search covers all cases: the tag itself (name="viewport"), a script that adds it, and a page whose tool
    # leaves the quotes out (name=viewport is correct HTML too). (A two-part pattern like <meta[^>]+name=... took
    # minutes on a page of unclosed tags.)
    return bool(re.search(r'["\']viewport["\']|\bname\s?=\s?viewport\b', html, re.I))


def visible_text(html):
    """The page's words, with every run of spaces and line breaks made one space.

    WHY COLLAPSE: a page of empty indented blocks leaves runs of tens of thousands of spaces, and a pattern that
    starts with "any spaces" then tries every position in such a run: minutes of work on one page, during which
    Python's other threads (the other website readers, the run's clock) cannot run. str.split() collapses them in
    one pass."""
    html = strip_code(html)
    try:
        from bs4 import BeautifulSoup
        text = BeautifulSoup(html, "html.parser").get_text(" ")
    except ImportError:
        text = re.sub(r"<[^>]+>", " ", html)
    return " ".join(text.split())


def _on_domain(host, domain):
    return host == domain or host.endswith("." + domain)


def directory_kind(url):
    """'facebook' for a Facebook page, 'directory' for a listing/social/booking page, 'builder' for the business's
    own site on a website builder's shared domain, '' for its own domain. The fixed lists first, then the shared
    sites learned from the places found (learn_shared_sites)."""
    kind = _listed_kind(url)
    if kind or not LEARNED_SHARED:
        return kind
    host = leadnorm.host_of(url)
    return LEARNED_SHARED.get(leadnorm.site_domain(host), "") if host else ""


# --- shared sites learned from the places found ---------------------------------------------------------------
# WHY: the lists above can never hold every country's listing sites and website builders. A restaurant portal
# listed as each restaurant's website would make "no mobile layout" describe the portal, and with the ads check on,
# the portal's own ads would be written as the restaurant's. So the miner also learns from what it found: a main
# domain that 3 or more unrelated businesses list is a shared site. One host with different paths
# (portal.example/shop123/) is a directory; a subdomain per business (shop1.builder.example) is a builder. A chain's
# own site is not shared: its branches carry the site's name (examplefitness.example) or share a distinctive name
# word (さくら亭 on sakura-tei.example). Checked on 589 real places from seven countries: the portals of one city
# were found, and no chain's own site was taken for one.
SHARED_MIN_PLACES = 3
GENERIC_WORD_SHARE = 0.15       # a name word this common OUTSIDE the domain is the trade ("居酒屋", "clinica")
LEARNED_SHARED = {}             # main domain -> "directory" or "builder"; set by learn_shared_sites() each run


def name_words(name):
    return {w for w in leadnorm.name_key(name).split()
            if len(w) >= 3 or (len(w) >= 2 and re.match("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", w))}


def _site_host(rec):
    return leadnorm.host_of(leadnorm.normalise_url(rec.get("website")))


def shared_domain_of(rec):
    """The main domain of a place's website when it can help to tell a shared site, else ''. It cannot with no
    website, with a site on the fixed lists (already known), or with a page of a site whose name the business name
    carries (its chain's). The site's owner itself does help: owns_site. Worked out once when the place is stored
    (db.py keeps it)."""
    url = leadnorm.normalise_url(rec.get("website"))
    host = leadnorm.host_of(url)
    if not host or _listed_kind(url):
        return ""
    if leadnorm.carries_brand(rec.get("name"), host) and not owns_site(rec):
        return ""
    return leadnorm.site_domain(host)


def owns_site(rec):
    """Does this place list the front page of a site that carries its own name ("Example Dental" on
    exampledental.com)? Then the site is that business's, whoever else lists a page of it. WHY: Google has a
    listing for each dentist, doctor or lawyer of a practice, with the practice's website. Three of them looked
    like three unrelated businesses on a listing site, and the practice lost its own website and email."""
    url = leadnorm.normalise_url(rec.get("website"))
    return (urllib.parse.urlsplit(url).path in ("", "/")
            and leadnorm.carries_brand(rec.get("name"), leadnorm.host_of(url)))


def _shared_kind(items, word_total, generic):
    """"directory", "builder" or "" (a business's or chain's own site) for one main domain. `items` = [(host, name
    words, owns_site)] of the places listing it; word_total(w) = stored places whose name carries w, anywhere."""
    if any(owner for _, _, owner in items):
        return ""
    within = Counter(w for _, words, _ in items for w in words)
    # A chain's word lives on its own branches; the trade's word is everywhere else too.
    shared = Counter({w: n for w, n in within.items() if word_total(w) - n < generic})
    if shared and shared.most_common(1)[0][1] * 2 >= len(items):
        return ""                               # half or more share a distinctive name word: a chain's own site
    top_host = Counter(h for h, _, _ in items).most_common(1)[0][1]
    return "directory" if top_host * 2 >= len(items) else "builder"


def _set_learned(learned):
    LEARNED_SHARED.clear()
    LEARNED_SHARED.update(learned)
    return dict(learned)


def learn_shared_sites(places):
    """Fill LEARNED_SHARED from `places` ({place_id: record}, or any iterable of records with a name and a website)
    and return it. Holds them all in memory: for a handful of places (the tests). A run uses
    learn_shared_sites_from_store, which gives the same answer from the database."""
    by_domain, word_count, total = {}, Counter(), 0
    for r in (places.values() if isinstance(places, dict) else places):
        total += 1
        words = name_words(r.get("name"))
        word_count.update(words)
        domain = shared_domain_of(r)
        if domain:
            by_domain.setdefault(domain, []).append((_site_host(r), words, owns_site(r)))
    generic = max(2, GENERIC_WORD_SHARE * total)
    learned = {}
    for domain, items in by_domain.items():
        kind = _shared_kind(items, word_count.__getitem__, generic) if len(items) >= SHARED_MIN_PLACES else ""
        if kind:
            learned[domain] = kind
    return _set_learned(learned)


def learn_shared_sites_from_store():
    """learn_shared_sites over every stored place, without reading every place.

    WHY: a year of big runs stores millions of places. Read whole, twice a run, that took over a minute and about
    1 KB of memory per place. The database already keeps each place's possible shared domain and a count of name
    words, so only domains that 3 or more places list are read, one domain at a time."""
    from . import db                           # pylint: disable=import-outside-toplevel
    generic = max(2, GENERIC_WORD_SHARE * db.count_places())
    learned = {}
    for domain, _ in db.shared_domains(SHARED_MIN_PLACES):
        items = [(_site_host(r), name_words(r["name"]), owns_site(r)) for r in db.places_on_domain(domain)]
        totals = db.name_word_counts({w for _, words, _ in items for w in words})
        kind = _shared_kind(items, lambda w, t=totals: t.get(w, 0), generic)
        if kind:
            learned[domain] = kind
    return _set_learned(learned)


_FACEBOOK = frozenset(("facebook.com", "fb.com"))


@functools.lru_cache(maxsize=100000)
def _listed_kind(url):
    # Each ending of the host is looked up in a set ("a.b.example.com", "b.example.com", "example.com", "com"):
    # the same answer as comparing it with every listed domain, without reading the whole list for every place.
    # Cached because the rules ask about the same address several times per place.
    host = leadnorm.host_of(url)
    if not host:
        return ""
    labels = host.split(".")
    endings = [".".join(labels[i:]) for i in range(len(labels))]
    if any(e in _FACEBOOK for e in endings):
        return "facebook"
    if any(e in _BUILDER_SET for e in endings):
        return "builder"
    if any(e in _DIRECTORY_SET for e in endings) or any(b in _BRAND_SET for b in labels):
        return "directory"
    return ""


def emails_in(html, own_host):
    """Candidate emails on one page, best first, with junk removed."""
    found = []
    clean_html = strip_code(html)
    for m in re.finditer(r'mailto:([^"\'?>\s]+)', clean_html, re.I):
        found.append(urllib.parse.unquote(m.group(1)))
    text = visible_text(html)
    # "name (at) shop (dot) com". The spaces around are bounded ({0,3}), never "any number": with an unbounded run
    # the work grows with the square of the run's length (visible_text says why that matters).
    text = re.sub(r"\s{0,3}[\(\[\{]\s{0,3}(?:at|@)\s{0,3}[\)\]\}]\s{0,3}", "@", text, flags=re.I)
    text = re.sub(r"\s{0,3}[\(\[\{]\s{0,3}(?:dot|\.)\s{0,3}[\)\]\}]\s{0,3}", ".", text, flags=re.I)
    for m in EMAIL_RE.finditer(text):
        around = text[max(0, m.start() - 160):m.end() + 40]
        if LICENCE_HINTS.search(around):
            continue                               # a font or theme licence line, not the business's mailbox
        found.append(m.group(0))
    out = []
    for e in found:
        e = e.strip().strip(".,;:").lower()
        if not EMAIL_RE.fullmatch(e) or e in out:
            continue
        local, dom = e.split("@", 1)
        if e in PLACEHOLDER_ADDRESSES or dom in JUNK_DOMAINS or local in JUNK_LOCAL or local in PRIVACY_LOCAL \
                or e.endswith(ASSET_EXT):
            continue
        if re.search(r"@\d+x\.", e) or dom.endswith(ASSET_EXT):
            continue
        out.append(e)

    def rank(e):
        local, dom = e.split("@", 1)
        own = own_host and (dom == own_host or dom.endswith("." + own_host) or own_host.endswith("." + dom))
        pref = PREFERRED_LOCAL.index(local) if local in PREFERRED_LOCAL else len(PREFERRED_LOCAL)
        return (0 if own else 1, pref)
    return sorted(out, key=rank)


def facebook_address(url):
    """A Facebook page address without tracking extras (?ref=..., #...). A 'profile.php?id=123' page keeps its id,
    because it has no other address: 'facebook.com/profile.php' alone leads nowhere."""
    base = url.split("#")[0].split("?")[0].strip("/")
    found = re.search(r"profile\.php\?(?:[^#\s\"']*?&(?:amp;)?)?id=(\d+)", url, re.I)
    return base + "?id=" + found.group(1) if found and base.lower().endswith("profile.php") else base


def facebook_page(html):
    for m in FACEBOOK_LINK.finditer(html or ""):
        if html[m.end():m.end() + 5].lower() == "/fbml":
            # xmlns:fb="http://www.facebook.com/2008/fbml" is an old XML namespace that many site templates still
            # carry, not a page: read as one, it becomes "facebook.com/2008".
            continue
        slug = facebook_address(m.group(1))
        if slug.lower() == "profile.php":
            continue                                   # a profile link whose id the miner could not read
        first = slug.split("/")[0].lower()
        if first in FACEBOOK_NOT_A_PAGE and not slug.lower().startswith(("p/", "people/", "profile.php")):
            continue
        if re.sub(r"[^a-z0-9]", "", first) in FACEBOOK_VENDOR_PAGES:
            continue                               # a website builder's own page or a template placeholder
        if slug.lower() == "p" or (slug.lower().startswith("p/") and len(slug) < 4):
            continue
        return "https://www.facebook.com/" + slug
    return ""


# Opening hours, which a digit run would otherwise swallow: "09.00 - 17.00" gives 8 digits, and "0161 496 0101 8am"
# runs the phone into the hour. Only time RANGES and times marked as times are removed, so a French number written
# with dots ("01.23.45.67.89") is still a number.
_TIME_RANGE = re.compile(r"\b\d{1,2}[.:]\d{2}\s*(?:-|–|—|to|bis|à|a)\s*\d{1,2}[.:]\d{2}\b", re.I)
_MARKED_TIME = re.compile(r"\b\d{1,2}(?:[.:]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?|uhr|h(?:\d{2})?)(?![a-z])", re.I)


def page_numbers(text):
    """Every phone-like digit run on the page (8-15 digits once spaces, dots, dashes and brackets are removed)."""
    out = set()
    text = _MARKED_TIME.sub(" ", _TIME_RANGE.sub(" ", text))
    for m in re.finditer(r"\+?\(?\d[\d\s().\-]{6,20}\d", text):
        digits = re.sub(r"\D", "", leadnorm.ascii_digits(m.group(0)))
        if 8 <= len(digits) <= 15:
            out.add(digits[-8:])
    return out


def shows_number(text, tail):
    """Are these digits on the page in this order, with at most a few phone separators between them?

    WHY NOT ONLY page_numbers: it reads a run of digits as one number, so a phone followed by a street number
    ("614-555-0100 2699 East Main Street") or by the same phone again came out as a number nobody has, and the
    business's own site was called another business's. It also keeps a phone whose last pair looks like a time
    ("089 12 34 56 am Montag" in German)."""
    return bool(tail and re.search(r"[\s().\-/]{0,3}".join(tail) + r"(?!\d)", leadnorm.ascii_digits(text)))


def ownership(text, rec, area_towns=()):
    """True = the page shows the business's phone or names its town or name; False = it shows other phone numbers
    and none of those; None = it shows no phone number at all (cannot tell, so the page is kept).

    `area_towns` = the user's own area names, used only for a business with no town on Google (one that visits its
    customers hides its address). WHY: such a business's own site often shows its main numbers, not the
    call-tracking number on its listing, and with no town to compare it would be dropped as another business's
    site. A same-named business elsewhere does not name the
    user's area on its page."""
    low = text.lower()
    tail = leadnorm.phone_tail(rec.get("phone_intl") or rec.get("phone"))
    numbers = page_numbers(text)
    # The business's exact number is proof, whatever stands next to it; the runs only tell of other numbers.
    if tail and (tail in numbers or shows_number(text, tail)):
        return True
    towns = [rec["city"]] if (rec.get("city") or "").strip() else list(area_towns)
    for city in (t.strip().lower() for t in towns if t):
        # Three letters at least, so "Ely" counts and a stray "St" does not; a Chinese or Japanese town name of two
        # characters (京都, 堺市) is a whole name.
        if (len(city) >= 3 or re.match("[\u3040-\u30ff\u3400-\u9fff]{2}", city)) and city in low:
            return True
    if numbers:
        # Other numbers and not this town: the same-named business elsewhere. Its NAME on the page proves nothing,
        # since a same-named business carries the same name.
        return False
    words = [w for w in leadnorm.name_key(rec.get("name")).split() if len(w) >= 4]
    if words and sum(1 for w in words if w in low) >= max(1, len(words) - 1):
        return True
    return None


def page_facts(text, rec, common_words=()):
    """What code can check about whose page this is, for the question that goes to the AI (checks.py): does it show the
    business's phone number, its town, the words of its name, and which other numbers? `common_words` = words that say
    nothing about this business (its trade, its town); without a word left, "name" is None."""
    low, found = text.lower(), page_numbers(text)
    tail = leadnorm.phone_tail(rec.get("phone_intl") or rec.get("phone"))
    town = (rec.get("city") or "").strip().lower()
    words = [w for w in leadnorm.name_key(rec.get("name")).split()
             if w in name_words(rec.get("name")) and w not in common_words and w not in town.split()]
    # The page's own spelling may have the accents that name_key drops, or write the name as one word.
    plain = leadnorm.name_key(low)
    return {"phone": bool(tail and (tail in found or shows_number(text, tail))), "town": bool(town and town in low),
            "name": [w for w in words if w in plain] if words else None, "words": words,
            "others": sorted(found - {tail})[:5]}


def page_heading(html):
    """(title, description) of a page, as its maker wrote them for search engines."""
    head = html[:200_000]
    title = re.search(r"<title[^>]{0,200}>([^<]{1,400})", head, re.I)
    about = ""
    for tag in re.findall(r"<meta\s[^>]{1,2000}>", head, re.I):
        if re.search(r"""(?:name|property)\s?=\s?["']?(?:og:)?description\b""", tag, re.I):
            text = re.search(r"""content\s?=\s?(?:"([^"]*)"|'([^']*)')""", tag, re.I)
            about = (text.group(1) or text.group(2) or "") if text else ""
            if about:
                break
    return tuple(" ".join(html_lib.unescape(x).split())[:300] for x in (title.group(1) if title else "", about))


def text_around(html, email, size=450):
    """The page's words around an email address (in a link's code when the page does not show the address itself)."""
    for text in (visible_text(html), " ".join(re.sub(r"<[^<>]{0,300}>", " ", strip_code(html)).split()), html):
        at = text.lower().find(email)
        if at >= 0:
            return " ".join(text[max(0, at - size):at + len(email) + size].split())
    return ""


_MX_CACHE = {}           # one answer per domain per run: shops of one chain share a mail domain


def _in_dns(name, kind):
    """What the internet's address book (DNS) says of a name: "yes" (it has this kind of record), "no record", "no such
    name", or "" (could not ask, or cannot tell).

    WHY A "NO" NEEDS A SECOND QUESTION: in some offices this PC's address book knows inside names only and says "no
    such name" for every outside one (a proxy looks those up), and so does a router without a line. So a "no" is
    believed only from an address book that knows Google's name. Any other failure is "could not ask" (no network
    settings, a name the DNS library cannot encode): the boundary rule (common.http_json), applied to the one outside
    call that does not go through common."""
    def ask(what, record):
        try:
            dns.resolver.resolve(what, record, lifetime=8)
            return "yes"
        except dns.resolver.NoAnswer:
            return "no record"
        except dns.resolver.NXDOMAIN:
            return "no such name"
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            return ""
    if dns is None:
        return ""
    says = ask(name, kind)
    if says.startswith("no") and ask(urllib.parse.urlsplit(common.ONLINE_PAGE).hostname, "A") != "yes":
        return ""
    return says


def mx_status(domain, cache=_MX_CACHE):
    """'ok', 'no mail' or 'unknown' (a network failure is never read as 'no mail')."""
    if domain not in cache:
        says = _in_dns(domain, "MX")
        if says.startswith("no"):
            says = _in_dns(domain, "A")           # a domain with no MX may still take mail on its A record
        cache[domain] = "ok" if says == "yes" else "no mail" if says else "unknown"
    return cache[domain]


def name_gone(host):
    """True only when the internet's address book itself says there is no such name.

    WHY A SECOND QUESTION: Windows gives one and the same error for "no such name" and "I could not ask" (no
    connection, the provider's DNS stuck). Only the first is news for the user ("the domain may have expired")."""
    return _in_dns(host, "A") == "no such name"


MAP_LINK = re.compile(r"https?://(maps\.|goo\.gl/maps|(www\.)?google\.[a-z.]+/maps)")
MAX_TARGET = 80                 # characters of a link's address: the host and the start of its path say what it is


def links_in(html, base):
    """What the page's links, buttons, windows and programs do, one plain sentence each.

    WHY: "Reservas" in a page's text can be a heading, an email address or a real booking button. Where it leads tells
    them apart, and that address is nowhere in the visible text. Found in a live test: a restaurant whose button leads to a
    booking service was taken for one without online booking."""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return []
    own, out = leadnorm.host_of(base), []

    def address(target):
        full = urllib.parse.urlsplit(urllib.parse.urljoin(base, target.strip()))
        host = leadnorm.host_of(full.geturl())
        return ("this website's own page " + full.path if host == own else host + full.path)[:MAX_TARGET]

    def label(tag):
        # Only the first words: in a page of unclosed tags every link holds the whole rest of the page.
        words = []
        for part in tag.strings:
            words += part.split()
            if len(words) > 12:
                break
        return " ".join(words or (tag.get("aria-label") or tag.get("title") or "").split())[:60]
    for tag in BeautifulSoup(html, "html.parser").find_all(["a", "button", "iframe", "script"], limit=3000):
        target = (tag.get("src" if tag.name in ("iframe", "script") else "href") or "").strip()
        name, low = label(tag), target.lower()
        try:
            if tag.name in ("iframe", "script"):
                says = target and "the page shows a window from %s" % address(target) if tag.name == "iframe" else (
                    target and "the page loads a program from %s" % address(target))
            elif not name:
                continue
            elif low.startswith("mailto:"):
                says = '"%s" writes an email' % name
            elif MAP_LINK.match(low):              # not its address: "maps.app..." would count as the word "app"
                says = '"%s" opens a map' % name
            elif low.startswith("tel:"):
                says = '"%s" calls a phone number' % name
            elif low in ("", "#") or low.startswith("javascript:"):
                says = '"%s" is a button that does something on the page itself' % name
            elif low.startswith("#"):
                says = '"%s" jumps to another part of the same page' % name
            else:
                says = '"%s" leads to %s' % (name, address(target))
        except ValueError:
            continue                               # a malformed address
        if says and says not in out:
            out.append(says)
    return out


def _fetch(url):
    """https first, then http. Returns (final_url, html), or (None, reason): "HTTP 403" for a refusal over https,
    "plain HTTP 403" for one over http, "swapped" when only a plain-http page from another site came back (see below),
    "private", "address not found" when the domain does not exist, or "" when nothing answered.

    WHY NO PLAIN-HTTP RETRY AFTER A REFUSAL: when https answers with an error (403 from a bot shield, 404, 500),
    the server is there and has said no; plain http reaches the same server, or, on some internet providers, a
    notice page the provider puts in its place. Retried over http after a 403, a site gets the provider's page,
    and the row says "led to another site that names nothing of the business", which is false. Plain http is still
    tried when https gets no answer at all (no https on the server), and always when the listed address itself is
    http.

    WHY A PLAIN-HTTP ANSWER FROM ANOTHER SITE IS NOT TRUSTED: internet providers and public Wi-Fi put their notice
    pages in place of plain-http pages exactly this way: http://business.example ends on http://provider.example,
    and the row would say "led to another site that names nothing of the business", which is false. A business
    that really moved its site nearly always sends visitors to https, which is still followed."""
    listed_http = url.startswith("http://")
    tries = ["https://" + url[7:], url] if listed_http else [url, "http://" + url[len("https://"):]]
    refused, missing, swapped = "", False, False
    for u in tries:
        try:
            final, status, html = common.http_text(u)
            if status < 400 and html:
                if final.lower().startswith("http://") and leadnorm.host_of(final) != leadnorm.host_of(u):
                    swapped = True
                    continue
                return final, html
        except common.HttpError as exc:
            if getattr(exc, "private", False):
                return None, "private"
            if exc.code:
                refused = refused or "%sHTTP %s" % ("" if u.startswith("https://") else "plain ", exc.code)
                if not listed_http:
                    break
            elif exc.address_not_found:
                missing = True
                break                       # http asks the same address book: no need to try again
    if missing and not refused and name_gone(urllib.parse.urlsplit(url).hostname or ""):
        return None, "address not found"
    return None, refused or ("swapped" if swapped else "")


def proved(reason):
    """Did the site itself give this reason for no page? Only a refusal over https did, and not a 502, 503 or 504,
    which an office proxy between this PC and the site also sends when its own line is down. Everything else can be
    this PC's own connection: with the line down nothing answers, a router may give every name its own address
    ("private"), and a provider or a hotel may answer plain http in the site's place."""
    return reason.startswith("HTTP ") and int(reason.split()[-1]) not in common.BETWEEN


def robots_allow(robots_txt, url):
    """True when a robots.txt text lets this miner read `url` (its rules for "*" or for the miner's own name)."""
    rp = urllib.robotparser.RobotFileParser()
    rp.parse((robots_txt or "").splitlines())
    return rp.can_fetch(common.ROBOTS_NAME, url)


def allowed_by_robots(url, cache):
    """Does the site's robots.txt let the miner read this page? `cache` = {site: robots.txt text}; read_site()
    gives each site its own, so the text is read once per site and let go with the site's pages.

    WHY: a site says there which programs may read it. The miner reads a few pages of each business's own site, at
    most three, and honours a "no". The rules follow the robots.txt standard (RFC 9309): no robots.txt (an answer
    in the 400s) means everything may be read; a server error (500s) means nothing may be read for now. A site
    that does not answer at all is let through, because then its pages do not answer either."""
    parts = urllib.parse.urlsplit(url)
    origin = "%s://%s" % (parts.scheme, parts.netloc)
    if origin not in cache:
        try:
            final, _status, text = common.http_text(origin + "/robots.txt", timeout=10, max_bytes=200_000)
            # A robots.txt that redirects to another site is not this site's rules.
            cache[origin] = text if leadnorm.host_of(final) == leadnorm.host_of(origin) else ""
        except common.HttpError as exc:
            cache[origin] = "User-agent: *\nDisallow: /" if exc.code >= 500 else ""
    return robots_allow(cache[origin], url)


def _refusal_text(reason):
    """'HTTP 403' -> plain words. Not every error is a refusal: 522 means the site's server is down, and a broken
    site is news to some sellers (a web designer), not a bot block."""
    code = int(reason.split()[-1])
    reason = "HTTP %d" % code                              # without the "plain" that _fetch adds
    if code in (401, 403, 406, 429, 451):
        return "the website refused the miner's request (%s), so it was not read" % reason
    if code in (404, 410):
        return "the website's address shows no page (%s), so it was not read" % reason
    if code >= 500:
        return "the website's server failed (%s): the site may be down, so it was not read" % reason
    return "the website answered with an error (%s), so it was not read" % reason


# A site that took this long for its robots.txt and home page is not asked for its contact pages too. Measured on
# the live tests: most sites are read in 1 to 3 seconds, and a slow one took 80 seconds for its three pages, which on
# a run of thousands of sites keeps a reader busy for nothing.
SITE_SECONDS = 25


def unread_site(rec, why):
    """What read_site returns for a site that could not be read at all: the listed website is kept, nothing else."""
    return {"website": rec.get("website") or "", "facebook": "", "email": "", "email_source": "", "pages": 0,
            "html": "", "text": "", "heading": ("", ""), "dropped": why, "notes": [], "https": None, "mobile": None,
            "read_again": False}


def read_site(rec, fetch=None, check_mx=True, area_towns=(), robots=None, ask=None, want_links=False):
    """Everything this module learns from one business's website. "read_again" in the answer: what it says may be the
    fault of this PC's own connection (proved), so it is believed only after a second reading (run.read_sites).

    `ask` = the AI checks (checks.Checks) when the user switched any on: they are asked only what the rules here cannot
    settle, and without an answer the rules decide. `want_links`: also "links" (links_in), which costs a second look at
    the page, so only for a check that reads them.

    Pure apart from `fetch` (tests pass saved pages), `ask`, `robots` (tests pass a rule; with a saved-page `fetch` every
    page is allowed) and the MX lookup (tests pass check_mx=False)."""
    if robots is None:
        robots = functools.partial(allowed_by_robots, cache={}) if fetch is None else (lambda u: True)
    fetch = fetch or _fetch
    started = time.monotonic()
    out = unread_site(rec, "")
    url = leadnorm.normalise_url(out["website"])
    if out["website"] and not url:
        out.update(website="", dropped="the listed website is not a web address")
        return out
    kind = directory_kind(url)
    if kind == "facebook":
        out.update(website="", facebook=facebook_address(url))
        return out
    if kind == "directory":
        out.update(website="", dropped="the listed website is a directory or social page")
        return out
    if not url:
        return out
    try:
        allowed = robots(url)
    except ValueError:
        out["dropped"] = "the listed website is not a valid web address, so it was not read"
        return out
    if not allowed:
        out["dropped"] = "the website's robots.txt says no to programs, or its server failed, so it was not read"
        out["read_again"] = True                  # a "no" may be somebody else's error page, and asking twice is cheap
        return out
    final, html = fetch(url)
    if not final:                                      # the website stays: the business may still own it
        out["read_again"] = not proved(html)
        if html == "address not found":
            out["dropped"] = "the website's address does not exist (the domain may have expired), so it was not read"
        elif html == "private":
            out["dropped"] = "the listed website points into a private network, so it was not read"
        elif html == "swapped":
            out["dropped"] = ("the website was not read: another site's page came back in its place (often an "
                              "internet provider's notice)")
        elif html:
            out["dropped"] = _refusal_text(html)
        else:
            out["dropped"] = "website did not answer"
        return out
    text = visible_text(html)
    own_host, final_host = leadnorm.host_of(url), leadnorm.host_of(final)
    tel_links = " ".join(re.findall(r'href=["\']tel:([^"\']+)', html, re.I))
    owned = ownership(text + " " + tel_links, rec, area_towns)
    # The page of a stranger answering plain http, or sending http visitors on to its own page, shows nothing of the
    # business.
    out["read_again"] = owned is not True and (not final.startswith("https://") or final_host != own_host)
    gambling = [w.lower() for w in GAMBLING_WORDS.findall(text)]
    if len(gambling) >= 3 and len(set(gambling)) >= 2 and owned is not True:
        out.update(website="", dropped="the domain now shows gambling pages (taken over)")
        return out
    if final_host != own_host and not final_host.endswith("." + own_host) and owned is not True:
        out["dropped"] = "the website led to another site that names nothing of the business (not read)"
        return out
    if final.startswith("http://") and owned is not True:
        # A plain-http page can be swapped on the way by an internet provider (a notice page at the same
        # address). Unproven http pages are not read, and the website is kept.
        out["dropped"] = "only a plain-http page answered and it names nothing of the business (not read)"
        return out
    facts = page_facts(text + " " + tel_links, rec, ask.common_words) if ask else None
    says = ask.site(rec, final, html, text, facts, owned) if ask else ""
    if owned is False and says != "keep":
        out.update(website="", dropped="the website shows other phone numbers and never this business's "
                                       "number or town (another business's site)")
        return out
    if says and says != "keep":
        out.update(website="", dropped=says)
        return out
    out.update(pages=1, https=final.startswith("https://"), mobile=has_mobile_layout(html), heading=page_heading(html))
    htmls, page_of = [html], {final: html}
    emails, missed = [(e, final) for e in emails_in(html, own_host)], False
    if not emails:
        links = re.findall(r'href=["\']([^"\'#]+)["\']', html, re.I)
        seen = set()
        for href in links:
            try:
                full = urllib.parse.urljoin(final, href)
                if leadnorm.host_of(full) != final_host or full in seen or not CONTACT_HINT.search(href):
                    continue
                if time.monotonic() - started > SITE_SECONDS:
                    break                          # a slow site: its home page is enough (SITE_SECONDS says why)
                if not robots(full):
                    continue
            except ValueError:
                continue                           # a malformed link ("https://x.com]/contact"): skipped, not fatal
            seen.add(full)
            f2, h2 = fetch(full)
            missed = missed or not (f2 or proved(h2))
            if f2:
                out["pages"] += 1
                htmls.append(h2)
                page_of[f2] = h2
                emails.extend((e, f2) for e in emails_in(h2, own_host))
            if emails or len(seen) >= 2:
                break
    out["read_again"] = missed and not emails       # the email may be on the page that did not answer
    spare, refused = None, 0
    for e, src in emails[:ask.most_emails] if ask else emails:
        status = mx_status(e.split("@", 1)[1]) if check_mx else "ok"
        if status == "no mail":
            continue
        note = ask.email(rec, e, src, page_of[src], facts["phone"]) if ask else ""
        refused += note == "refused"
        if note != "refused":
            unsure = "" if status == "ok" else " (mail server not confirmed)"
            found = {"email": e, "email_source": "website %s%s%s" % (leadnorm.strip_tracking(src), unsure,
                                                                     "; " + note if note else "")}
            if not note:
                out.update(found)
                break
            spare = spare or found
    if not out["email"]:
        out.update(spare or {})
    if refused and not out["email"]:
        out["notes"].append("the only email on its website looks like another company's, so it was left out (AI check)")
    out["facebook"] = next((fb for fb in (facebook_page(h) for h in htmls) if fb), "")
    out["html"] = "\n".join(htmls)
    out["text"] = "\n".join(visible_text(h) for h in htmls).lower()
    if want_links:
        out["links"] = list(dict.fromkeys(x for page, h in page_of.items() for x in links_in(h, page)))
    return out
