# Decisions: why it is the way it is

Read this before you change how something works, whether you are a person or a Claude session that has never seen the
project. [DEVELOPER.md](DEVELOPER.md) explains how the miner is built and the rules it follows. This file holds what the
code alone cannot tell you: the choices, what was tried and dropped, and what breaks when one thing changes without the
other.

**How to use it.** Find the part you want to change. If it is listed here, the reason still has to stop being true before
the choice can change. If you change a choice, change its line here in the same commit. If you make a new one that a
stranger could undo by mistake, add it.

## 1. What this is, and what it stays out of

| Choice | Why |
|---|---|
| **It finds and checks businesses. It never contacts them.** | Who to call, and how, is the user's decision and their legal responsibility. A tool that sends messages would need consent rules for every country. |
| **It is for anyone who needs clients, first-time founders above all: any volume, for calls or for email.** | Many who download it built a service with their own Claude and now ask who to sell it to. No text may turn them away for wanting many leads or emails: "huge" is relative, and 500 a day is an ordinary need. Say what is true instead: it finds emails only where the business prints one, and it sends nothing. |
| **Every trade, country and language, with nothing built in.** | The user's answers in onboarding supply the trade, the area, the words and the problem. A helpful default for one trade ("dealers are not repair shops") is a wrong rule for every other one. |
| **It runs on the user's own PC with the user's own keys.** | No server means no monthly cost, no one else holding their list, and nothing for the author to keep running or to leak. |
| **Setup is a conversation with Claude Code, not a form.** | The questions depend on the answers, and each answer is tested against Google before the next one. A form cannot do that, and a wrong area or category is only seen when real businesses come back. |
| **The daily run has no AI agent in it.** | It makes no decision that needs one. An agent adds cost, and it improvises when something looks odd. The only AI is the review screener, which picks from a fixed list. |
| **Two AI screeners, and the user picks one: Gemini or Jev.** | Gemini is free, so nobody has to pay to start: it is the default. Jev costs cents a month, has no daily limit, and is several times cheaper than Gemini once Gemini's free requests run out. Both do one job behind one function (`screener.make`), so the rest of the miner does not know which one it is. A third one needs a better reason than "it is new". |
| **It runs every day of the week unless the user wants fewer.** | Nothing in the work depends on a weekday. New setups start with all seven. |
| **Windows only, for now.** | Only the scheduler, the double-click file and the Notepad steps are Windows-specific (ROADMAP, "Later"). |
| **Every new business that passes the free filters is written, even one with no sign at all.** | It is still a lead with a phone, and holding it back would surprise the user. The likeliest come first. "Only leads with a reason" is a roadmap idea, and it would be a setting. This is also why no text may promise a reason for *every* lead. |

## 2. Looks like a mistake, is on purpose

**Money**

- **The main search asks Google for reviews, the most expensive kind of request.** That kind has its own 1,000 free
  requests a month, so the reviews cost nothing extra inside it. Dropping them to "save money" saves nothing and
  loses the review signal (`places.py`).
- **The limit is 950 searches a month, not 1,000.** Google charges from request 1,001, and may count one that
  the miner never got an answer to. The gap is the safety margin.
- **`enterprise` is 0.** Google shares the free amount across every project on one billing account. A user who uses that
  kind of request elsewhere would start paying because of the miner.
- **The page shows that a limit is too small and does not offer to raise it.** Raising it can cost money, and rule 3 in
  `CLAUDE.md` says a person must hear the cost and say yes first. So the page gives the sentence to say to Claude Code.
- **Jev's budget starts at 0, and the miner refuses to start with Jev chosen and 0 there.** The user has to name the most
  it may cost, like for Apify. Before each request the most it can cost is held back, because eight requests go out
  side by side and would otherwise all pass the check at the same moment (`jev.py`).
- **A paid run that may have started is counted at the most it can cost.** Counting it at zero would let the cap through
  twice.

**Rows**

- **Blank is not "no" and not 0.** Blank means nobody could check. Filling blanks with "No" or 0 looks tidier and hides
  leads nobody looked at.
- **A row the user deleted does not come back.** The ledger remembers it on purpose.
- **A business that was checked but not written (`built`) is *not* remembered as known**, so the next run picks it up.
- **Places outside the area are stored, and never become leads.** They were paid for already; if the user widens the area
  they are there.
- **A second listing with the same phone is a warning, not a fault.** Counted as a fault, one copy in a batch of four
  refuses the three good rows.

**Time and retries**

- **The Windows task fires every 30 minutes for 6 hours.** Each firing does nothing once the day is finished. That is how
  a PC that was off, or a stop for a passing reason, is caught the same day.
- **A dead website is asked twice, and the run waits up to 15 minutes for a lost connection.** A wrong "the site is gone"
  would stay in the user's list for good, because a lead is read once (DEVELOPER.md, rule 15).
- **The AI's first answer for a review is kept for 180 days.** The model does not always answer the same way, so asking
  again could change a row between the trial run and the real one, and it uses the free daily allowance twice.

**Code**

- **`%` formatting everywhere**, one style. Turning it into f-strings changes over 300 lines for no gain.
- **The miner names itself honestly to websites** and obeys robots.txt. Some sites refuse it. Pretending to be a
  browser would read more pages and is not up for change.
- **Tests refuse every internet connection.** A path that a fake misses must fail, not reach the real service.

## 3. Tried, or weighed, and dropped

| What | Why it was dropped | What is there now |
|---|---|---|
| Searching "gyms in Manchester" by name | Google stops at 60 results, so every later run meets the same 60 | Map squares that split when full |
| JSON files as the store | Read and written whole after every map square: 7 seconds a save at 20,000 places | One SQLite file (`db.py`) |
| CSV as the file on the PC | Excel turns "+44..." into a number, splits rows wrongly in many countries, and can run a quote that starts with "=" | An Excel file; CSV only for other tools |
| Chains found by name only | Google names each branch differently | Name, or a shared website that carries the business's name |
| Chains found by shared website only | Unrelated salons on one booking platform look like a chain | The name must match the site too |
| A fixed list of directory sites | No list holds every country's portals | The list, plus: a site that 3 unrelated businesses share is a portal |
| Dropping a website when its text has gambling words | A dentist's "book your slot" page matches | Three hits, of at least two different words, on a page not proven to be theirs |
| Trying http when https was refused | An internet provider's notice page can answer in the site's place | A refusal is believed |
| Several reviews in one request to Jev | It reads one text at a time | One review a request, 8 requests side by side, two questions in each |
| Asking the AI to quote the review | A model can "quote" words nobody wrote | It returns a sentence number; the quote is our copy |
| One list per search, with flags, for `--resume` | A run typed by hand and the daily run took over each other's list | One record a day, owned by the last run started (rule 16) |
| Catching each kind of network error where it happened | The next kind always escaped somewhere else | One error type at each boundary (rule 12) |
| A recovery plan for every way a connection can drop | Each version added new mistakes of its own | Each site is settled by itself; a drop only pauses |
| Filling each day from the first category with places left | One category took every lead for months | Every category gets its share |
| Finding out that a long run is still going from its log's age | A big run is quiet for longer than any limit that also spots a dead one | The page asks the run lock (`common.run_going`) |

## 4. Change one, change the other

"Guard" is what fails when you forget.

| If you change | Also change | Guard |
|---|---|---|
| A column in `leadnorm.COLUMNS` | `apps-script/Code.gs`, `tools/make_template.py`, then rebuild the template | Self-test, `test_repo.py` |
| A rule in `filters.verdict` | Raise `filters.RULES_VERSION`, or stored places keep the old answer | **None. Remember it.** |
| A default in `settings.DEFAULTS` | `docs/SETTINGS.md`, and the onboarding question it answers | `test_repo.py` for the guide; nothing for onboarding |
| A progress line that `run.py` prints with `common.say` | `SCENES` in `miner/ui.html` | `test_ui.py` |
| The wording of an error that `daily.py` must not retry | `daily.NO_RETRY`: it matches words in the message | `test_repo.py` |
| A command in `__main__.py` | README, "Commands" | `test_repo.py` |
| A price in `costs.py`, or a typical number in `calculator.py` | The README's cost table | `test_repo.py` |
| The batch size of the paid checks, the task's 12 hours, Google Cloud's daily 150 | The calculator's copy, and the onboarding page that names 150 | `test_repo.py` |
| `jev.MODEL`, `screener.MODELS`, or the wording of a question to either | Measure both screeners again on reviews that were read and sorted first; the maker of Jev says answers can shift between versions | **None. Remember it.** |
| The database's tables | A step in `db.py` that upgrades an older file (`user_version`) | `test_db.py` |
| `Code.gs` | Its `VERSION`, so `check` tells users to update the copy in their sheet | **None. Remember it.** |
| The version in `miner/__init__.py` | The newest entry in `CHANGELOG.md` | `tools/audit.py` |
| Something the page shows | The pictures in `docs/images/`, and README "Your page" | **None. Look at them.** |

## 5. The page (`miner/ui.py`, `miner/ui.html`)

**The rule for anything on it: it tells the user something true, or it is not there.** That one rule decided most of the
page:

- **The map is the miner's own search grid**, read from its database, not a drawing. It shows squares and never
  businesses: Google's terms do not let its places be shown on a map that is not Google's.
- **While a run is on, the work is drawn as a mine**, because the metaphor explains five steps nobody has seen. The scenes
  stand for the work and never pretend to count it. The cart on the rail is the one part that reports: it stands at the
  step the run is really on.
- **No scene is drawn for a run started elsewhere**, because the page cannot read its steps.
- **Common actions are a picture (copy, back, next, on and off); what is particular to the miner is a word.** An earlier
  page had a button that said "copy the words". Everybody knows the icon.
- **Orange marks only what must catch the eye:** the main button, the words a customer used, a limit that is too small,
  and where a running miner is. Used anywhere else, it stops meaning anything.
- **Every number must fit 5 leads a day and 10,000.** Limits come from the user's settings. Bigger numbers get bigger steps
  on the + and - buttons, a separator, hours in place of minutes, a list with "and 800 more in your sheet", and a map in
  blocks. When you add a number, look at the page with both a tiny and a huge user.
- **One area, two to four, and more are three different drawings.** One map has its words beside it. Two to four take the
  whole width, so the words go above (beside them there was room for one word to a line). More are a list. After a change
  here, look at the page with 1, 4 and 12 areas.
- **It starts the same `miner run` a person types**, in its own process. It holds no rule of its own, so it can never
  disagree with the command line, and closing the page does not stop the run.
- **It changes no answers.** A new area or sign has to be tested against Google first, which is Claude Code's conversation.
- **One HTML file, no library, nothing loaded from the internet, no web framework.** One person uses it on one PC. Anything
  added would need updates, and a page that loads files from elsewhere tells that place who uses it.
- **Text from the web is set with `textContent`, never as HTML.** A business name must not be able to run anything.
- **Only this PC can open it**, and each request must carry the word the page was given: any website open in the same
  browser can send requests to 127.0.0.1.
- **Light only.** A dark version was built and dropped: two looks to keep true for a page that is open for minutes.
- **"Open my Google Sheet" opens Google's list of sheets**, not the sheet itself: the sheet's script does not tell its own
  address, and asking for a wider permission to learn it is not worth it.

## 6. Where the fixed numbers come from

Safe to change = nothing else depends on it, and the comment beside it says what it does.

| Number | Where it comes from | Safe to change? |
|---|---|---|
| 60 results a search, 20 a page | Google's limit | No |
| Squares of 0.1° down to 0.0025° | About 11 km keeps a quiet area cheap; 280 m empties a city street by street | No: squares are stored by position, so a new size starts every area again |
| A square is searched again after 120 days | New businesses open slowly; one more search a square | Yes |
| 8 reviews in one AI call, 4.5 seconds apart | Google's free limits a minute and a day | Only with the free limits in hand |
| 8 requests to Jev at once | Each takes well under a second; its limit is far higher | Yes |
| A batch is refused above 1 faulty row in 5, and never for one row | One odd row is normal; many mean that something upstream broke | With care |
| 50 readable words before "the site lacks..." is believed | Real homepages had 628 to 1,685; an empty one is drawn by the browser | Yes |
| An address over 150 characters is flagged | 1,205 real places: every real address was at most 100 | Yes |
| 3 unrelated businesses share a site, so it is a portal | Checked on 589 real places from seven countries | With real places only |
| Batches of 200 for paid checks | A failed run loses all it was paid for; 200 keeps the loss small | With the calculator |
| 25,000 rows in one Excel file | Adding rows means writing the whole file again: 27 seconds at 20,000 rows | Yes |
| 200 leads kept in a run's record | More than a day of calls, and quick to load | Yes |
| 900 squares drawn on one map | Smaller ones cannot be seen | Yes |

**How well the screening works, measured 23 December 2026.** Claude read and sorted every review, one by one,
before either screener saw it. "Right" means that the screener agreed with that on whether the review counts. "Clear-cut" leaves
out the reviews that Claude had marked as debatable.

| Reviews | Answers offered | Gemini Flash-Lite | Jev 1.16 |
|---|---|---|---|
| 207 in 8 languages, 17 trades and problems | The default three | 188 right (91%); of the 162 clear-cut ones 158 (98%). It counted 18 that should not count and missed 1 | 197 right (95%); of the clear-cut ones 161 (99%). It counted 9 that should not count and missed 1 |
| 141 in English, long ones, one problem | The default three | 117 right (83%), missed 19 | 119 right (84%), missed 20 |
| The same 141 | Six, naming what is close to the problem but not it | 131 right (93%), missed 6 | 130 right (92%), missed 9 |

- **The answers written in onboarding matter more than which AI is asked**, and that is why stage 4 asks for near misses.
  Two other wordings of the default three, and a general "something close to it" as a fourth, did not help.
- **Jev 1.13** (an older version at the same price) got 185, 122 and 127 right on the three rows: 1.16 is the better one.
  Three other wordings of the question to Jev moved the result by 1 to 4 reviews, about as much as asking it the same thing
  again does (2 to 5 answers change).
- **Quotes:** where both counted a review, 85 of 98 times they picked the same sentence.
- **Cost for each review:** Gemini 223 tokens in and 31 out, $0.00014 on a paid key. Jev 982 tokens, $0.00004.
- **Time:** Jev 0.6 seconds a request and it answered all of about 3,000. Gemini 2.7 seconds for 8 reviews, and its free
  service stopped answering for several minutes twice that afternoon.

## 7. How to change it without going in circles

The miner went through many rounds of checking before its first release. What those rounds taught, for the next change:

1. **Fix the kind, not the case.** When something breaks, ask where else the same thing can happen, and fix that place in
   the code once. Half of all problems found in checking came from an earlier fix that was too narrow, or that added
   something new.
2. **Do not build a rescue for a rare case.** "Say it plainly, and run again" is a few lines. A system that recovers
   from everything is hundreds, with mistakes of their own.
3. **Real businesses find what reading the code does not.** After a change to how businesses are chosen or read, make a
   trial run for a real trade in a real town, and check every row by hand against the real website. A new country or a
   new kind of writing (Japanese, Arabic) is the best test.
4. **Two or three reviews of the whole program are useful; reviewing only the last fix is not.** It always finds
   something in the newest lines. Ask "would a normal user be hurt?" and put the rest in ROADMAP, "Known limits".
5. **No new features while fixing.** Finish the fixes, then start the feature.
6. **A claim in a document is code too.** Every sentence that promises something needs a line that does it. The tests
   compare what they can (commands, settings, costs); the rest is yours.

## 8. Before you add a feature

- **Which of the user's answers does it need?** Then it needs an onboarding question, a setting with a safe default, and a
  line in SETTINGS.md.
- **Can it cost money?** Then it goes through `costs.py`, has a cap, is off by default, and is in the calculator.
- **Can it fail to get an answer?** Then its cell stays blank and the report says so.
- **What does it do at 10,000 leads a day?** Run `tools/load_test.py`.
- **Does it add a column?** At the end, never in the middle: existing sheets must keep working.
- **How would the user see it?** In the row, in the report, or on the page. If nowhere, ask whether it is needed.
