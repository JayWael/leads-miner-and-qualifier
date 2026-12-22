"""The one list of output columns, and the rules that decide whether two records are the same business.

WHY THIS IS ITS OWN MODULE
--------------------------
The sweep, the known-business gate, the validator, the sheet writer and the Apps Script all have to agree on what
"the same business" means and on what each column holds. A second copy of the column list drifts from the first
sooner or later, and then one step writes emails into the phone column of every row it touches. So:

* `COLUMNS` is the master copy. `apps-script/Code.gs` and `templates/leads-template.xlsx` are checked against it
  by the self-test, and the sheet's header is checked against it before every write.
* Columns are only ever ADDED at the end. Moving one would shift every existing row in a user's sheet.
* A business's identity is, in order of trust: Google's permanent place id, then its phone number in
  international form, then its normalised name plus street. Name alone is never an identity: two branches of
  one business share a name and are two leads.
"""
import functools
import re
import unicodedata

COLUMNS = [
    "Business Name",
    "Category",
    "Phone",
    "Phone (international)",
    "Email",
    "Website",
    "Street",
    "City",
    "Region",
    "Postal Code",
    "Country",
    "Rating",
    "Reviews",
    "Hours Closed / Week",
    "Review Signal",
    "Review Quote",
    "Google Ads",
    "Facebook Ads",
    "Facebook Page",
    "Hiring",
    "Website Signals",
    "Signals Found",
    "Flags",
    "Google Maps Link",
    "Email Source",
    "Found On",
    "Place ID",
]
IDX = {name: i for i, name in enumerate(COLUMNS)}

# Columns written as numbers (so a sheet can sort them). Everything else is written as plain text: a phone
# number like "+441614960000" typed into a sheet as a number loses its "+" and stops matching anything.
NUMBER_COLUMNS = {"Rating", "Reviews", "Hours Closed / Week", "Review Signal", "Signals Found"}

# What a column means when it is blank, said once here and repeated in the template's notes row:
# blank = never checked. "0" or "No ..." = checked, nothing found. Mixing the two hides leads nobody looked at.
BLANK_MEANS_NOT_CHECKED = {"Review Signal", "Review Quote", "Google Ads", "Facebook Ads", "Hiring",
                           "Website Signals"}


def empty_row():
    return {c: "" for c in COLUMNS}


# Characters an Excel file cannot hold (a stray vertical tab in a review, say): its writer refuses the whole save,
# after everything was paid for, or, for the last two, writes a file that nothing can open. Tab and line breaks are
# fine.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def row_values(row):
    """A row dict as a list in column order (numbers stay numbers)."""
    out = []
    for c in COLUMNS:
        v = row.get(c, "")
        out.append("" if v is None else _CONTROL.sub(" ", v) if isinstance(v, str) else v)
    return out


# --- normalisers ----------------------------------------------------------------------------------------

# Invisible characters Google copies into names and advertiser names: soft hyphen, combining grapheme joiner,
# zero-width spaces and joiners, left-to-right/right-to-left marks, word joiner, byte-order mark. Written as escapes
# so the source shows exactly what it contains (raw direction marks in code can hide what it does).
INVISIBLE = "[\u00ad\u034f\u200b-\u200f\u2060\ufeff]"


def clean_text(s):
    """Strip invisible characters Google sometimes copies into names (zero-width joiners, soft hyphens)."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = re.sub(INVISIBLE, "", s)
    return re.sub(r"\s+", " ", s).strip()


def ascii_digits(text):
    """Every decimal digit as 0-9. WHY: Arabic, Persian, Urdu, Hindi
    and Bengali pages often write phone numbers in their own digits (٠٤ ١٢٣ ٤٥٦٧). Python's \\d matches those, but they
    never equal "04 123 4567", so a business's own website was dropped as "another business's site"."""
    return "".join(str(unicodedata.decimal(ch)) if ch > "\x7f" and unicodedata.decimal(ch, None) is not None else ch
                   for ch in str(text or ""))


def phone_international(value):
    """'+44 161 496 0000' -> '+441614960000'. '' when it is not a plausible international number (8-15 digits)."""
    s = ascii_digits(value).strip()
    if not s.startswith("+"):
        return ""
    digits = re.sub(r"\D", "", s)
    return "+" + digits if 8 <= len(digits) <= 15 else ""


def phone_tail(value, n=8):
    """The last n digits of any phone text: enough to match the same number written two ways."""
    digits = re.sub(r"\D", "", ascii_digits(value))
    return digits[-n:] if len(digits) >= n else ""


_BIZ_SUFFIXES = {"inc", "llc", "ltd", "limited", "co", "corp", "company", "gmbh", "sarl", "srl", "bv", "plc",
                 "pty", "sa", "ag", "oy", "ab", "as", "kg", "the", "and"}


# The four cached functions below are pure (same text in, same text out) and run several times per place: the rules,
# the chain counts and the known-business gate each ask again. Each cache holds at most 100,000 short strings.
@functools.lru_cache(maxsize=100000)
def name_key(name):
    """'The Grind Gym Ltd.' and 'grind gym' meet. Used for chain detection and the name+street identity."""
    return " ".join(w for w in _plain_words(name) if w not in _BIZ_SUFFIXES)


def _plain_words(name):
    s = clean_text(name).lower().replace("&", " and ")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^\w ]", " ", s).split()


@functools.lru_cache(maxsize=100000)
def chain_name(name):
    """name_key without a trailing branch word: in Japanese, Chinese and Korean, branches are named "<brand> <place>店"
    (or 점), so "さくら亭 千日前店" and "さくら亭 京橋駅前店" are one chain. WHY: without it, each branch of such a
    chain counts as a single business. Checked on 589 real places from seven countries: only names that end in a
    branch word changed."""
    words = name_key(name).split()
    if len(words) >= 2 and re.search("[\u5e97\uc810]$", words[-1]):
        words = words[:-1]
    return " ".join(words)


def street_key(street):
    s = clean_text(street).lower()
    s = re.sub(r"[^\w ]", " ", s)
    return " ".join(s.split())


def identities(place_id="", phone="", name="", street=""):
    """Every identity a record has, strongest first."""
    out = []
    if place_id:
        out.append("id:" + place_id)
    intl = phone_international(phone)
    if intl:
        out.append("tel:" + intl)
    if name_key(name) and street_key(street):
        out.append("ns:%s|%s" % (name_key(name), street_key(street)))
    return out


@functools.lru_cache(maxsize=100000)
def host_of(url):
    """'https://www.Example.co.uk/menu' -> 'example.co.uk'."""
    s = str(url or "").strip().lower()
    s = re.sub(r"^[a-z]+://", "", s)
    s = s.split("/")[0].split("?")[0].split("#")[0].split(":")[0]
    return s[4:] if s.startswith("www.") else s


def carries_brand(name, host):
    """Does the business name carry the website's own name ("Example Gym Leeds" on examplegym.com)? Then the site is
    its own or its chain's. Compared with and without "the" and "and", which name_key drops: "The Example Leeds" is
    on theexample.com. Not with "company" or "limited": every "... Company" would carry the brand of a site builder
    named company.example."""
    brand = site_brand(host)
    with_the = "".join(w for w in _plain_words(name) if w in ("the", "and") or w not in _BIZ_SUFFIXES)
    return brand in name_key(name).replace(" ", "") or brand in with_the


TRACKING_PARAM = re.compile(r"^(utm_[a-z_]*|gclid|gbraid|wbraid|fbclid|msclkid|yclid|igshid|mc_cid|mc_eid|_hsenc"
                            r"|_hsmi|srsltid)$", re.I)


def strip_tracking(url):
    """Drop advertising and analytics tags from a web address and keep everything else (some sites need their own
    ?page_id=...). Google listings often carry "?utm_source=MyBusiness&utm_medium=...&utm_term=..." on the website,
    and the Website cell is something a salesperson reads or pastes."""
    s = str(url or "")
    if "?" not in s:
        return s
    base, _, rest = s.partition("?")
    query, hash_mark, fragment = rest.partition("#")
    kept = [p for p in query.split("&") if p and not TRACKING_PARAM.match(p.split("=", 1)[0])]
    return base + ("?" + "&".join(kept) if kept else "") + hash_mark + fragment


@functools.lru_cache(maxsize=100000)
def normalise_url(url):
    """Give a scheme to a bare 'example.com' (Google listings carry some websites without one), and return ''
    for anything that is not a web address. WHY: Python's URL opener also opens file:// addresses, which read files
    on the user's PC (a key file, say); a business's listed website must never point the miner at the user's disk.
    (A finding of the security linter Bandit.)"""
    s = str(url or "").strip()
    if not s:
        return ""
    m = re.match(r"^([a-z][a-z0-9+.-]*)://", s, re.I)
    if m:
        # The scheme is lower-cased: code after this compares "http://" exactly, and a careless fix would read
        # "HTTP://shop.example" as "http://hop.example".
        return m.group(1).lower() + s[m.end(1):] if m.group(1).lower() in ("http", "https") else ""
    if re.match(r"^(javascript|data|file|mailto|tel|ftp):", s, re.I):
        return ""
    return "https://" + s


def site_domain(host):
    """The main domain: 'clubs.fitexample.com' -> 'fitexample.com', 'shop.example.co.uk' ->
    'example.co.uk'. Branch pages often sit on a subdomain of the chain's one domain."""
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ("co", "com", "org", "net", "ac", "gov", "edu"):
        return ".".join(labels[-3:])            # example.co.uk, example.com.au
    return ".".join(labels[-2:])


def site_brand(host):
    """The website's own name: 'clubs.fitexample.com' -> 'fitexample', 'sunny-sportexample.fr' -> 'sunny' (the
    first word of a hyphenated name, when it is long enough to mean something)."""
    label = site_domain(host).split(".")[0]
    first = label.split("-")[0]
    return first if len(first) >= 4 else label.replace("-", "")
