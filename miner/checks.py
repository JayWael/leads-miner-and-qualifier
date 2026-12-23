"""The AI checks: questions about a business that Jev (jev.py) answers, each one optional. Four are built in: is it the
kind of business the user wants, which kind exactly, is the website its own, is the email its own. The user's own agent
adds any others in settings.json, as plain words (docs/IDEAL-CUSTOMER.md is its guide).

WHY AN AI HERE, WHEN THERE ARE RULES
------------------------------------
Web data trusted as it comes is the biggest source of wrong rows, and a rule or a word list only catches the kind of
mistake somebody has already seen. "Is this shop a branch of a big chain?" needs a list of every chain in every country,
or somebody who has heard of it. These are questions with a few possible answers, which is what Jev does: it picks one
of the answers it is given, so it cannot invent an email, a name or a kind of business.

WHY THE OTHER CHECKS ARE THE USER'S OWN
---------------------------------------
What makes a good customer differs for every seller: "takes group bookings" matters to one and means nothing to the
next. So nothing like that is built in. A check is a question, its answers and what to do with each: data in the settings,
not code, so a new version of the miner never collides with it.

THE RULES STAY, AND JEV ONLY GETS WHAT THEY CANNOT SETTLE
---------------------------------------------------------
* A page that shows the business's own phone number is its own page: nobody is asked.
* Without an answer (no key, no budget left, Jev down) every decision is the one the rules make without Jev.
* An answer counts only above a confidence that was measured on real businesses (docs/DECISIONS.md, part 6). Below it
  the rules decide. A business left out by mistake is a lead the user never sees, so that bar is set where nearly no
  wanted business is lost, and every place left out is named in the run record.
* What code can check, code checks: whether a page shows this phone, this town and this name. Jev gets the result as a
  plain sentence, because it compares numbers and names badly by itself.

HOW THE QUESTIONS ARE WORDED
----------------------------
As in the review question: one plain sentence for each answer, ending in a "Not when..." that names the answer it gets
confused with. Nothing about any trade or country is built in: the kinds of business and the buyers are the user's own
words from settings.json. The answer that changes nothing comes first, because Jev leans to the first one.
"""
import collections
import hashlib
import json
import re
import threading

from . import common, costs, jev, leadnorm, screener, website

Question = collections.namedtuple("Question", "ask options")
NO_ANSWER = (None, 0.0)

MAX_TEXT = 900                  # characters of a page or around an email: more text makes Jev less sure, not more

# --- 1. is this the kind of business the user wants? --------------------------------------------------------------
FITS = ("A seller is looking for businesses of these kinds: {kinds}. The seller's words for the buyers: {buyers} This "
        "place came up in the search. Decide what it is.")
FITS_OPTIONS = {
    "fits": "It is one of those kinds of business and has its own owner, or an owner with a few places. Not when it is a "
            "branch of a big chain or brand, belongs to a public body, or mainly does something else.",
    "chain": "It is a branch of a big chain, franchise or brand that has many places under one name. Not when it is a "
             "local business, also when that has two or three places.",
    "public": "It is run by a city, a government, a university, a school or a hospital. Not when a private business "
              "runs it.",
    "other": "Its main business is something else than those kinds. Not when it is one of those kinds and offers other "
             "things too.",
}
FITS_ANY_OWNER = ("It is one of those kinds of business, whoever owns it. Not when it mainly does something else or "
                  "belongs to a public body.")
FITS_NOT_WANTED = ("It is one of the places the seller does not want: {not_buyers}. Not when that is only a small part of "
                   "what it does, or when nothing here says so.")
FITS_WHY = {"chain": "looks like a branch of a big chain", "public": "looks like a public body's place",
            "other": "looks like another kind of business", "not_wanted": "looks like a kind you do not want"}
FITS_SURE = 0.7
NOT_WANTED_SURE = 0.6          # lower: these are the user's own words, and with this answer there Jev is less sure of each

# --- 2. which of the user's kinds is it? --------------------------------------------------------------------------
KIND = ("This is a local business. Decide which kind it is, from its name, from how Google files it and from how its "
        "website presents it.")
KIND_OPTION = "Its main business is: {kind}. Not when that is only a part of what it does and another answer says it better."
KIND_SURE = 0.7

# --- 3. whose website is it? --------------------------------------------------------------------------------------
SITE = "This web page was reached from a local business's listing on Google. Decide whose website it is."
SITE_OPTIONS = {
    "own": "It is this business's own website. Not when it is a chain's site about many places, the site of a business "
           "with the same name elsewhere, a directory, or a dead or unrelated page.",
    "chain": "It is the website of a chain, group or brand that this business is one place of. Not when the page is only "
             "about this one business.",
    "other_business": "It is the website of a different business, often with a similar or the same name, in another town "
                      "or country. Not when the page shows this business's phone number or street.",
    "directory": "It is a directory, review, booking or marketplace site that lists many businesses. Not when it is a "
                 "business's own site.",
    "dead": "The address is parked, for sale, expired or suspended, or now shows something that has nothing to do with "
            "the business. Not when it is a working website of a business of this kind.",
    "unclear": "The page does not show enough to tell whose site it is. Not when another answer fits.",
}
SITE_WHY = {"directory": "the listed website looks like a directory's or booking site's page",
            "dead": "the website's address now shows something else (parked, expired or taken over)",
            "other_business": "the listed website looks like another business's"}
SITE_SURE = 0.7                 # to let a website go that the rules would keep
SITE_KEEP_SURE = 0.9            # to keep one the rules would let go: a wrong website in a row is worse than none

# --- 4. whose email is it? ----------------------------------------------------------------------------------------
EMAIL = "An email address was found while looking for the contact email of one local business. Decide whose it is."
EMAIL_OPTIONS = {
    "own": "It is this business's own contact address, which customers use to reach it. Not when the text shows that it "
           "belongs to a head office, another business, the website's maker or a directory.",
    "head_office": "It is the head office or customer service address of a chain or franchise that this business belongs "
                   "to. Not when the address is clearly for this one place.",
    "other_place": "It is the address of another place of the same business, in another street or town. Not when it is for "
                   "this place or shared by all of them.",
    "group": "It is one mailbox shared by a few places of the same owner. Not when it is a big chain's head office, or "
             "only this business's address.",
    "other_business": "It belongs to another business: one with a similar name elsewhere, a supplier, a partner or an "
                      "unrelated company. Not when the text ties it to this business.",
    "vendor": "It belongs to whoever built or hosts the website, to a directory, or it is an example that was never "
              "filled in. Not when it is a business's own address.",
    "unclear": "The text does not show whose address it is. Not when another answer fits.",
}
EMAIL_REFUSED = {"other_business", "vendor"}
# These still reach the same company, so they are used, with a note, when the page has nothing better.
EMAIL_SPARE = {"head_office": "looks like the head office's address", "other_place": "looks like another branch's address"}
EMAIL_SURE = 0.7
MAX_EMAILS = 3                  # addresses of one page that are asked about; nearly every page has one or two

FREE_MAILBOXES = frozenset((
    "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "msn.com", "aol.com",
    "icloud.com", "me.com", "gmx.de", "gmx.net", "web.de", "t-online.de", "libero.it", "virgilio.it", "tiscali.it",
    "orange.fr", "wanadoo.fr", "free.fr", "laposte.net", "btinternet.com", "comcast.net", "att.net", "sbcglobal.net",
    "bellsouth.net", "ziggo.nl", "kpnmail.nl", "telefonica.net", "yahoo.co.jp", "qq.com", "163.com", "mail.ru"))

OWN_SURE = 0.7                  # for a check of the user's own that names no number
OWN_TEXT = 1500                 # characters of a website it reads (when it names no words to look for)
ACTIONS = ("sign", "note", "leave_out")
MARK = " (AI check)"            # ends every reason and note that comes from here, so the user knows where it is from


# --- the settings -------------------------------------------------------------------------------------------------

BUILT_IN = ("business", "category", "website", "email")


def own_checks(settings, only_on=True):
    """The user's own checks, every field filled in."""
    out = []
    for c in settings["checks"].get("own") or []:
        if c.get("on") or not only_on:
            out.append({"on": False, "looks_at": "listing", "words": [], "sure": OWN_SURE, "do": {}, **c})
    return out


def switched_on(settings):
    """The names of the checks that are on: Jev's key and budget are needed when there is any."""
    return [n for n in BUILT_IN if settings["checks"].get(n) is True] + [c["name"] for c in own_checks(settings)]


def problems(settings):
    """What is wrong with the `checks` section, in plain English (settings.problems adds it to its list)."""
    def text(v):
        return isinstance(v, str) and bool(v.strip())
    out, seen, own = [], set(), settings["checks"].get("own")
    if not isinstance(own, list) or not all(isinstance(c, dict) for c in own):
        return ["checks.own must be a list of checks (docs/IDEAL-CUSTOMER.md shows one)"]
    for c in own:
        name = c.get("name") if text(c.get("name")) else "without a name"
        say = "the check %r in checks.own " % name
        answers, do = c.get("answers"), c.get("do")
        if not text(c.get("name")) or len(name) > 60 or name.lower() in seen or name.lower() in BUILT_IN:
            out.append(say + "needs a short name that no other check has")
        seen.add(name.lower())
        if c.get("looks_at", "listing") not in ("listing", "website"):
            out.append(say + "needs looks_at = listing or website")
        if not text(c.get("question")):
            out.append(say + "needs a question")
        if not isinstance(answers, dict) or not 2 <= len(answers) <= 20 or not all(text(v) for v in answers.values()):
            out.append(say + "needs 2 to 20 answers, each with a sentence that says when it fits")
        elif not isinstance(do, dict) or not do or not all(a in answers and w in ACTIONS for a, w in do.items()):
            out.append(say + "needs a do for at least one of its answers: sign, note or leave_out")
        sure, words = c.get("sure", OWN_SURE), c.get("words", [])
        if isinstance(sure, bool) or not isinstance(sure, (int, float)) or not 0 < sure <= 1:
            out.append(say + "needs sure = a number above 0, up to 1")
        if not isinstance(words, list) or not all(text(w) for w in words):
            out.append(say + "needs words = a list of words in quotes, or none")
    if not out and switched_on(settings) and float(settings["budgets"]["jev_monthly_usd"] or 0) <= 0:
        out.append("the AI checks are paid (a tiny amount): set budgets.jev_monthly_usd to the most they may cost a month, "
                   "or switch them off")
    return out


def leaves_out(check):
    return "leave_out" in check["do"].values()


def gate_rules(settings):
    """A fingerprint of every check that can leave a business out, or None when none is on. Part of sweep.rules_key: with
    another question the places left out by the old one get a new chance."""
    own = [c for c in own_checks(settings) if leaves_out(c)]
    if settings["checks"].get("business") is not True and not own:
        return None
    wording = business_question(settings) if settings["checks"].get("business") is True else None
    blob = json.dumps([jev.MODEL, wording, own], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


# --- what Jev is shown --------------------------------------------------------------------------------------------

def kinds_of(settings):
    return list(dict.fromkeys(k for k in (c.get("label") or c.get("query") for c in settings["categories"]) if k))


def one_of(kinds):
    """"Gym, Yoga studio or Pilates studio"."""
    return " or ".join([", ".join(kinds[:-1]), kinds[-1]] if len(kinds) > 1 else kinds)


def yes(value):
    return "yes" if value else "no"


def sentence(text):
    return text.strip().rstrip(". ") + "."


def business_question(settings):
    options, offer = dict(FITS_OPTIONS), settings["offer"]
    if not int(settings["leads"].get("chain_min_places") or 0):    # the user's own setting: branches of chains are welcome
        options.pop("chain")
        options["fits"] = FITS_ANY_OWNER
    if (offer.get("not_buyers") or "").strip():
        options["not_wanted"] = FITS_NOT_WANTED.format(not_buyers=offer["not_buyers"].strip().rstrip(". "))
    kinds = one_of(kinds_of(settings))
    return Question(FITS.format(kinds=kinds, buyers=sentence(offer.get("buyers") or kinds)), options)


def own_question(check):
    return Question(sentence(check["question"]), check["answers"])


def listing(rec):
    """What Google says about a business, as plain lines."""
    types = [t.replace("_", " ") for t in dict.fromkeys([rec.get("primary_type")] + list(rec.get("types") or []))
             if t and t not in ("point_of_interest", "establishment", "service", "store")]
    host = leadnorm.host_of(leadnorm.normalise_url(rec.get("website")))
    return "Name: %s\nPlace: %s\nGoogle files it as: %s\nWebsite: %s" % (
        rec.get("name", ""), ", ".join(str(rec[k]) for k in ("street", "city", "country") if rec.get(k)) or "unknown",
        ", ".join(types[:6]) or "unknown", host or "none")


def listing_with_numbers(rec):
    """The same for the user's own checks, with what a seller also looks at on Google."""
    return "%s\nRating on Google: %s, from %s reviews" % (listing(rec), rec.get("rating") or "none",
                                                         int(rec.get("reviews") or 0))


def titles(heading):
    return "Website title: %s\nWebsite description: %s" % (heading[0] or "none", heading[1] or "none")


def passages(text, words, most=OWN_TEXT):
    """The parts of a website's text around these words, or '' when it has none of them.

    WHY: a long page makes Jev less sure, and most of it is menus. The words are the free filter, as for the reviews:
    a website without them is not asked about at all."""
    spots = sorted(m.start() for w in words for m in re.finditer(r"(?<!\w)" + re.escape(w.lower()), text.lower()))
    out, end = [], 0
    for at in spots:
        if at < end:
            continue
        start, end = max(end, at - 150), at + 250
        out.append(text[start:end].strip())
        if sum(len(x) for x in out) >= most:
            break
    return " ... ".join(out)[:most]


MAX_LINKS = 8                   # links and buttons a check is shown


def links_with(links, words, most=MAX_LINKS):
    """The links and buttons (website.links_in) with one of these words in their name or their address."""
    starts = [re.compile(r"(?<!\w)" + re.escape(w.lower())) for w in words]
    return [x for x in links if any(p.search(x.lower()) for p in starts)][:most]


def own_state(rec, check, heading=("", ""), text="", links=()):
    """What Jev is shown for a check of the user's own; '' when the website has none of the check's words."""
    if check["looks_at"] == "listing":
        return listing_with_numbers(rec)
    part = passages(text, check["words"]) if check["words"] else text[:OWN_TEXT]
    buttons = links_with(links, check["words"])
    if check["words"] and not part and not buttons:
        return ""
    return "%s\n%s\nFrom the website: \"%s\"%s" % (listing_with_numbers(rec), titles(heading), part,
                                                 "\nLinks and buttons there: %s." % "; ".join(buttons) if buttons else "")


def fact_lines(facts, rec):
    """What code checked on the page (website.page_facts), in sentences."""
    words, town = facts["words"], rec.get("city") or ""
    name = ("the business's name has no word of its own to look for" if facts["name"] is None else
            "it shows these words of the business's name (%s): %s" % (", ".join(words), ", ".join(facts["name"]) or "none"))
    return ("Checked by the program: the page shows this business's phone number: %s. Of the name, %s. It names the "
            "business's town (%s): %s. Other phone numbers on the page: %s." % (
                yes(facts["phone"]), name, town or "unknown", yes(facts["town"]), ", ".join(facts["others"]) or "none"))


# --- asking -------------------------------------------------------------------------------------------------------

class Checks(jev.Jev):
    """The checks the user switched on, for one run. Every method gives its "no opinion" when its check is off or Jev does
    not answer, so a caller needs no other way out. Never raises for an outside failure."""

    # A website reader waits here, and a site has a time limit (run.SITE_HARD_SECONDS): so fewer and shorter tries than
    # the review screener makes. An unanswered question costs one opinion, and the rules decide.
    waits, timeout = (0, 2), 10
    most_emails = MAX_EMAILS
    MAX_MISSED = 5              # questions in a row without an answer: Jev is down, so the rest of the run goes without

    def __init__(self, key, settings):
        super().__init__(key, settings["budgets"].get("jev_monthly_usd"))
        self.on = {n for n in BUILT_IN if settings["checks"].get(n) is True}
        self.own = own_checks(settings)
        self.kinds = kinds_of(settings)
        self.fits = business_question(settings)
        self.common_words = {w for c in settings["categories"] for t in (c.get("label"), c.get("query"),
                             (c.get("included_type") or "").replace("_", " ")) for w in leadnorm.name_key(t or "").split()}
        self.problem, self.unanswered, self._missed = "", 0, 0
        self.answers = {}                          # {own check: {answer: how often}}, for the run record
        self._tally = threading.Lock()
        self._listed = {}                          # place id -> what the own checks of its listing found

    def ask(self, state, questions):
        """{name: (the answer's name, how sure Jev is, 0 to 1)} for `questions` = {name: Question} about one text."""
        ids = {str(i): name for i, name in enumerate(questions, 1)}
        names = {i: list(questions[name].options) for i, name in ids.items()}

        def read(data):
            out = {}
            for i, name in ids.items():
                n, sure = int(data["answers"][i]["choice"]), float(data["answers"][i]["confidence"])
                if not 1 <= n <= len(names[i]) or not 0 <= sure <= 1:
                    raise ValueError("an answer that was not on the list")
                out[name] = names[i][n - 1], sure
            return out
        try:
            # Numbered, not named: an answer can be any text in any alphabet.
            got = self.decide(state, {i: {"type": "choice", "instructions": questions[name].ask, "criteria": {
                str(n): questions[name].options[o] for n, o in enumerate(names[i], 1)}} for i, name in ids.items()}, read)
        except (screener.ScreenerUnavailable, screener.BatchFailed, costs.Damaged) as exc:
            with self._tally:
                self.unanswered += len(ids)
                self._missed += 1
                self.problem = self.problem or common.redact(exc)
                if self.refused or self._missed >= self.MAX_MISSED:
                    self._stop.set()
            return {name: NO_ANSWER for name in questions}
        with self._tally:
            self._missed = 0
        return got

    def resume(self):
        """This PC's internet is back (run.read_sites): what failed on a dead line says nothing about Jev."""
        if not self.refused:
            self._missed = 0
            self._stop.clear()

    # --- the user's own checks ---

    def _own(self, state, checks):
        """{"leave_out": reason or "", "signs": [], "notes": []}: what these checks say about one business."""
        found = {"leave_out": "", "signs": [], "notes": []}
        if not checks:
            return found
        got = self.ask(state, {c["name"]: own_question(c) for c in checks})
        for c in checks:
            answer, sure = got[c["name"]]
            if answer is None:
                continue
            counted = sure >= float(c["sure"])
            with self._tally:
                tally = self.answers.setdefault(c["name"], {})
                key = answer if counted else "not sure"
                tally[key] = tally.get(key, 0) + 1
            does, says = c["do"].get(answer) if counted else None, "%s: %s%s" % (c["name"], answer, MARK)
            if does == "leave_out":
                found["leave_out"] = found["leave_out"] or says
            elif does:
                found[does + "s"].append(says)
        return found

    def by_listing(self, rec):
        """The own checks that look at the Google listing, asked once per business in a run."""
        pid = rec.get("place_id")
        if pid not in self._listed:
            self._listed[pid] = self._own(listing_with_numbers(rec), [c for c in self.own if c["looks_at"] == "listing"])
        return self._listed[pid]

    @property
    def wants_links(self):
        """Does a check need to know where the website's links lead?"""
        return any(c["looks_at"] == "website" and c["words"] for c in self.own)

    def by_website(self, rec, heading, text, links=()):
        """The own checks that look at the website, once its pages are read."""
        groups = {}                                 # checks that are shown the same text go in one request
        for c in self.own:
            state = own_state(rec, c, heading, text, links) if c["looks_at"] == "website" else ""
            if state:
                groups.setdefault(state, []).append(c)
        found = [self._own(state, group) for state, group in groups.items()]
        return {"leave_out": next((f["leave_out"] for f in found if f["leave_out"]), ""),
                "signs": [x for f in found for x in f["signs"]], "notes": [x for f in found for x in f["notes"]]}

    # --- the four built-in checks ---

    @property
    def is_gate(self):
        """Can anything here leave a business out before its website is read?"""
        return "business" in self.on or any(c["looks_at"] == "listing" and leaves_out(c) for c in self.own)

    @property
    def needs_spares(self):
        """Can a check leave a business out once its website is read? Then the run finds some places more than asked."""
        return any(c["looks_at"] == "website" and leaves_out(c) for c in self.own)

    def turn_down(self, rec):
        """'' when the place may be a lead, else why not. Asked before anything is read or paid for."""
        if "business" in self.on:
            answer, sure = self.ask(listing(rec), {"business": self.fits})["business"]
            if answer in FITS_WHY and sure >= (NOT_WANTED_SURE if answer == "not_wanted" else FITS_SURE):
                return FITS_WHY[answer] + MARK
        return self.by_listing(rec)["leave_out"]

    def category(self, rec, heading=("", "")):
        """The user's kind of business that fits best; the one it was found under when Jev is not sure."""
        found_as = rec.get("category", "")
        if "category" not in self.on or len(self.kinds) < 2:
            return found_as
        answer, sure = self.ask("%s\n%s" % (listing(rec), titles(heading)), {"kind": Question(
            KIND, {k: KIND_OPTION.format(kind=k) for k in self.kinds})})["kind"]
        return answer if answer and sure >= KIND_SURE else found_as

    def site(self, rec, url, html, text, facts, rule_says_own):
        """`facts` = website.page_facts of that page. '' = the rules decide, "keep" = it is the business's own after all, else why it is let go."""
        if "website" not in self.on or facts["phone"]:
            return ""
        heading = website.page_heading(html)
        answer, sure = self.ask("%s\n\nThe page: %s\nPage title: %s\nPage description: %s\n%s\nStart of the page: \"%s\"" % (
            listing(rec), leadnorm.strip_tracking(url), heading[0] or "none", heading[1] or "none",
            fact_lines(facts, rec), text[:MAX_TEXT]), {"site": Question(SITE, SITE_OPTIONS)})["site"]
        if rule_says_own is False:
            return "keep" if answer in ("own", "chain") and sure >= SITE_KEEP_SURE else ""
        return SITE_WHY[answer] + MARK if answer in SITE_WHY and sure >= SITE_SURE else ""

    def email(self, rec, email, url, html, shows_phone):
        """'' = use it, "refused" = somebody else's, else a note: use it only when there is nothing better."""
        if "email" not in self.on:
            return ""
        domain, host = email.split("@", 1)[1], leadnorm.site_domain(leadnorm.host_of(url))
        answer, sure = self.ask(
            "%s\n\nThe email: %s\nFound on: %s\nChecked by the program: it is at the website's own domain: %s. It is a "
            "free mailbox (Gmail and the like): %s. The website shows this business's phone number: %s.\nThe words around "
            "it: \"%s\"" % (listing(rec), email, leadnorm.strip_tracking(url),
                            yes(domain == host or domain.endswith("." + host)), yes(domain in FREE_MAILBOXES),
                            yes(shows_phone), website.text_around(html, email)[:MAX_TEXT]),
            {"email": Question(EMAIL, EMAIL_OPTIONS)})["email"]
        if answer is None or sure < EMAIL_SURE:
            return ""
        return "refused" if answer in EMAIL_REFUSED else EMAIL_SPARE[answer] + MARK if answer in EMAIL_SPARE else ""

    def summary(self):
        """For the run record."""
        return {"requests": self.calls, "usd": round(self.usd, 6), "unanswered": self.unanswered, "problem": self.problem,
                "own_answers": self.answers}


def make(settings):
    """The checks of one run, or None when the user switched none on."""
    return Checks(common.read_key("openrouter"), settings) if switched_on(settings) else None
