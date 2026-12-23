# Onboarding: what Claude Code does with a new user

Follow the stages in order. **Ask at most three questions at a time**, in plain short sentences, and wait for the
answers. Suggest an answer whenever you can ("Most people pick 20 a day; is that right for you?"). Keep a running
summary of the answers in your head. Write a first `settings.json` at stage 7 (its test commands need the country and
language) and the final one at stage 8, after the user has seen the summary.

Commands below are written as `leadvark <command>`: run them as `.venv\Scripts\python.exe -m leadvark <command>` from
this folder. Field names refer to `settings.json`; every field is explained in
[docs/SETTINGS.md](../docs/SETTINGS.md). [settings.example.json](../settings.example.json) shows a finished one.

If the user stops halfway, nothing is lost: the keys are saved as they go, and you can pick up at the stage after
the last one finished. To tell where: the key files that exist (stage 6), `settings.json` (first written in stage 7),
`sheet.json` with a `url` (stage 8), a `data\runs\*-dry.json` record (stage 9). `settings.json` keeps
`"onboarding_complete": false` until stage 10 sets it to `true`.

---

## Stage 0. Welcome (no questions yet)

Say, in your own words and briefly:

- What it does: finds local businesses that need what they sell, every day, and adds them to a Google Sheet
  with the reasons (a matching complaint in their reviews, no website, and so on).
- What it costs: nothing inside Google's and Gemini's free allowances, which Leadvark is built to stay inside.
  Google asks for a card on file even for the free use. Two things are optional and paid: Apify, beyond $5 a month,
  and Jev, an AI that can screen the reviews and check each business, at cents a month.
- How long setup takes: 30 to 45 minutes, most of it making two keys.
- That keys never go into the chat: Notepad opens, they paste there.

Check `.venv\Scripts\python.exe` exists (if not, run `setup.ps1` as CLAUDE.md says). Then start stage 1.

## Stage 1. What they sell, and to whom

Ask:

1. What do you sell? (A service or a product, in one or two sentences.)
2. Which kind of business buys it? (For example: restaurants, gyms, dentists, plumbers, hotels.)
3. What problem does it fix for them, as their customers would notice it? (For example: "mice or cockroaches seen
   in the dining room", "long queue at the till", "dirty changing rooms".)

Then, about the ideal customer, because everything after this is aimed at it:

4. Think of your best customer, or the one you would love to have: what kind of place is it, how big, who decides there?
5. Which businesses of that kind are a waste of a call for you? (For example: big chains, hotel gyms, places without a
   kitchen.)

Write down: `offer.what`, `offer.buyers` (answers 2 and 4, in their own words, two or three sentences),
`offer.not_buyers` (the kinds in answer 5, named plainly) and `offer.problem`. Start `data\ideal-customer.md` with it, as
[docs/IDEAL-CUSTOMER.md](../docs/IDEAL-CUSTOMER.md) part 1 says: you will work from that file long after the setup. Turn the
third answer into
`signals.review_complaints.problem`: one sentence, phrased as something a customer would see or experience, because
the AI will look for it in reviews. If what they sell is not something customers would ever mention in a review
(for example accounting software), say so, and plan to turn the review signal off in stage 4.

## Stage 2. Which businesses (categories)

From stage 1, propose the categories yourself, then ask the user to confirm or change them. For each category you
need:

- `label`: a plain name ("Restaurant").
- `included_type`: a Google place type from Google's list (Table A):
  https://developers.google.com/maps/documentation/places/web-service/place-types. It keeps results to that type
  only. Leave it empty if no type fits; then the search words alone decide.
- `query`: the search words, **in the language people use in that country** ("restaurante" in Portugal).

What they do not want (stage 1, answer 5) also becomes a free rule where a plain word or type settles it:
`leads.skip_types` (Google types) or `leads.skip_name_words` (words in the name).

You will test each category on real data in stage 7, after the key exists.

## Stage 3. Where

Ask:

1. Which country? (Any country Google Maps covers.) → `area.country_codes` (two-letter code, for example `GB`).
2. Which cities, regions or neighbourhoods? Or a point and a distance ("10 km around the city centre")?
   → `area.areas`: `{"name": "Manchester, UK"}`, or `{"name": "Around the office", "center": [lat, lng],
   "radius_km": 10}`. Use a circle when they name a point and a distance. The `center` must be the one
   `leadvark try-area "<the place>"` prints (stage 7), never coordinates from memory: a wrong point sends every search
   to the wrong streets.
3. Which language do the businesses' customers write reviews in? → `area.language` (`en`, `pt`, `de`...).

Tell them: a big city has many map squares; Leadvark works outward from the centre of each area.

## Stage 4. Which buying signals matter

Explain each signal in one line and ask which ones they want. Default suggestions in brackets.

1. **Complaints in reviews** [on]: reviews that describe the problem from stage 1. By default Leadvark reads the
   up to 5 reviews Google returns with each business (free). Apify can instead search ALL of a business's reviews
   for keywords (more matches, costs money: about $0.002 a run plus $0.0004 a review). Ask:
   - Free 5 reviews, Apify, or both? → `signals.review_complaints.source` (`google`, `apify`, `both`).
   - Write 5 to 15 **keywords** in the reviews' language that customers would use for the problem (you propose them;
     the user adds or removes). → `keywords`. Only reviews containing a keyword go to the AI.
   - Which star ratings? [1 to 4] → `stars`.
   Then write the answers the AI sorts reviews into (`levels`): `clear` (the reviewer says the problem happened to
   them or they saw it), `hint` (suggests it without saying it), `no` (always the last one). Each ends with a "Not
   when..." sentence naming what it is confused with. Start from `DEFAULT_LEVELS` in `leadvark/settings.py` and fit the
   words to the problem. **Add one answer for each thing customers say that is close to the problem but not the same**,
   between `clear` and `no`, and ask the user about each: "Does this count for you?" (For pests: "found a hair in the
   food".) This matters more than which AI is chosen: naming the near misses of one problem took both AIs from about
   84% to about 92% right on 141 reviews that Claude had read and sorted first. `count_levels` [`["clear"]`] decides
   which answers count in the *Review Signal* column.
2. **Website checks** [on]: no website at all (`no_website_is_signal`), or words found or missing on their site
   (`checks`: `{"label": "no online booking", "lacks": ["book online", "book a table"]}` or
   `{"label": "hiring", "has": ["we are hiring"]}`). Words in the site's language; outside English-speaking
   countries add the English ones too, because international brands often answer in English.
3. **Hours closed per week** [off]: useful when the offer covers times the business is closed (security, night
   cleaning, deliveries before opening). `min_closed_hours` [100].
4. **Rating range** [off]: for example 3.0 to 4.4 stars, businesses that are fine but not great.
5. **Paid ads** [off, needs Apify]: Google ads (by the business's own website) and Facebook ads (by its page).
6. **Hiring** [off, needs Apify]: a job ad related to what the user sells (`job_titles`, `location`), searched once a
   week. The job board tool covers about 60 countries; if `leadvark check` says it does not cover the user's country,
   say so and leave hiring off.

Then the free filters (suggest, then confirm): at least how many reviews [5] (`leads.min_reviews`), phone number
required [yes], skip chains with 3 or more places [yes] (`chain_min_places`), include businesses that have no shop
address and visit customers [yes] (`include_service_area`).

## Stage 5. How many and when

Ask:

1. How many new leads per run? [20] → `leads.per_run`.
2. Which days, and at what time? [every day, 09:00] → `schedule.days`, `schedule.time`. Suggest all seven days; fewer if they
   want days off. The PC must be on and the user signed in; a missed run catches up when the PC is back.

Say that the real monthly cost comes from the dry run in stage 9; if the plan needs more Google searches than the
free 1,000 a month, Leadvark simply pauses until next month unless they raise the budget.

## Stage 6. Keys

First run `leadvark check`. A key whose line already says READY was made earlier (the user may have done the guides
ahead of time): say so and skip its guide, but still ask the question listed under it. Do the others one at a
time, each with its guide. After each, run `leadvark check` and read its line for that key aloud.

1. **Google Places key** (required): [google-places-key.md](google-places-key.md). Then `leadvark key places`.
   Ask: "Do you already use other Google Maps services on the same Google billing account?" If yes, the free 1,000
   searches are shared: lower `budgets.places_monthly.atmosphere` to what is left.
2. **The AI that screens the reviews** (only when the review signal is on; without it that signal stays blank, "not
   checked"). There are two, and the user picks one → `signals.review_complaints.screener`. Show them this and ask
   "Which one do you want?":

   | | **Gemini** [suggest this one to start] | **Jev** |
   |---|---|---|
   | Cost | Free up to 500 requests a day, about 3,000 leads | Paid: about 3 cents a month at 20 leads a day, about $1.50 at 1,000 a day |
   | Agreed with Claude, who read and sorted 207 real reviews first | 91% | 95% |
   | When it is busy | Google's free service can be busy for minutes; those review cells then stay blank | Answered all of about 3,000 test requests |
   | To start | A Google account, no card | An OpenRouter account with credit bought first ($5, plus a $0.80 fee) |
   | Above about 3,000 leads a day | Needs billing: about $5 a month per 1,000 leads a day | The same price per review, no daily limit |
   | What happens to the review text | On the free tier Google may use it to improve its products | OpenRouter does not train on it |

   - **Gemini** (`"gemini"`): [gemini-key.md](gemini-key.md). Then `leadvark key gemini`.
   - **Jev** (`"jev"`): [openrouter-key.md](openrouter-key.md). Then `leadvark key openrouter`, and ask for the most it may
     cost a month [1 dollar] → `budgets.jev_monthly_usd`. With 0 there it does not run.

   They can change their mind later: the other key, the other word in `screener`, and the reviews are screened again.
3. **The AI checks** (optional, they need the same OpenRouter key as Jev in point 2, whichever AI screens the reviews). Say:
   "Google's lists are never clean. For about 5 cents a month at 20 leads a day, an AI can check each business before it
   reaches your list. You can also add this later." Then show the four and let them pick:

   | Check | In plain words |
   |---|---|
   | `checks.business` [suggest it] | Leaves out big chains, public places and the kinds you said you do not want. The next business takes the seat, so you still get your number. |
   | `checks.category` [with two categories or more] | Corrects the kind of business when Google has it wrong. |
   | `checks.website` [suggest it] | Makes sure the website is that business's own. |
   | `checks.email` [if they will write emails] | Makes sure the email is theirs, not their web designer's or a head office's. |

   On a yes: [openrouter-key.md](openrouter-key.md) if there is no key yet, set the chosen ones to `true`, and ask for the
   most Jev may cost a month [1 dollar] → `budgets.jev_monthly_usd` (one limit for the reviews and the checks together).
   Do not offer checks for their own trade yet: those come after the first runs, from real leads
   ([docs/IDEAL-CUSTOMER.md](../docs/IDEAL-CUSTOMER.md)). If they ask for one now, write it down in
   `data\ideal-customer.md` and make it after the dry run in stage 9, with `leadvark try-check "<name>"` on what that run found.
4. **Apify key** (only if they chose Apify in stage 4): [apify-key.md](apify-key.md). Then `leadvark key apify`, and
   ask for a monthly cap in dollars [4.50, inside the free $5] → `budgets.apify_monthly_usd`.

A key line that says BROKEN: read the message, follow the guide's "If it fails" section, never retry blindly.

## Stage 7. Test the area and the categories on Google

Write a first `settings.json` with what you have so far (so the commands can read the country and language), then:

1. For each named area: `leadvark try-area "<name>"`. Show the user what Google matched and how big it is. If Google
   matched the wrong place, make the name more exact ("Springfield, Illinois"). For a circle, copy the `center` it
   prints into that area's `center`.
2. For each category: `leadvark try-category --area "<first area>" --type <included_type> --query "<query>"`.
   Show the names that came back. Ask: "Are these the kind of businesses you mean?" If many are wrong, change the
   type or the words and try again. Each try costs two to four of the 5,000 free "Pro" searches, not the 1,000 the
   daily run uses. When the result has a `note` that the square was widened, pass it on: trades that visit their
   customers are spread thin on the map, and that does not make the category wrong. Businesses with a shop (car
   workshops, say) are often gathered in another part of town; ask whether that part should be added as an area.

## Stage 8. Where the leads go

Ask: "Google Sheet (recommended: a daily email too) or an Excel file on this PC?"

- **Google Sheet**: if `sheet.json` already has a `url`, the sheet was connected earlier: set `output.kind` to
  `sheet`, run `leadvark check`, and if its Google Sheet line says READY, skip the guide. Otherwise follow
  [google-sheet.md](google-sheet.md) with them. Then ask: "Do you want one email a day with
  the result?" [yes] → `output.daily_email`. It goes to the Google account that owns the sheet unless they name
  another address (`output.email_to`).
- **Excel file**: `output.kind` = `excel`. Leads go to `data\leads.xlsx` (then `leads-2.xlsx` after 25,000 leads), with a "Read me" tab explaining each
  column. No daily email. Tell them: close the file before the daily run's time, because Windows does not let Leadvark
  add rows to a file that is open in Excel (the run then stops and the next one adds them).
- **CSV** only if they ask for one to import into another tool: `output.kind` = `csv`, `data\leads.csv`. Do not
  offer it for Excel: Excel shows a CSV wrongly on many PCs (phone numbers lose their "+", and on a German or
  French Windows every row lands in one column).

Now show the whole plan in plain words (not JSON): what they sell, the categories, the areas, each signal, the
filters, how many and when, where the leads go. Ask: "Is this right?" Fix anything, then write the final
`settings.json` and run `leadvark check`. Every line must say READY (or MISSING for a key they chose not to use).

## Stage 9. Dry run, shown to the user

Say first: "This will search Google for real (using some of the free searches) and screen reviews, but write
nothing to your sheet." Then:

1. `leadvark run --count 10 --dry-run`. It can take a few minutes.
2. Show the report, then the leads as a short table: name, town, phone, review quote, website signals, signals
   found. Read them from the run record's `preview` (every column of the first 15 leads, in `data\runs\`). The
   user can open the whole list too: the report names the preview file (an Excel file).
3. For every review quote, ask: "Is this the problem you fix?" If the AI marked reviews the user disagrees with,
   reword the `levels` or the `keywords` and run the dry run again (it reuses the businesses already found, so it
   costs almost no new searches).
4. Look at the names for national brands and big chains (a fashion, supermarket, phone or bank brand). Leadvark
   finds a chain by meeting its branches, so a brand with one branch in the searched squares gets through on the
   first runs. Name the ones you spot and ask: "These look like chains. Shall I skip them?" On a yes, add one
   distinctive word or phrase of each name to `leads.skip_name_words` (whole words: "bruna" skips "Bruna", not
   "Brunavilla"). With `checks.business` on, most of them are already out: go through `left_out_by_ai` in the run record
   with the user instead ("The AI left these out. Is one of them somebody you do want?").
5. Hold the leads against `data\ideal-customer.md`: "How many of these ten would you really call, and what is wrong with the
   others?" Change the setting that explains it, not the names one by one, and write the number in the file's log. It is
   the first of the two numbers you will work on from now on. An AI check of their own is made and tried here, before the
   first real run: parts 4 and 5 of [docs/IDEAL-CUSTOMER.md](../docs/IDEAL-CUSTOMER.md).
6. `leadvark estimate`. Show it in plain words: leads a month, Google searches a month against the free 1,000 and their
   budget, Jev and Apify dollars against their caps, how long the areas last. If the plan does not fit, suggest fewer leads
   per run, fewer days, or more areas. If it has a "Google Cloud" line, the daily limit they set in stage 6 is too
   low for the plan: walk them through raising it (google-places-key.md, step 6) before the first real run.

Ask: **"Shall I make the first real run now?"** Wait for a clear yes.

## Stage 10. First real run and the schedule

1. `leadvark daily`: the same job the Windows task will start each day (self-test, the run, the daily email), so
   the user sees all of it work once while you are both watching. Show the report it prints. Point to the new
   rows in their sheet (or `data\leads.xlsx`). If they chose the daily email, ask them to check their inbox (it goes
   to the Google account that owns the sheet, or to `output.email_to`). `leadvark run` sends no email: it is for
   "run it now" later. Today then counts as done: the schedule's first run is the next chosen day.
2. Ask: "Shall I set up the daily run for <days> at <time>?" On yes: `leadvark schedule install`, then
   `leadvark schedule show`.
3. Set `"onboarding_complete": true` in `settings.json`.
4. Show them their page: ask them to double-click "Open Leadvark" in this folder. Go through one lead with them (the
   number, what the customer wrote, the signs) and the buttons. It is where they work from now on.
5. Tell them how to talk to you about it later: "run it now", "pause it", "how is it going?", "change my area". And: "Tell
   me each week which leads were good and which were not. I will use it to bring you more of the good ones."

Onboarding is done. From now on, follow "After onboarding" in [CLAUDE.md](../CLAUDE.md).
