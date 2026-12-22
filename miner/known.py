"""Which businesses have we already handled? The gate that stops the miner paying twice for the same business.

WHY IT RUNS FIRST
-----------------
A duplicate check that sits only at the end, in the writer, comes after every paid step: a re-run would pay to
check every business already in the sheet and then add nothing. So "have we seen this business?" is asked BEFORE
anything costs money, from two sources:

* **The output itself** (the Google Sheet, Excel file or CSV): the truth about what is already a lead.
* **The ledger** (db.py): every business a run finished with. `routed` = it reached the output; `rejected` = it
  was checked and failed a rule (asking again would only reach the same answer). A routed business stays known
  even if the user deletes its row, so a lead they removed does not quietly come back. `built` = checked but the
  run stopped before writing: deliberately NOT known, so the next run picks it up again.

Identity rules live in leadnorm.identities(), shared with the writer, so the gate and the writer cannot disagree.
Both sources are kept in the database as identities with an index, so a lookup costs the same with ten rows or a
million. The output is read in pages of READ_PAGE rows straight into that index, so memory stays flat however big
the output grows (a list of every row cost about 1 KB a row: a gigabyte at a million rows).
"""
import itertools

from . import common, db, leadnorm


def mark(records, state, reason=""):
    """Record each business's outcome. `records` are dicts with place_id, name, phone_intl, street."""
    today = common.today().isoformat()
    entries = []
    for r in records:
        pid = r.get("place_id")
        if not pid:
            continue
        old = db.ledger_get(pid) or {}
        if old.get("state") == "routed" and state != "routed":
            continue                               # a routed business never goes back to rejected or built
        if state == "routed":
            idents = leadnorm.identities(pid, r.get("phone_intl", ""), r.get("name", ""), r.get("street", ""))
        elif state == "rejected":
            idents = ["id:" + pid]                 # only this listing: a rule said no to it, not to the business
        else:
            idents = []                            # built: not known (see the header)
        entries.append((pid, state, today, r.get("name", ""), r.get("phone_intl", ""), r.get("street", ""),
                        reason or r.get("reject_reason", ""), idents))
    db.ledger_put(entries)


def forget(place_id):
    """Let a held-back or skipped business be tried again. True when it was in the ledger."""
    return db.ledger_forget(place_id)


class Known:
    """The gate. `add` names a business already in the output; `match` says where a business is known from."""

    def __init__(self):
        db.output_idents_clear()
        self.report = {}

    def add(self, source, place_id="", phone="", name="", street=""):
        db.output_idents_add([(i, source) for i in leadnorm.identities(place_id, phone, name, street)])

    def add_many(self, source, rows):
        """add() for many output rows in one write (`rows` = dicts with place_id, phone, name, street)."""
        db.output_idents_add([(i, source) for r in rows for i in leadnorm.identities(
            r.get("place_id", ""), r.get("phone", ""), r.get("name", ""), r.get("street", ""))])

    def match(self, place_id="", phone="", name="", street=""):
        idents = leadnorm.identities(place_id, phone, name, street)
        found = db.output_match(idents)
        if found:
            return found
        e = db.ledger_match(idents)
        if not e:
            return ""
        if e["state"] == "routed":
            return "added by an earlier run"
        return "checked before and skipped (%s)" % (e.get("reason") or "a rule")

    def count_written(self, records):
        """How many of these places are in the user's output (the skipped ones are known too, but are no leads)."""
        whys = [self.match(r["place_id"], r.get("phone_intl"), r.get("name"), r.get("street")) for r in records]
        return sum(1 for why in whys if why and not why.startswith("checked before"))


READ_PAGE = 5000


def load(output):
    """Build the gate from the output's existing rows and the ledger. Raises when the output cannot be read:
    if we cannot tell which businesses are known, we must not start buying data about businesses."""
    known = Known()
    rows, source = iter(output.iter_keys()), "already in your %s" % output.label
    n = 0
    while True:
        page = list(itertools.islice(rows, READ_PAGE))
        if not page:
            break
        known.add_many(source, page)
        n += len(page)
    counts = {"routed": 0, "rejected": 0, "built": 0}
    counts.update(db.ledger_counts())
    known.report = {"rows_in_output": n, "ledger": counts}
    return known
