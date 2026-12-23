"""Leadvark's memory on disk: one SQLite file, data/miner.db (its name from before the tool was called Leadvark: a new
name would leave everything a user's copy remembers behind in the old file).

WHAT IS IN IT
-------------
* `places`: every place Google returned (the free answer is kept, so a place is never bought twice), with the
  free rules' last verdict on it.
* `squares` and `areas`: the map squares already searched, per category, and each area's map box (sweep.py).
* `ledger`: every business a run finished with: routed (it reached the output), rejected, or built (known.py).
* `ledger_idents` and the temporary `output_idents`: the identities (place id, phone, name + street) of the ledger
  and of the rows already in the output, so "have we seen this business?" is one indexed lookup.
* `screened`: the AI screener's answers, so a review is never sent twice (reviews.py).
* `file_keys`: the business identities read from each Excel file, with the file's size and date, so a file that
  has not changed is not read again (output.py).

WHY SQLITE, NOT JSON FILES
--------------------------
A JSON file must be read whole, held whole in memory and written whole. At a few hundred leads a day that is fine.
At thousands a day the place store passes a million records: on a test store of only 20,000 places, one save took
7 seconds and one scan of the candidates 3.7 seconds, and the sweep did both after every map square. SQLite is part
of Python (nothing to install), reads and writes one record at a time, keeps almost nothing in memory, and a crash
or power cut mid-write leaves the last complete state.

Rules for callers: use it from the main thread only (the website and AI threads never touch it), and group writes
that belong together in `with transaction():`.
"""
import json
import os
import sqlite3
import threading

from . import common

SCHEMA = """
CREATE TABLE IF NOT EXISTS places (
    place_id TEXT PRIMARY KEY,
    category_key TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    chain_name TEXT NOT NULL DEFAULT '',
    site_key TEXT NOT NULL DEFAULT '',
    shared_domain TEXT NOT NULL DEFAULT '',   -- website.shared_domain_of: '' = cannot be a shared site
    verdict TEXT,                  -- NULL = not checked against the current rules
    verdict_rules TEXT NOT NULL DEFAULT '',
    rec TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS places_by_category ON places (category_key, verdict_rules, verdict);
CREATE INDEX IF NOT EXISTS places_by_chain_name ON places (chain_name);
CREATE INDEX IF NOT EXISTS places_by_site_key ON places (site_key);
CREATE INDEX IF NOT EXISTS places_by_shared_domain ON places (shared_domain);
-- How many stored places carry each name word (website.learn_shared_sites_from_store): counted as places are first
-- stored, so the shared-site check never reads every place's name.
CREATE TABLE IF NOT EXISTS name_words (word TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS squares (
    category_key TEXT NOT NULL,
    sq_id TEXT NOT NULL,
    info TEXT NOT NULL,
    PRIMARY KEY (category_key, sq_id)
);
CREATE TABLE IF NOT EXISTS areas (name TEXT PRIMARY KEY, info TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ledger (
    place_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    date TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    street TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ledger_idents (ident TEXT PRIMARY KEY, place_id TEXT NOT NULL);
-- Without it, replacing one business's identities reads the whole table: thousands of businesses times tens of
-- thousands of identities on a big run.
CREATE INDEX IF NOT EXISTS ledger_idents_by_place ON ledger_idents (place_id);
CREATE TABLE IF NOT EXISTS screened (key TEXT PRIMARY KEY, value TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS file_keys (path TEXT PRIMARY KEY, sig TEXT NOT NULL, keys TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS screened_by_date ON screened (at);
"""

_CONNS = {}
_LOCK = threading.RLock()        # re-entrant: the first connect() imports old files through connect()


def path():
    # Not common.data_dir(): that creates the folder on every call, and this runs on every query.
    return os.path.join(common.home(), "data", "miner.db")


SAVED = "FULL"                  # when a change counts as saved (connect says why); the tests switch it off for speed


def connect():
    """The open connection for the current data folder (one per folder: the tests change it per test)."""
    p = path()
    with _LOCK:
        conn = _CONNS.get(p)
        if conn is None:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            conn = sqlite3.connect(p, timeout=30, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            # WAL: a reader never waits for a writer, and a crash mid-write cannot damage the file. FULL: a finished
            # change is on the disk, power cut or not. The faster NORMAL can lose the last few changes, and here
            # those are squares already paid for and leads already written.
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=" + SAVED)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(places)")}
            if cols and "shared_domain" not in cols:
                # A database from a build before this column: the column is added empty, and user_version 1 asks
                # for a one-time fill of it and of name_words (sweep.backfill_store_keys, at the next run).
                conn.execute("ALTER TABLE places ADD COLUMN shared_domain TEXT NOT NULL DEFAULT ''")
                conn.execute("PRAGMA user_version = 1")
            conn.executescript(SCHEMA)
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS output_idents (ident TEXT PRIMARY KEY, source TEXT)")
            _CONNS[p] = conn
        return conn


def close_all():
    """Close every connection (the tests call it before deleting their temporary folder)."""
    with _LOCK:
        for conn in _CONNS.values():
            conn.close()
        _CONNS.clear()


def _marks(values):
    """"?,?,?" for an IN list. Only question marks go into the query text; the values themselves are always passed
    separately, so SQLite never reads them as SQL. (Bandit's B608 sees the % and cannot tell: hence the nosec.)"""
    return ",".join("?" * len(values))


class transaction:  # noqa: N801  (used as `with db.transaction():`, like a function)
    """One all-or-nothing group of writes. Nested uses join the outer one."""
    _depth = 0

    def __enter__(self):
        if transaction._depth == 0:
            connect().execute("BEGIN")
        transaction._depth += 1
        return self

    def __exit__(self, kind, _value, _traceback):
        transaction._depth -= 1
        if transaction._depth == 0:
            connect().execute("ROLLBACK" if kind else "COMMIT")
        return False


# --- places ------------------------------------------------------------------------------------------------

def put_places(items):
    """Insert or replace places. `items` = [(record, keys)], keys from filters.store_keys (chain_name, site_key,
    shared_domain, name_words). A replaced place keeps its first_seen date and is checked again against the rules
    (its verdict is cleared). Name words are counted only for a place stored for the first time; a renamed place
    leaves its old words counted, a drift too small to change which word is a trade's."""
    conn = connect()
    with transaction():
        for rec, keys in items:
            old = conn.execute("SELECT rec FROM places WHERE place_id=?", (rec["place_id"],)).fetchone()
            if old:
                rec["first_seen"] = json.loads(old["rec"]).get("first_seen", rec.get("first_seen"))
            else:
                conn.executemany("INSERT INTO name_words (word, n) VALUES (?, 1) "
                                 "ON CONFLICT(word) DO UPDATE SET n = n + 1", [(w,) for w in keys["name_words"]])
            conn.execute("INSERT OR REPLACE INTO places (place_id, category_key, name, website, chain_name, site_key,"
                         " shared_domain, rec) VALUES (?,?,?,?,?,?,?,?)",
                         (rec["place_id"], rec.get("category_key") or "", rec.get("name") or "",
                          rec.get("website") or "", keys["chain_name"], keys["site_key"], keys["shared_domain"],
                          json.dumps(rec, ensure_ascii=False, separators=(",", ":"))))


def has_place(place_id):
    return connect().execute("SELECT 1 FROM places WHERE place_id=?", (place_id,)).fetchone() is not None


def get_places(place_ids):
    """{place_id: record} for the ids that are stored."""
    out = {}
    conn = connect()
    ids = list(place_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = "SELECT place_id, rec FROM places WHERE place_id IN (%s)" % _marks(chunk)  # nosec B608
        for row in conn.execute(q, chunk):
            out[row["place_id"]] = json.loads(row["rec"])
    return out


def count_places():
    return connect().execute("SELECT COUNT(*) FROM places").fetchone()[0]


def needs_backfill():
    """True for a database whose places predate the shared-site columns (see connect)."""
    return connect().execute("PRAGMA user_version").fetchone()[0] == 1


def iter_place_pages(size=1000):
    """Every stored place as (place_id, record), a page at a time, so a big store never sits in memory whole."""
    conn, last = connect(), 0
    while True:
        rows = conn.execute("SELECT rowid, place_id, rec FROM places WHERE rowid > ? ORDER BY rowid LIMIT ?",
                            (last, size)).fetchall()
        if not rows:
            return
        last = rows[-1]["rowid"]
        yield [(row["place_id"], json.loads(row["rec"])) for row in rows]


def set_store_keys(items):
    """Fill shared_domain and count name words for places stored before those existed. `items` = [(place_id,
    keys)] with keys from filters.store_keys."""
    with transaction():
        conn = connect()
        for pid, keys in items:
            conn.execute("UPDATE places SET shared_domain=? WHERE place_id=?", (keys["shared_domain"], pid))
            conn.executemany("INSERT INTO name_words (word, n) VALUES (?, 1) "
                             "ON CONFLICT(word) DO UPDATE SET n = n + 1", [(w,) for w in keys["name_words"]])


def clear_name_words():
    """Empty the name-word counts before a full recount (sweep.backfill_store_keys)."""
    with transaction():
        connect().execute("DELETE FROM name_words")


def backfill_done():
    connect().execute("PRAGMA user_version = 0")


def shared_domains(min_places):
    """[(main domain, places)] for every possible shared domain that at least `min_places` stored places list."""
    q = ("SELECT shared_domain, COUNT(*) AS n FROM places WHERE shared_domain != '' GROUP BY shared_domain"
         " HAVING COUNT(*) >= ?")
    return [(row[0], row[1]) for row in connect().execute(q, (min_places,))]


def places_on_domain(domain):
    """[{name, website}] of the stored places that list this main domain."""
    return [{"name": row["name"], "website": row["website"]}
            for row in connect().execute("SELECT name, website FROM places WHERE shared_domain=?", (domain,))]


def name_word_counts(words):
    """{word: stored places whose name carries it} for the words asked about."""
    out, words, conn = {}, list(words), connect()
    for i in range(0, len(words), 500):
        chunk = words[i:i + 500]
        q = "SELECT word, n FROM name_words WHERE word IN (%s)" % _marks(chunk)  # nosec B608
        out.update((row[0], row[1]) for row in conn.execute(q, chunk))
    return out


def ids_to_check(category_keys, rules, size=5000):
    """Place ids of the wanted categories that need the rules applied: never checked under `rules`, or a candidate
    last time (a candidate can become a chain or a known business at any time, so it is always checked again).

    A generator that reads a page at a time by rowid. WHY: after a rules change every stored place needs the check,
    and one list of them all takes about 84 MB per million places. The verdicts written between pages do not
    disturb it: each page starts after the last rowid read."""
    if not category_keys:
        return
    q = ("SELECT rowid, place_id FROM places WHERE rowid > ? AND category_key IN (%s) AND (verdict_rules != ? OR "
         "verdict IS NULL OR verdict = '') ORDER BY rowid LIMIT ?" % _marks(category_keys))  # nosec B608
    conn, last = connect(), 0
    while True:
        rows = conn.execute(q, [last] + list(category_keys) + [rules, size]).fetchall()
        if not rows:
            return
        last = rows[-1][0]
        for row in rows:
            yield row[1]


def verdicts(category_keys):
    """[(place id, its last verdict)] of these categories' stored places, in an order that is mixed but never changes
    (by id: Google's ids are random text)."""
    q = "SELECT place_id, verdict FROM places WHERE category_key IN (%s) ORDER BY place_id" % _marks(category_keys)  # nosec B608
    return [(row["place_id"], row["verdict"] or "") for row in connect().execute(q, list(category_keys))]


def set_verdicts(items, rules):
    """`items` = [(place_id, verdict)]; '' = a candidate."""
    with transaction():
        connect().executemany("UPDATE places SET verdict=?, verdict_rules=? WHERE place_id=?",
                              [(v, rules, pid) for pid, v in items])


def verdict_counts(category_keys, rules):
    """{verdict: places} for the places the rules turned down (the run report's "not candidates" line)."""
    if not category_keys:
        return {}
    q = ("SELECT verdict, COUNT(*) AS n FROM places WHERE category_key IN (%s) AND verdict_rules=? AND verdict != ''"
         " GROUP BY verdict" % _marks(category_keys))  # nosec B608
    return {row["verdict"]: row["n"] for row in connect().execute(q, list(category_keys) + [rules])}


def key_counts(keys):
    """{key: places} for chain names and site keys (filters.chain_counts, but only for the keys asked about)."""
    out = {}
    conn = connect()
    for k in {k for k in keys if k}:
        q = ("SELECT COUNT(*) FROM places WHERE site_key=?" if k.startswith("site:")
             else "SELECT COUNT(*) FROM places WHERE chain_name=?")
        out[k] = conn.execute(q, (k,)).fetchone()[0]
    return out


# --- squares and areas ---------------------------------------------------------------------------------------

# The only fields the square walk reads (sweep.open_squares). WHY KEEP ONLY THESE: a big area holds hundreds of
# thousands of squares, and the full record of each one costs about 1 KB in memory; these three cost a third.
SQUARE_FIELDS = ("state", "fetched_at", "split")


def load_sweep(category_keys=None):
    """{"areas": {name: info}, "squares": {category_key: {sq_id: info}}}: the squares of `category_keys` only (all
    when None). A run needs only its own categories; squares of categories the user dropped stay saved, unread."""
    conn = connect()
    state = {"version": 2, "areas": {}, "squares": {}}
    for row in conn.execute("SELECT name, info FROM areas"):
        state["areas"][row["name"]] = json.loads(row["info"])
    if category_keys is None:
        rows = conn.execute("SELECT category_key, sq_id, info FROM squares")
    else:
        keys = list(category_keys)
        if not keys:
            return state
        rows = conn.execute("SELECT category_key, sq_id, info FROM squares WHERE category_key IN (%s)"
                            % _marks(keys), keys)  # nosec B608
    dates = {}
    for row in rows:
        info = json.loads(row["info"])
        small = {k: info[k] for k in SQUARE_FIELDS if k in info}
        if "fetched_at" in small:
            small["fetched_at"] = dates.setdefault(small["fetched_at"], small["fetched_at"])   # one copy per date
        state["squares"].setdefault(row["category_key"], {})[row["sq_id"]] = small
    return state


def save_area(name, info):
    connect().execute("INSERT OR REPLACE INTO areas (name, info) VALUES (?, ?)", (name, json.dumps(info)))


def save_squares(category_key, squares):
    """`squares` = {sq_id: info} for the squares that changed."""
    with transaction():
        connect().executemany("INSERT OR REPLACE INTO squares (category_key, sq_id, info) VALUES (?,?,?)",
                              [(category_key, sid, json.dumps(info)) for sid, info in squares.items()])


# --- the ledger and the identities ------------------------------------------------------------------------------

def ledger_get(place_id):
    row = connect().execute("SELECT * FROM ledger WHERE place_id=?", (place_id,)).fetchone()
    return dict(row) if row else None


def ledger_put(entries):
    """`entries` = [(place_id, state, date, name, phone, street, reason, idents)]; `idents` = the identities that
    make this business known (all of them once routed, only the place id when rejected)."""
    conn = connect()
    with transaction():
        for pid, state, date, name, phone, street, reason, idents in entries:
            conn.execute("INSERT OR REPLACE INTO ledger (place_id, state, date, name, phone, street, reason)"
                         " VALUES (?,?,?,?,?,?,?)", (pid, state, date, name, phone, street, reason))
            conn.execute("DELETE FROM ledger_idents WHERE place_id=?", (pid,))
            conn.executemany("INSERT OR IGNORE INTO ledger_idents (ident, place_id) VALUES (?, ?)",
                             [(i, pid) for i in idents])


def ledger_forget(place_id):
    """True when the place was in the ledger."""
    conn = connect()
    with transaction():
        cur = conn.execute("DELETE FROM ledger WHERE place_id=?", (place_id,))
        conn.execute("DELETE FROM ledger_idents WHERE place_id=?", (place_id,))
        conn.execute("UPDATE places SET verdict=NULL WHERE place_id=?", (place_id,))
    return cur.rowcount > 0


def ledger_counts():
    return {row["state"]: row["n"] for row in
            connect().execute("SELECT state, COUNT(*) AS n FROM ledger GROUP BY state")}


def ledger_match(idents):
    """The ledger entry behind the first matching identity, or None."""
    conn = connect()
    for ident in idents:
        row = conn.execute("SELECT l.* FROM ledger_idents i JOIN ledger l ON l.place_id = i.place_id"
                           " WHERE i.ident=?", (ident,)).fetchone()
        if row:
            return dict(row)
    return None


def output_idents_clear():
    connect().execute("DELETE FROM output_idents")


def output_idents_add(pairs):
    """`pairs` = [(identity, source)]; the first source given for an identity is kept."""
    with transaction():
        connect().executemany("INSERT OR IGNORE INTO output_idents (ident, source) VALUES (?, ?)", pairs)


def output_match(idents):
    conn = connect()
    for ident in idents:
        row = conn.execute("SELECT source FROM output_idents WHERE ident=?", (ident,)).fetchone()
        if row:
            return row["source"]
    return ""


# --- the screener's answers ---------------------------------------------------------------------------------------

def screened_get(keys):
    out = {}
    conn = connect()
    keys = list(keys)
    for i in range(0, len(keys), 500):
        chunk = keys[i:i + 500]
        q = "SELECT key, value FROM screened WHERE key IN (%s)" % _marks(chunk)  # nosec B608
        for row in conn.execute(q, chunk):
            out[row["key"]] = json.loads(row["value"])
    return out


def screened_put(items, today, oldest):
    """Save `items` = {key: answer} dated `today`, and drop answers older than `oldest` (both ISO dates)."""
    with transaction():
        conn = connect()
        conn.executemany("INSERT OR REPLACE INTO screened (key, value, at) VALUES (?, ?, ?)",
                         [(k, json.dumps(v, ensure_ascii=False), today) for k, v in items.items()])
        conn.execute("DELETE FROM screened WHERE at < ?", (oldest,))


def screened_count():
    return connect().execute("SELECT COUNT(*) FROM screened").fetchone()[0]


# --- the identities read from an output file -------------------------------------------------------------------

def file_keys_get(file_path, sig):
    """The keys saved for `file_path` when it had signature `sig`, or None (not read yet, or changed since)."""
    row = connect().execute("SELECT sig, keys FROM file_keys WHERE path=?", (os.path.abspath(file_path),)).fetchone()
    return json.loads(row["keys"]) if row and row["sig"] == sig else None


def file_keys_put(file_path, sig, keys):
    connect().execute("INSERT OR REPLACE INTO file_keys (path, sig, keys) VALUES (?, ?, ?)",
                      (os.path.abspath(file_path), sig, json.dumps(keys, ensure_ascii=False)))
