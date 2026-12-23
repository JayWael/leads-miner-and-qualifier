# Developer guide

How Leadvark is built, and why each part is the way it is. Each design rule names the failure it prevents, and
nothing about any one trade or region is built in: the user's answers in onboarding supply all of that.

## The shape

```
python -m leadvark run
  settings.py   load + check settings.json
  output.py     open the Google Sheet (Apps Script), Excel file or CSV -> known.py: the "already known" gate
  sweep.py      map squares -> places.py (Google Text Search)          -> filters.py (free rules)
  checks.py     optional: Jev is asked who fits; the next place takes a misfit's seat
  website.py    each candidate's own site: email, Facebook, checks     (checks.py: whose site, whose email)
  reviews.py    free keyword/star filter -> screener.py (Gemini) or jev.py (optional apify.py keyword search)
  signals.py    hours, rating, website cell, ads + hiring (apify.py)
  validate.py   hold back faulty rows; refuse the batch above 1 in 5
  output.py     append + read back                                     -> known.py ledger, data/runs/<record>.json
```

Everything Leadvark remembers (places, map squares, the ledger, the screener's answers) is in one SQLite file,
`data/miner.db`, behind `db.py`. Website reading and AI screening run in thread pools (`speed.website_workers`,
`budgets.gemini_per_minute`, `jev.WORKERS`); only the main thread touches the database.

`daily.py` wraps `run.py` for the Windows task (`schedule.py`): one run a day, resume after a passing failure, one
email. `preflight.py` (`check`), `selftest.py`, `estimate.py`, `onboard.py` (`try-area`, `try-category`) and
`sheet_setup.py` serve onboarding. `try_check.py` (`try-check`) tries an AI check on stored businesses and compares the
answers with a person's; [IDEAL-CUSTOMER.md](IDEAL-CUSTOMER.md) is the user's agent's guide to it. `jev.py` is the one door
to Jev (class `Jev`: tries, budget, cost), used by the review screener and by `checks.py`. `calculator.py` answers "what would N leads a day cost and take?" for any volume
up to 10,000 (`estimate --leads-per-day`), from measured ratios when there are runs and typical ones before.
`costs.py` is the one ledger of every Google request, Apify and Jev dollar and Gemini
call. `common.py` holds keys, JSON files and HTTP. `geo.py` turns the user's areas into shapes: a place outside
them never becomes a lead, and a map square that does not touch them is never searched. `leadnorm.py` holds the
sheet's columns and puts names, phones, streets and web addresses into one form, so the same business found twice
meets itself. `ui.py` and `ui.html` are the user's own page: a small web server on this PC only, made of Python's
own `http.server`. It starts `leadvark run` as a process of its own and reads the run records, so it holds no rule of
its own; its file header says how it keeps other websites out. While a run is on, the page picks its picture by the
progress lines `run.py` prints (`common.say`): reword one and `SCENES` in `ui.html` must follow, which a test
checks. The map of the area is the search grid itself (`ui.ground()`, from the `squares` table). It draws squares
only, never businesses: Google's terms do not let its places be shown on a map that is not Google's. A big area is
drawn in blocks (`_blocks`), so all of the USA takes about a second. The rule for anything added to the page: it
tells the user something true, or it stays out (`ui.html` explains the look). The icons' notices are in
`docs/ICONS.md`. `__main__.py` is the list of commands (the README lists every one; a test checks that).

`tools/scan_secrets.py` is the secret scan. The pre-commit hook in `.githooks/` runs it on what is staged, then
every test; `setup.ps1` points git at that folder. GitHub runs it over every tracked file. A maintainer can keep
extra private words (their own name, company names) in a file OUTSIDE the repo and point `LEADVARK_DENY_FILE` at
it, so the list itself is never published. `tools/traces_check.py` reads every published file (and, with
`--history`, every commit) for those private words, for signs of an older private system, and for dated stories in
comments. `tools/load_test.py` runs a whole day of up to 10,000 leads offline, with every outside service faked,
and prints the time of each step and the peak memory: the way to check a change against big volumes without
spending anything. `tools/make_template.py` builds the Excel template.

## Files a user's PC holds (all git-ignored)

| File | What | Written by |
|---|---|---|
| `settings.json` | The user's answers. | Onboarding (Claude). |
| `google-places-key.txt`, `gemini-key.txt`, `openrouter-key.txt`, `apify-key.txt` | One key per file, first line. | The user, in Notepad. |
| `sheet.json` | The web app address and its token. | `sheet_setup.py`. |
| `apps-script/Code.local.gs` | The sheet script with the token filled in. | `sheet_setup.py`. |
| `data/miner.db` | One SQLite file: every place ever found, each area's outline and map squares, each business's outcome (routed, rejected, built), the AI screener's answers (kept 180 days, so a review is screened once and keeps its answer), and the identities read from each Excel file. `db.py` lists the tables. | `sweep.py`, `known.py`, `reviews.py`, `output.py` through `db.py`. |
| `data/costs.json` | Google requests per month and price type, Apify and Jev dollars per month, Gemini calls per day, all by Google's billing clock (US Pacific time). `data/costs.lock` guards each change. | `costs.py`. |
| `data/run.lock` | Held by the operating system while a run goes on, so a second run (a `run` typed during the daily run) stops at once. Freed when the process ends, crash or not. | `common.run_lock`. |
| `data/runs/` | One record per run (every number in the report comes from it, and its first 200 leads for the page) and dry-run previews. | `run.py`. |
| `data/resume/` | The day's last real run: its number of leads, who started it (a person or the daily task) and the places it found, so `run --resume` goes on with it and searches nothing again. | `run.py`. |
| `data/daily/` | One record per scheduled day, and its log (the page follows a scheduled run by it). | `daily.py`. |
| `data/ui/last-run.log` | What the last run started from the page printed: the page shows its progress lines. | `ui.py`. |
| `data/checks/` | One file per tried check: the businesses, Jev's answers, and what the user or their agent says they should be; beside it the websites' text, so a new wording is tried without reading them again. | `try_check.py`. |
| `data/ideal-customer.md` | Who the user wants, in words, with a log of what was changed for it. Leadvark never reads it. | The user's agent. |
| `data/held_back/`, `data/apify_cache/` (paid answers: reused for 3 days, deleted after a week), `data/hiring.json`, `data/leads.xlsx`, `leads-2.xlsx`... (a new file every 25,000 rows) or `leads.csv` | As named. | |

### Files Leadvark writes: how each one survives a power cut, a damaged copy, and a second program

Every JSON file is written to a temporary copy, forced to disk, then swapped in (`common.save_json`), so a power cut
leaves the old file or the new one, never half of one. What happens if a file is damaged anyway depends on what its
loss would cost, by one rule (`common.load_json`):

| File | If it is damaged | Who else touches it at the same time |
|---|---|---|
| `data/costs.json` | Read from its copy `costs.json.bak`; if both are damaged, Leadvark spends nothing and says so. Never read as "nothing spent", which would let the budgets through twice. | A `try-category` during a run: a file lock around every change. A change that cannot be saved (another program holds the file) counts at once, from memory, and is saved with the next one. |
| `data/daily/<date>.json` | No run that day (one email says why), so nothing is bought twice; the next day starts clean. | Nobody: the run lock. |
| `settings.json`, `sheet.json` | A plain message naming the spot (the user or Claude edits them by hand). | Nobody. |
| `data/resume/`, `data/apify_cache/`, `data/hiring.json`, `data/runs/` | Set aside as `<name>.damaged` and rebuilt: searched again (never paid twice for Google squares), or bought again within the Apify cap. | Nobody: the run lock. |
| `data/miner.db` | SQLite in WAL mode with `synchronous=FULL` keeps every finished transaction through a power cut; a square and its places are saved in one transaction. | Read-only commands (`estimate`, `status`) read while a run writes, which WAL allows. |
| `leads.csv` | Forced to disk before its leads count as written. A failed write is cut back to the old size (a new file is removed), so no half row stays. | Excel holding it open: a plain "close the file" message. |
| `leads.xlsx` | Written to a copy, forced to disk and swapped in, like the JSON files; a full disk leaves the old file whole. | Excel holding it open: the same message. |

## Design rules, and the failure each one prevents

1. **The run is fixed code; an AI never improvises a step.** An AI agent that follows a checklist improvises when
   something looks odd: it writes its own web request to test a key, misreads the answer, and repeats the same
   command until a budget is gone. Every step taken away from the model removes that whole class of failure. So
   `run.py` is one fixed order, Claude only runs commands and passes the report on, and `CLAUDE.md` forbids
   hand-written requests.
2. **Web data is untrusted until it proves it belongs to the business.** Pages carry other companies' emails (font
   licences, web designers), an internet provider can put its notice page in place of a site, a same-named business
   in another city can answer, an expired domain can become a gambling site. Block lists only catch the variant
   already seen, so `website.py` uses general rules: ignore code and comments, require the business's phone or town
   when the page shows other phones, refuse a different final host that names nothing of the business, refuse
   pages full of gambling words.
3. **Never pay twice.** The known gate (output rows + ledger) runs before any paid
   step, the sweep remembers every square, the day's candidates are saved so `--resume` searches nothing again, and
   bought Apify reviews are cached for 3 days.
4. **Free before paid.** Filters that cost nothing run before anything that costs money.
5. **Blank is not zero.** A check that did not run leaves its cell blank. A review signal of
   0 means "read, none found". A failed Apify run raises; it is never read as "nothing found". "Nothing new to add"
   is a valid, reported result.
6. **One bad row must not stop the rest.** A single malformed cell (a website without "https://", say) must not
   block a whole batch. Faulty rows are held back with the reason; the batch is refused only above 1 in 5.
7. **Outside services change; check them, do not trust them.** The sheet is read
   back after every write. The sheet script refuses to write under a changed header. `check` tests every key with a
   free request before a run spends anything.
8. **Measured, not guessed.** Cost estimates scale the user's own dry run. The review question's shape (one plain
   sentence per answer with a "Not when..." clause) is the wording that agreed best with reviews labelled by hand.
9. **The AI cannot invent a quote.** It returns an answer and a sentence number; the quote is our own copy of that
   sentence.
10. **No windows on the user's screen.** pythonw for the task, `NO_WINDOW` on every subprocess (a test enforces it).
11. **Only web addresses are opened.** Python's opener also reads `file://` addresses; a business listing could
    point it at the user's own disk. `leadnorm.normalise_url` drops anything but `http(s)` and `common.web_only`
    refuses it again at the opener.
12. **Outside services: one error type at each boundary.** An outside call can fail in more ways than anyone lists
    (cut off halfway, garbled, a JSON list where an object belongs, an error type nobody expected). So
    `common.http_json` and `common.http_text` turn every failure into `HttpError` and always return the kind of data
    the caller asked for, and each service module turns `HttpError` and any unreadable answer into its own error:
    `PlacesError`, `ScreenerUnavailable` / `BatchFailed`, `ApifyError`, `OutputError`; the mail-domain lookup
    answers "unknown". Callers catch only those. The fields inside an answer are read with `common.text_in`,
    `number_in`, `dicts_in`, `texts_in` and `object_in`, never with `rec.get(field).strip()`: a field of the wrong
    kind is an empty field, not a crash after the whole search was paid for.
13. **Work side by side by one rule.** The website readers (`common.map_with_deadline`) and the AI batches
    (`screener.screen`) follow the same rule: one failure costs one item; when going on is pointless (the AI is
    down), one stop reaches every worker and queued work is cancelled; each result is kept as it arrives, on the
    calling thread; nothing waits forever (a time limit per site, a timeout per AI call); shared caps are checked
    under a lock.
14. **"Is today finished?" is decided in one place.** `run.cut_short`: a search that Google cut short and that
    found fewer places than asked ends as a stop, never as "finished", after writing what it found. `daily` then
    tries again (unless the failure says a retry cannot help: a refused key, a used-up daily limit), and the retry
    searches only for the rest of the day's number.
15. **A failure on this PC is not a fact about a business.** A lead is read once, so a wrong "did not answer" or "the
    domain may have expired" would stay in the row for good. Only what the site itself said over https is believed at
    once (`website.proved`: a refusal; a page of the business). Anything else could be this PC's own line, or a
    router, a provider's notice page or an office proxy answering in the site's place, so it is believed only when it
    happened twice, in two passes, each time with this PC online right after it (`run.read_sites`; `common.online`
    asks Google's Places address, the one the run cannot work without). A reading cut off by its time limit says
    nothing about the PC, so the run asks once more itself. "No such name" and "no mail server" are believed only
    from an address book (DNS) that knows Google's name. A dropped line only pauses the pass: nothing read is thrown
    away, and the run stops only when the line stays away for 15 minutes.
16. **Today's run is one record, and it is the last one started.** `data/resume/<date>.json` is written when a real
    run starts, before any check that can stop it. `run --resume` goes on with exactly that run and its own number of
    leads; the daily task's next attempt goes on only with a run the task itself started, and otherwise starts a new
    one for what is left of its number (`run.todays_run_file`, `daily._attempt`). WHY: with a list per search and
    flags on it, a run typed by hand and the daily task kept taking over each other's list, and the day's number
    came out wrong.

## The Google field mask decides the price

The Places API (New) bills each request by the most expensive field asked for. `costs.PRICES` has the numbers and
the source (prices read on Google's pricing page 2026-12-18):

| Asked for | Price type | Free a month |
|---|---|---|
| ids only | Essentials (IDs Only) | unlimited |
| names, address, types, location, status, Maps link | Pro | 5,000 |
| + phone, website, rating, review count, opening hours | Enterprise | 1,000 |
| + reviews | Enterprise + Atmosphere | 1,000 (its own) |

The daily search asks for reviews on purpose. It costs one request either way, it brings 5 free reviews per place,
and it is billed under its own free 1,000, so it never eats a user's Enterprise allowance used elsewhere on the
same billing account. Free allowances are per billing account, not per project.

## The map squares

`ROOT_STEP` 0.1° (about 11 km tall). A square with 60 results (Google's maximum) is split into four, down to
`MIN_STEP` 0.0025° (about 280 m). Squares are searched from the area's centre outward and again after
`REFRESH_DAYS` (120). A full square is split only if some of its places are in the user's countries.

## Big volumes

Leadvark is built for up to 10,000 leads a day. What keeps that from choking, and the test that guards it:

| Where | What could choke | What prevents it |
|---|---|---|
| The store | JSON files read and written whole | SQLite, one record at a time, indexed lookups (`db.py`, `tests/test_db.py`) |
| History | Every output row, stored place and map square read into memory each run | The output is read in pages of 5,000 into an indexed table (`known.py`); the shared-site check reads only domains 3 or more places list, from columns kept when each place is stored (`website.learn_shared_sites_from_store`); only the current categories' squares are loaded, three fields each (`db.load_sweep`) |
| Website reading | One reader at a time; one slow or broken site | A pool of `speed.website_workers` (1 to 32). Each page stops at 40 seconds (the socket's wait is cut to the time left, so a server dripping bytes cannot stretch it), contact pages stop at 25 seconds a site, and a site still going after 150 seconds is left behind (`common.map_with_deadline`). A malformed link or any error in one site makes that site "not read", never the run fail (`tests/test_website.py` StuckSites) |
| Memory | Every page kept until the end | Each site's signals are worked out in its reader thread and the page text dropped (`run.read_and_check_site`) |
| AI screening | 15 requests a minute; one bad batch | Paid keys go past it with batches in flight side by side, as many as the pace needs (`screener.workers_for`); a batch with an unreadable answer is skipped, not the rest; the AI down (or 5 bad batches in a row) stops the batches still waiting, one at a time or side by side; answers are saved batch by batch (`screener.py`, `reviews.py`) |
| Google outages | Square after square failing slowly | The search stops after 5 squares in a row get no answer, and `daily` searches again at its next firing (an empty candidate list is never saved for a resume) (`sweep.MAX_FAILURES_IN_A_ROW`) |
| Broken answers | A connection cut mid-answer | Treated like a dropped connection: retried, except a paid Apify start, which is never sent twice (`common.http_json`) |
| Slow pages | A page whose text makes a pattern work for minutes, freezing every thread | Page text has its whitespace runs collapsed before any pattern reads it, and patterns use bounded repeats (`website.visible_text`) |
| Two runs at once | Double spending, duplicate or lost rows | An operating-system lock (`common.run_lock`) and a lock on each cost-counter change (`costs._change`) |
| Apify | Huge runs | Batches of 200 places (reviews) and 200 rows (ads), each with its own dollar cap |
| The Google Sheet | One huge request; the sheet's size | 500 rows a request; paged key reads; the script adds rows past the sheet's size; the room left is checked before anything is spent (`apps-script/Code.gs`, `tests/apps_script_harness.js`) |
| The Excel file | Excel's practical size | A new file every 25,000 rows; known identities cached per file (`output.ExcelOutput`) |
| The Windows task | Its default 72-hour limit, or a short one | A 12-hour limit; the run resumes the same day after a passing failure (`schedule.py`) |

`tools/load_test.py --leads 10000 --stored 50000 --rows 50000 --output excel` runs a full day offline (fake
Google, websites, Gemini and sheet) and prints each step's time and the peak memory. With `--checks` every AI check is on
and half of the places do not fit: 1,000 leads then ask Jev 6,670 questions, and writing each one's cost down takes
about 0.02 seconds, well below the time Jev needs. With a long history
(`--stored 200000 --rows 1000000 --output csv`, about a year of output at a few thousand leads a day) the run's
peak memory stayed around 300 MB. What still grows with history is time, slowly: reading the output costs about
30 seconds per million rows (a Google Sheet holds at most about 370,000), and the load test's stored places have
never been checked against the rules, so its sweep includes the one-time check that follows a settings change
(about 30 seconds per 200,000 places). Against a 10,000-lead day of about 3 hours, the real limits stay the
services' speed and the user's budget, which `estimate --leads-per-day` shows. Disk is the one thing that keeps
growing: every place found is kept (so it is never bought twice), about 1 to 3 KB each, which at 10,000 leads a
day comes to roughly 25 to 50 GB a year in `data/miner.db`.

## Tests

`.venv\Scripts\python.exe tests\run_all.py` runs everything offline, in parts side by side, in about a minute.
The tests skip Leadvark's wait for the disk after every save (`helpers.py` says why). Each test gets its own temporary
home folder (`LEADVARK_HOME`) and fakes for Google, Gemini, Jev, Apify and websites (`tests/helpers.py`).
`helpers.py` also refuses every name lookup and connection except the PC's own, so a code path a fake misses fails
like a dead network instead of reaching the internet, and `run_all.py` fails the whole run if any test tried.

**The fault test** (`tests/test_faults.py`) is the safety net for design rules 12-15. Its fake stands where urllib
meets the internet, so Leadvark's own request, retry, parsing and error code runs unchanged. It breaks Google,
Gemini, Jev, Apify, the Google Sheet, the websites and this PC's own connection in every way listed at its top (timed
out, reset, cut off halfway, busy, refused, over quota, empty, not JSON, the wrong shape, nonsense inside, an error
nobody listed), at the first call, a later call and every call from one point on, with one worker and with several:
about 1,800 whole runs. Each run, and the clean retry after it, must keep eight promises: no crash; every billed
answer counted and no cap passed; no business written twice; blank, never 0, for a review the AI did not answer;
"finished" only when finished; the report matching the file and the spending record; a dead service given up on
quickly; a row that says only what was found out. It also puts something odd in every field of every service's
answer, one at a time. A new failure mode goes into its list, and a new setting or output becomes a scene there, not
a new one-off test.
`tests/fixtures/` holds made-up pages that keep the structure of real past failures (its README maps each one).
`tests/apps_script_harness.js` runs `apps-script/Code.gs` in Node with stand-ins for Google's services (token,
header check, plain-text phones, a retried batch written once, rows past the sheet's size, paged keys, a full
spreadsheet); the test is skipped where Node is not installed.

GitHub runs the same tests, plus the secret scan over every tracked file, on Windows with Python 3.11 and the newest
Python, for each push and pull request (`.github/workflows/tests.yml`), each half of the parts on a machine of its own
(`--share 1/2`). A second job installs from the ZIP the way a
new user does (`setup.ps1`, a folder name with a space and an accent), then breaks the environment the way removing
Python does and runs setup again. No offline test covers `setup.ps1`: it downloads packages.

## Quality checks: `tools/audit.py`

One command runs every check a public repo should pass, and prints PASS, WARN, FAIL or SKIP for each:

```powershell
py -3.11 -m venv .venv-audit
.venv-audit\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv-audit\Scripts\python.exe tools\audit.py
```

`.venv-audit` is git-ignored and kept apart from Leadvark's own `.venv`, so a user's install stays small.

| Check | Tool | Passes when |
|---|---|---|
| Offline tests | `tests/run_all.py` | every test passes |
| Secret scan | `tools/scan_secrets.py --all` | no key, token, private address or sheet link in a tracked file |
| Private files | `git ls-files` | no settings, key, sheet or `data/` file is tracked |
| Version | `leadvark/__init__.py`, `CHANGELOG.md` | the version is the newest changelog entry |
| GitHub Actions | `.github/workflows/` | every action pinned to a full commit; read-only token |
| Public files | | README, LICENSE, SECURITY, CHANGELOG, ROADMAP, this guide, the settings guide exist |
| Hygiene | | no file over 1 MB, no Windows line endings, no TODO/FIXME left in the code |
| Known-vulnerable packages | pip-audit | nothing known in `requirements.txt` (needs the internet; `--offline` skips it) |
| Code errors | Ruff (`F`, `E9`) | no undefined name, unused import or syntax error |
| Security lint | Bandit | no medium or high finding; the low ones are listed by kind |
| Code quality | Pylint | 9.0/10 or more, with three style choices off (see below) |
| Dead code | Vulture | nothing unused at 80% confidence |
| Complex functions | Radon | a WARN lists every function rated E or F (ROADMAP: split one when a change touches it) |
| Coverage | coverage | the offline tests run 80% or more of `leadvark/` |

A missing tool is a SKIP, never a silent PASS, and the exit code is 1 if any check FAILS. The thresholds are what
the repo meets today: raise them as the code improves; never lower one to make a red line go away.

Pylint's three style choices: lines up to 120 characters; `%` formatting throughout, on purpose (one style, and the
f-string rule C0209 would rewrite over 300 lines for no change in behaviour); short names like `r` and `s` in small loops
(C0103). Missing docstrings still count against the rating: many small functions explain themselves with a
why-comment instead, and the rating shows that honestly.

## Definition of done for a change

1. [DECISIONS.md](DECISIONS.md) was read first: what looks like a mistake but is on purpose, what was tried and dropped,
   and what must change together. A new choice that a stranger could undo by mistake has its line there.
2. The why-comment at the top of the changed file still tells the truth.
3. A test covers the change (a new fixture for a new web trap).
4. `tests\run_all.py` passes, and the pre-commit hook (secret scan + tests) passes. Before a release,
   `tools\audit.py` shows no FAIL.
5. `CHANGELOG.md` has a line, and `leadvark/__init__.py` has a new version for anything a user would notice.
6. User-facing text in plain short sentences; the AI is described as screening or filtering, nothing stronger (`tests/test_repo.py` enforces it).

## Adding a buying signal

1. Defaults in `settings.DEFAULTS["signals"]`, explained in `docs/SETTINGS.md`.
2. The check in `signals.py`. If it costs money, go through `apify.Apify.run` (it enforces the caps) and leave the
   cells blank when it cannot run.
3. A column in `leadnorm.COLUMNS` **and** `apps-script/Code.gs` (the self-test compares them), a meaning in
   `tools/make_template.py`, then rebuild the template. New columns go at the end, so existing sheets keep working
   after the user adds the header.
4. Count it in `run.count_signals`.
5. A question in `onboarding/ONBOARDING.md` stage 4.
