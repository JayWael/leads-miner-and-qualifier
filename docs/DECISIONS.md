# Decisions: why it is the way it is

Read this before you change how something works, whether you are a person or a Claude session that has never seen the
project. [DEVELOPER.md](DEVELOPER.md) explains how Leadvark is built and the rules it follows. This file holds what the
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
| **The daily run has no AI agent in it.** | It makes no decision that needs one. An agent adds cost, and it improvises when something looks odd. The AI in it (the review screener and the optional checks) only picks from a fixed list of answers. |
| **Four AI checks are built in, and every other one is the user's own, as data in their settings.** | Whether a business fits, which kind it is, whose website and whose email it is: these are the same question in every trade. "Takes group bookings" is not. Nobody can build a check for every trade, so the user's agent writes them (IDEAL-CUSTOMER.md), and an update cannot break them because they are not code. |
| **The AI checks use Jev, also when Gemini screens the reviews.** | They pick one answer from a list for one business at a time, thousands of times: that is what Jev is made for. On Gemini's free tier they would use up the 500 requests a day that the reviews need. |
| **Two AI screeners, and the user picks one: Gemini or Jev.** | Gemini is free, so nobody has to pay to start: it is the default. Jev costs cents a month, has no daily limit, and is several times cheaper than Gemini once Gemini's free requests run out. Both do one job behind one function (`screener.make`), so the rest of Leadvark does not know which one it is. A third one needs a better reason than "it is new". |
| **It runs every day of the week unless the user wants fewer.** | Nothing in the work depends on a weekday. New setups start with all seven. |
| **Windows only, for now.** | Only the scheduler, the double-click file and the Notepad steps are Windows-specific (ROADMAP, "Later"). |
| **Every new business that passes the free filters is written, even one with no sign at all.** | It is still a lead with a phone, and holding it back would surprise the user. The likeliest come first. "Only leads with a reason" is a roadmap idea, and it would be a setting. This is also why no text may promise a reason for *every* lead. |

## 2. Looks like a mistake, is on purpose

**Money**

- **The main search asks Google for reviews, the most expensive kind of request.** That kind has its own 1,000 free
  requests a month, so the reviews cost nothing extra inside it. Dropping them to "save money" saves nothing and
  loses the review signal (`places.py`).
- **The limit is 950 searches a month, not 1,000.** Google charges from request 1,001, and may count one that
  Leadvark never got an answer to. The gap is the safety margin.
- **`enterprise` is 0.** Google shares the free amount across every project on one billing account. A user who uses that
  kind of request elsewhere would start paying because of Leadvark.
- **The page shows that a limit is too small and does not offer to raise it.** Raising it can cost money, and rule 3 in
  `CLAUDE.md` says a person must hear the cost and say yes first. So the page gives the sentence to say to Claude Code.
- **Jev's budget starts at 0, and Leadvark refuses to start with Jev chosen and 0 there.** The user has to name the most
  it may cost, like for Apify. Before each request the most it can cost is held back, because eight requests go out
  side by side and would otherwise all pass the check at the same moment (`jev.py`).
- **A paid run that may have started is counted at the most it can cost.** Counting it at zero would let the cap through
  twice.

- **The AI checks are off after an update and in a new setup.** They cost money, however little, and one of them leaves
  businesses out. Both need a yes.

**Rows**

- **Blank is not "no" and not 0.** Blank means nobody could check. Filling blanks with "No" or 0 looks tidier and hides
  leads nobody looked at.
- **A row the user deleted does not come back.** The ledger remembers it on purpose.
- **A business that was checked but not written (`built`) is *not* remembered as known**, so the next run picks it up.
- **Places outside the area are stored, and never become leads.** They were paid for already; if the user widens the area
  they are there.
- **A business an AI check left out is not remembered for good.** It is a stored verdict and not in the ledger, tied to the
  wording of the question (`checks.gate_rules`, part of `sweep.rules_key`). So a changed question gives it a new chance, and
  the same question never pays for it twice.
- **An AI check that is not sure changes nothing.** Below its bar the plain rules decide, exactly as without Jev. The same goes
  for Jev being down, out of budget or without a key.
- **"(AI check)" ends every reason, sign and note that comes from Jev.** The user must be able to tell a fact from an opinion.
- **A page that shows the business's phone number is never asked about.** It is proof, and it settles two websites in three.
- **A second listing with the same phone is a warning, not a fault.** Counted as a fault, one copy in a batch of four
  refuses the three good rows.

- **The README retells real reviews without the business's name.** An exact quote leads anybody to the business. The user's own list
  has the exact words and the name, because the user is going to call them.

**Time and retries**

- **The Windows task fires every 30 minutes for 6 hours.** Each firing does nothing once the day is finished. That is how
  a PC that was off, or a stop for a passing reason, is caught the same day.
- **A dead website is asked twice, and the run waits up to 15 minutes for a lost connection.** A wrong "the site is gone"
  would stay in the user's list for good, because a lead is read once (DEVELOPER.md, rule 15).
- **The AI's first answer for a review is kept for 180 days.** The model does not always answer the same way, so asking
  again could change a row between the trial run and the real one, and it uses the free daily allowance twice.

**Code**

- **`%` formatting everywhere**, one style. Turning it into f-strings changes over 300 lines for no gain.
- **Leadvark names itself honestly to websites** and obeys robots.txt. Some sites refuse it. Pretending to be a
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
| Asking Jev whether a business "is a good lead" | It has to guess what good means. It is asked what the business is, and the settings say what to do with that | Named answers: a big chain, a public body, another kind, not wanted |
| A yes or no question about a website or an email | Everything in between is forced into one of the two | An answer for each near miss (a head office, another branch, the site's maker) and "unclear" |
| Letting Jev compare phone numbers and towns by itself | It is unreliable with numbers | The code checks, and tells it the result in a sentence |
| Finding the best email with Jev among all on the page | The rules' order is right nearly always | Jev is asked about the first three in that order, and the first that is the business's own wins |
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
| A progress line that `run.py` prints with `common.say` | `SCENES` in `leadvark/ui.html` | `test_ui.py` |
| The wording of an error that `daily.py` must not retry | `daily.NO_RETRY`: it matches words in the message | `test_repo.py` |
| A command in `__main__.py` | README, "Commands" | `test_repo.py` |
| A price in `costs.py`, or a typical number in `calculator.py` | The README's cost table | `test_repo.py` |
| The batch size of the paid checks, the task's 12 hours, Google Cloud's daily 150 | The calculator's copy, and the onboarding page that names 150 | `test_repo.py` |
| `jev.MODEL`, `screener.MODELS`, or the wording of a question to either | Measure both screeners again on reviews that were read and sorted first; the maker of Jev says answers can shift between versions | **None. Remember it.** |
| The wording of a built-in AI check, its answers or its bar (`checks.py`) | Measure it again (part 6) on real businesses that were sorted first | **None. Remember it.** |
| A field of a check of the user's own | `checks.problems`, SETTINGS.md, and the example in IDEAL-CUSTOMER.md | `test_checks.py` reads the example |
| The database's tables | A step in `db.py` that upgrades an older file (`user_version`) | `test_db.py` |
| `Code.gs` | Its `VERSION`, so `check` tells users to update the copy in their sheet | **None. Remember it.** |
| The version in `leadvark/__init__.py` | The newest entry in `CHANGELOG.md` | `tools/audit.py` |
| Something the page shows | The pictures in `docs/images/`, and README "Your page" | **None. Look at them.** |

## 5. The page (`leadvark/ui.py`, `leadvark/ui.html`)

**The rule for anything on it: it tells the user something true, or it is not there.** That one rule decided most of the
page:

- **The map is Leadvark's own search grid**, read from its database, not a drawing. It shows squares and never
  businesses: Google's terms do not let its places be shown on a map that is not Google's.
- **While a run is on, the work is drawn as a mine**, because the metaphor explains five steps nobody has seen. The scenes
  stand for the work and never pretend to count it. The cart on the rail is the one part that reports: it stands at the
  step the run is really on.
- **No scene is drawn for a run started elsewhere**, because the page cannot read its steps.
- **The logo is a tunnel, not an animal** (the name plays on the aardvark). It is dug down, then across, to one lead, and it
  is an L. It is drawn twice, in `leadvark/ui.html` and in `docs/images/logo.svg`: the page loads no files.
- **Common actions are a picture (copy, back, next, on and off); what is particular to Leadvark is a word.** An earlier
  page had a button that said "copy the words". Everybody knows the icon.
- **Orange marks only what must catch the eye:** the main button, the words a customer used, a limit that is too small,
  and where a run is. Used anywhere else, it stops meaning anything.
- **Every number must fit 5 leads a day and 10,000.** Limits come from the user's settings. Bigger numbers get bigger steps
  on the + and - buttons, a separator, hours in place of minutes, a list with "and 800 more in your sheet", and a map in
  blocks. When you add a number, look at the page with both a tiny and a huge user.
- **One area, two to four, and more are three different drawings.** One map has its words beside it. Two to four take the
  whole width, so the words go above (beside them there was room for one word to a line). More are a list. After a change
  here, look at the page with 1, 4 and 12 areas.
- **It starts the same `leadvark run` a person types**, in its own process. It holds no rule of its own, so it can never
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

**How well the AI checks work, measured 23 December 2026 with Jev 1.16.** Real businesses from seven trial runs in six
countries: hotels in Milan, gyms and yoga studios in Valencia (twice) and Dublin, shops in Utrecht, dentists in Columbus,
guest houses in Edinburgh. Claude sorted them first, one by one, and marked the ones that could go either way.

| Check | Asked about | What it got right | What it got wrong |
|---|---|---|---|
| `business`, bar 0.7 | 572 places that had passed the free rules | Left out 44 of the 68 clear misfits (chains, public bodies, other kinds) | None of the 378 wanted ones left out; 4 of the 126 debatable ones |
| `not_buyers`, bar 0.6 | 86 gyms with "yoga studios" not wanted; 130 hotels with "bed and breakfasts and guest houses" not wanted | 32 of 42; 26 of 32 | 2 of 44 left out wrongly; 0 of 98 |
| `category`, bar 0.7 | 527 places from runs with two categories or more | It corrected 19, and all 19 were right or at least as good: 14 general dentists that had come up under orthodontists, 3 gyms under CrossFit | Leaves the doubtful ones as they were |
| `website`, bar 0.7 to let go, 0.9 to bring back | 424 pages; 289 showed the phone number, so 135 were asked about | Let go 6 of the 9 wrong pages that the rules kept; brought back 6 of the 8 right ones that the rules had dropped | No right page let go. Given 111 pages of a business with the same name in another town, it kept 3 |
| `email`, bar 0.7 | 329 addresses | Refused web designers, platforms and other companies; found a hotel's own address behind its group's | Kept 2 of another company; refused 1 that may have been the owner's |

- **How long the description of the customer is does not matter.** The onboarding asks for a few sentences. On 448 of the places,
  five sentences full of things no listing shows (members, staff, prices) left out 34 of the 48 misfits and none of the 307
  wanted ones; one short sentence left out 31, and 1 wanted one. The same question asked twice differs that much too.
- **A check of the user's own sees where links and buttons lead, not only the words.** In a setup talk with a pretend user (a
  seller of table bookings, restaurants in Porto) two places with online booking came back as "yes", but too unsure to
  count: 0.54 and 0.58. The word "Reservar" stood in the text, and nothing said whether it was a button or a heading. With
  one line about each matching button the same two came back at 0.98 and 0.92, four others that were asked both ways stayed
  "yes" and as sure or surer, and the 13 clear-cut gyms stayed right.
- **Why 0.7 for most:** at 0.6 the business check found 3 more misfits and lost the first wanted one. A lost lead is never
  seen, so the bar stays where none was lost. `not_buyers` has its own, lower one: with one more answer on the list, Jev is
  less sure of each.
- **Why 0.9 to bring a website back:** a wrong website in a row is worse than none.
- **Cost and time:** $0.00001 to $0.00002 a question (twice that from 1 January 2027), 0.6 seconds each, eight at a time.

## 7. How to change it without going in circles

Leadvark went through many rounds of checking before its first release. What those rounds taught, for the next change:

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
