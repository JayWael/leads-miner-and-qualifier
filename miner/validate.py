"""Refuse provably wrong rows before anything reaches the user's sheet. Hold them back; never block the good ones.

WHY HOLD BACK, NOT REFUSE
-------------------------
Refusing the WHOLE batch for one bad cell throws good rows away with it: one website written without "https://",
or one chain's email on several branches, would block everything. So only the faulty rows are held back (with the
reason), the clean ones are written, and the whole batch is refused only when
more than 1 row in 5 is faulty, because then something upstream is broken and writing would spread it.

ERROR vs WARNING
----------------
ERROR = provably wrong (no name, a malformed phone, a directory page as the website, a placeholder email).
WARNING = suspicious but possible; reported, never blocking. Blank is never an error: a business with no email and
no website is a normal, useful lead.

A SECOND LISTING OF ONE BUSINESS IS SKIPPED, NOT HELD BACK
----------------------------------------------------------
Google often has two listings with one phone number (a shop and its mobile service, or keyword-stuffed copies).
Only the first is written; the second is named in a warning. It is not a fault: counted as one, a single copy in a
batch of 4 is "more than 1 in 5", and 3 good rows would be thrown away. The next run finds its phone already written and skips it as known.
"""
import re

from . import common, leadnorm, website

REFUSE_SHARE = 0.2
REFUSE_MIN = 2          # one faulty row is never evidence that something upstream is broken (a batch can be 3 rows)


def row_errors(row, settings):
    errs = []
    if not leadnorm.clean_text(row.get("Business Name")):
        errs.append("no business name")
    if not row.get("Place ID"):
        errs.append("no Google place id")
    phone = row.get("Phone (international)") or ""
    if phone and not re.fullmatch(r"\+\d{8,15}", phone):
        errs.append("phone %r is not an international number" % phone)
    if settings["leads"].get("require_phone", True) and not phone:
        errs.append("no phone number")
    if row.get("Reviews") not in ("", None) and not isinstance(row.get("Reviews"), int):
        errs.append("review count is not a whole number")
    if row.get("Website") and website.directory_kind(row["Website"]) in ("facebook", "directory"):
        errs.append("the website is a directory or social page (%s)" % leadnorm.host_of(row["Website"]))
    email = (row.get("Email") or "").lower()
    if email and (email in website.PLACEHOLDER_ADDRESSES or email.split("@")[-1] in website.JUNK_DOMAINS):
        errs.append("placeholder email %r" % email)
    if email and not website.EMAIL_RE.fullmatch(email):
        errs.append("email %r is not an email address" % email)
    return errs


def row_warnings(row):
    w = []
    if row.get("Email") and not row.get("Email Source"):
        w.append("email has no recorded source")
    return w


def check(rows, settings):
    """Returns (good_rows, held_back[{row, reasons}], warnings[str], refused: bool, reason: str)."""
    good, held, warnings, seen = [], [], [], {}
    emails, no_hours = {}, 0
    for r in rows:
        errs = row_errors(r, settings)
        twin = next((seen[i] for i in leadnorm.identities(r.get("Place ID"), r.get("Phone (international)"),
                                                          r.get("Business Name"), r.get("Street")) if i in seen), None)
        if twin is not None and not errs:
            warnings.append("%s: skipped, the same business as %s (same phone or place) in this run"
                            % (r["Business Name"], twin))
            continue
        if errs:
            held.append({"row": r, "reasons": errs})
            continue
        for ident in leadnorm.identities(r.get("Place ID"), r.get("Phone (international)"), r.get("Business Name"),
                                         r.get("Street")):
            seen[ident] = r["Business Name"]
        if r.get("Email"):
            emails.setdefault(r["Email"].lower(), []).append(r["Business Name"])
        warnings.extend("%s: %s" % (r["Business Name"], w) for w in row_warnings(r))
        no_hours += r.get("Hours Closed / Week") in ("", None)
        good.append(r)
    if no_hours:
        # One line, not one per business: many trades list no hours, and a warning per business would push a real
        # problem out of the report, which shows the first 8 warnings.
        warnings.append("%s no opening hours on Google, so the Hours Closed / Week cell is blank" % (
            common.count(no_hours, "lead") + (" lists" if no_hours == 1 else " list")))
    for e, names in emails.items():
        if len(names) > 1:
            warnings.append("%d rows share the email %s (%s): normal for one owner's branches, worth a glance"
                            % (len(names), e, ", ".join(names[:3])))
    if rows and len(held) >= REFUSE_MIN and len(held) / float(len(rows)) > REFUSE_SHARE:
        return [], held, warnings, True, ("%d of %d rows have provable faults (more than 1 in 5): nothing was "
                                          "written, because something upstream is broken" % (len(held), len(rows)))
    return good, held, warnings, False, ""
