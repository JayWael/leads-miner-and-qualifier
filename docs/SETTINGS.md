# settings.json, field by field

Onboarding writes `settings.json` from the user's answers; nobody has to edit it by hand. Any field left out takes
the default in `leadvark/settings.py` (`DEFAULTS`). `python -m leadvark check` lists anything missing in plain words.
A finished example: [settings.example.json](../settings.example.json).

## Top level

| Field | Meaning | Default |
|---|---|---|
| `version` | Settings format version. | `1` |
| `onboarding_complete` | `true` once onboarding stage 10 is done. CLAUDE.md uses it to tell a finished setup from a half-done one. | `false` |

## `offer`: what the user sells

| Field | Meaning |
|---|---|
| `what` | What they sell, in a sentence or two. For Claude's reference only. |
| `buyers` | The ideal customer in their own words. The AI check `checks.business` uses this sentence as it is. |
| `not_buyers` | The kinds of place inside the categories that they do not want, named plainly ("yoga studios"). For the same check; empty = none. |
| `problem` | The problem it fixes, as customers would notice it. Copied into `signals.review_complaints.problem`. |

## `area`: where to search

| Field | Meaning | Default |
|---|---|---|
| `country_codes` | Two-letter country codes (`["GB"]`). Places outside them are never leads, even in a border square. | `[]` (required) |
| `language` | The language Google answers in and the reviews are mostly written in (`en`, `pt`, `de`...). | `"en"` |
| `areas` | A list. `{"name": "Manchester, UK"}` uses the box Google draws around that place (a rectangle, so a business just outside the place but inside the box counts as in it). `{"name": "...", "center": [lat, lng], "radius_km": 5}` searches a circle. Searched in order, each from its centre outward. A business found outside every area is never a lead (one that only visits customers is kept: its address is hidden). | `[]` (required) |

## `categories`: which businesses

A list of `{"label", "included_type", "query"}`.

| Field | Meaning |
|---|---|
| `label` | A plain name, shown in the *Category* column. |
| `included_type` | A Google place type (Table A of https://developers.google.com/maps/documentation/places/web-service/place-types). Results are limited to that type. Empty = the words alone decide. |
| `query` | The search words, in the local language. |

Each category has its own map squares: adding a category later starts its squares from scratch; the existing ones
are kept.

Each run shares its leads across the categories: every category first gets its share (the run's count divided by
the number of categories), and the categories take turns in the sheet. Within a category, places whose stored Google
reviews already contain your words (at your star ratings) come first, then the busiest. A category with no
places left leaves its share to the others.

## `leads`: the free filters

All of these are applied before anything costs money.

| Field | Meaning | Default |
|---|---|---|
| `per_run` | New leads per run, from 1 to 10,000. Past a few hundred, read "Big daily volumes" below first. | `20` |
| `min_reviews` | Fewer Google reviews than this: skipped (often new, closed, or not a real business). | `5` |
| `max_reviews` | More than this: skipped (chains, tourist spots). `0` = no limit. | `0` |
| `require_phone` | Skip places with no phone number on Google. | `true` |
| `require_website` | Skip places with no website. | `false` |
| `skip_name_words` | Lower-case words; a name containing one is skipped. | `[]` |
| `skip_types` | Google place types to skip. | `[]` |
| `chain_min_places` | The same name, or the same website, found at this many places = a chain, skipped. A shared website counts only when the business name carries the website's name ("Example Fitness Lyon 2" on examplefitness.fr), so shops that share a booking or listing site are never taken for a chain. A branch word at the end of a name (千日前店, 강남점) is ignored, so "<brand> <place>店" branches are one chain. A place whose website is its brand's own page for one branch ("WE Fashion" at wefashion.com/winkels/nieuwegein, or a store-locator page) is kept but flagged and taken after every other candidate, because a family business with two shops does the same; a shopping centre's page for a tenant is not flagged. `0` = off. At 2 places the row is kept with a flag. | `3` |
| `skip_open_24_7` | Skip places open around the clock. | `false` |
| `include_service_area` | Include businesses with no shop address that visit customers. | `true` |

## `signals`: the buying signals

### `review_complaints`

| Field | Meaning | Default |
|---|---|---|
| `on` | Use this signal. | `true` |
| `source` | `google`: the up to 5 reviews Google returns with each business (free). `apify`: an Apify search of all reviews for the keywords (paid). `both`. | `"google"` |
| `problem` | One sentence: what customers would see or experience. The AI looks for this. | (required when on) |
| `keywords` | Words in the reviews' language. Only reviews containing one go to the AI; the Apify search uses them too. Empty = every review goes to the AI (Google source only). | `[]` |
| `stars` | Star ratings to look at. | `[1, 2, 3, 4]` |
| `levels` | The answers the AI sorts each review into, each one plain sentence ending with a "Not when..." clause. Empty = `DEFAULT_LEVELS` with the problem filled in. | `{}` |
| `count_levels` | Which answers count in the *Review Signal* column. | `["clear"]` |
| `screener` | The AI that screens the reviews. `gemini`: Google's, free up to 500 requests a day (8 reviews in each). `jev`: TypeSafe's decision model through OpenRouter, paid (about $0.04 per 1,000 reviews), no daily limit; it needs `budgets.jev_monthly_usd`. After a change, reviews are screened again by the new one. | `"gemini"` |
| `apify_per_place` | Apify: most reviews to read per business per keyword. | `10` |

### `website`

| Field | Meaning | Default |
|---|---|---|
| `on` | Fill the *Website Signals* column. | `true` |
| `no_website_is_signal` | A business with no website of its own counts as a signal. A page on a listing site (a directory, a social network, a restaurant portal) is not a website of its own. Besides its fixed list, Leadvark treats a site as a listing site when 3 or more unrelated businesses in your area list it. | `false` |
| `checks` | A list of `{"label": "...", "has": [words]}` (fires when one word is on the site) or `{"label": "...", "lacks": [words]}` (fires when none is; a page with fewer than 50 readable words is not checked for missing words, because its text could not be read). A word counts only where a word starts: `book` is found in "book now" and "booking", never inside "facebook". No https and no mobile layout are always noted ("no mobile layout" only when the page names a viewport nowhere, also not in a script). | `[]` |

### `hours`, `rating`

| Field | Meaning | Default |
|---|---|---|
| `hours.on` / `hours.min_closed_hours` | Counts as a signal when the business is closed at least this many hours a week (from Google's opening hours). The *Hours Closed / Week* column is always filled. | `false` / `100` |
| `rating.on` / `rating.min` / `rating.max` | Counts as a signal when the Google rating is inside this range. | `false` / `0` / `5` |

### `ads`, `hiring` (Apify)

| Field | Meaning | Default |
|---|---|---|
| `ads.on`, `ads.google`, `ads.facebook` | Check Google's Ads Transparency Center (by the business's own domain) and Meta's Ad Library (by its Facebook page). | `false`, `true`, `true` |
| `hiring.on` | Check job ads. The job board tool covers about 60 countries; `leadvark check` says if yours is not one. | `false` |
| `hiring.job_titles` | Job titles related to what you sell, in the local language (a business hiring for that work has a current need in that area). | `[]` |
| `hiring.location` | The town or region to search jobs in. | `""` |
| `hiring.every_days` | Search the job board at most this often; matches in between use the last search. | `7` |
| `hiring.max_jobs_per_title` | Most job ads read per title. | `50` |

## `checks`: questions an AI answers about each business

Optional, and all off until the user says yes. Jev answers them (the paid decision model, through OpenRouter), so they need
its key and `budgets.jev_monthly_usd`, whichever AI screens the reviews. When Jev cannot answer, the plain rules decide.
[IDEAL-CUSTOMER.md](IDEAL-CUSTOMER.md) says which to use when, and how to write and try one.

| Field | Meaning | Default |
|---|---|---|
| `business` | Is it one of the kinds of business the user wants? Leaves out big chains (not with `leads.chain_min_places` = 0), public bodies, other kinds, and the ones in `offer.not_buyers`, before anything else is read. The next place takes the seat. | `false` |
| `category` | Which of the categories is it really? Corrects the *Category* column. | `false` |
| `website` | Is the website on its Google listing its own? Lets go of a directory's page, a dead address or another business's site, and keeps a right one the rules doubted. | `false` |
| `email` | Is the email its own? Refuses another company's (the web designer's, say). A head office's or another branch's is used when there is nothing better, and *Email Source* says so. | `false` |
| `own` | The user's own checks: a list of `{"name", "on", "looks_at", "words", "question", "answers", "do", "sure"}`. A sign or a note ends in "(AI check)". | `[]` |

## `budgets`: the spending locks

Google's free allowances reset at midnight US Pacific time, so the monthly and daily counts here follow that clock,
not the PC's.

| Field | Meaning | Default |
|---|---|---|
| `places_monthly.atmosphere` | Google searches a month that carry reviews (the daily run's type). Google gives 1,000 free. | `950` |
| `places_monthly.enterprise` | Google searches a month without reviews, used only after the first budget is spent. Another 1,000 free, but **shared with any other Google Maps use on the same billing account**, so off by default. | `0` |
| `places_monthly.pro` | Area lookups and onboarding's category tests. 5,000 free. | `4500` |
| `places_per_run` | Most Google searches in one run. | `120` |
| `apify_monthly_usd` | Most Apify dollars a month. `0` = nothing paid runs. | `0` |
| `jev_monthly_usd` | Most dollars a month for everything Jev is asked: the screener `jev` and the AI checks. When it is used up, the review cells stay blank and the rules decide alone until the next month. | `0` |
| `gemini_daily_calls` | Most AI requests a day. The free tier allows 500; past that the key needs billing turned on in Google AI Studio. | `300` |
| `gemini_per_minute` | AI requests a minute. 13 stays under the free tier's 15. With billing on, Google's rate-limits page gives the key's limit; above about 20 the screener sends several batches at once, because each answer takes a few seconds. | `13` |

## `speed`

| Field | Meaning | Default |
|---|---|---|
| `website_workers` | How many business websites are read at the same time, from 1 to 32. Each site mostly waits on the network, so more readers finish sooner: 6 suits a few hundred leads a day, 16 to 24 suits thousands. | `6` |

## Big daily volumes

Leadvark runs from a handful of leads a day up to 10,000. Before raising `leads.per_run` past a few hundred, ask
for the numbers:

```
.venv\Scripts\python.exe -m leadvark estimate --leads-per-day 5000
```

The calculator on your own page ("Open Leadvark") shows the same numbers. It says what that volume costs a month
(Google, the AI screener, any paid checks), how long each day's run takes, how many days the areas last at that
pace, and the exact settings to change. It measures your own last run when there is one; otherwise it uses typical
numbers from Leadvark's tests and says so. `--table` shows seven volumes from 50 to 10,000 leads a day side by
side.

What changes at volume:

- **Google is the main cost.** Past the 1,000 free searches a month, each search with reviews costs $40 per 1,000,
  less past 100,000 a month. Raise `budgets.places_monthly.atmosphere` and `budgets.places_per_run` together.
- **Google Cloud's daily limit.** Onboarding suggests a limit of 150 searches a day in Google Cloud, as a second
  lock. A plan past about 600 leads a day needs more: raise it to at least `budgets.places_per_run` (the estimate
  says so), or Google refuses the rest of each day's searches and the run stops early.
- **Gemini needs billing** once a day needs more than 500 requests (around 3,300 leads a day with the typical
  numbers), and then every request is paid: about $5 a month per 1,000 leads a day. Jev costs about $1.50 for the
  same and has no daily limit.
- **Areas run out faster.** A big volume searches many map squares a day; add areas or categories before the run
  report says none are left.
- **Excel output** starts a new numbered file every 25,000 leads. A Google Sheet holds about 370,000 leads (Google's
  10 million cell limit); the run warns well before it is full and never pays for leads it cannot write.
- **Each day's run takes longer**: about 3 hours for 10,000 leads with the typical numbers, more with the paid
  Apify checks. The Windows task allows 12 hours.
- **The database grows**: every business found is kept, so it is never paid for twice. At 10,000 leads a day that
  is roughly 25 to 50 GB a year in `data\miner.db`; keep the folder on a drive with room.

## `output`

| Field | Meaning | Default |
|---|---|---|
| `kind` | `sheet` (Google Sheet, through `sheet.json`), `excel` (`data\leads.xlsx`, made from the template; after 25,000 leads the next ones go to `leads-2.xlsx`, then `leads-3.xlsx`, and the run report names the file) or `csv` (`data\leads.csv`, for importing into other tools: Excel shows a CSV wrongly on many PCs). | `"excel"` |
| `daily_email` | Send one email a day with the result (sheet only). | `false` |
| `email_to` | Where to send it. Empty = the Google account that owns the sheet. | `""` |

## `schedule`

| Field | Meaning | Default |
|---|---|---|
| `days` | `MON` ... `SUN`: the days Leadvark runs. | Every day |
| `time` | Start time, 24-hour, the PC's own clock. | `"09:00"` |

After changing `schedule`, run `python -m leadvark schedule install` again.
