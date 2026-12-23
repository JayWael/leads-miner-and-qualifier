<img src="docs/images/logo.svg" alt="" width="84">

# Leadvark

**Fresh local leads every day, each checked for signs it needs what you sell.**

Created by **[Jay Wael](https://www.jaywael.com)**, who builds systems that find and qualify leads, from the internet
to the CRM. See his work at **[www.jaywael.com](https://www.jaywael.com)**.

You built a service, and now you need clients for it. Tell Leadvark what you sell, to which kind of business, and
where. Every day it searches Google Maps, skips every business it has already found, reads each new business's own
website and reviews, and adds the new ones to your Google Sheet (or an Excel file) with the reasons to call that it
found next to each one, the likeliest first:

> **Harbour Lane Bistro**, Manchester, +44 161 496 0101, bookings@harbourlane.example
> Review signal: 1. *"Then we saw a mouse run along the skirting board near our table." (Google review, 2026-11-20)*
> Closed 108 hours a week. Signals found: 2.

*(A made-up example for a pest-control company looking for restaurants.)*

A web designer gets shops whose website has no mobile layout. A cleaning company gets gyms whose members complain
about the showers. You describe the trade and the problem: nothing about either is built in.

![Leadvark's own page: today's leads, a map of the area that shows what is searched so far, and one lead with the reason to call it](docs/images/page.png)

*(Leadvark's own page, with made-up businesses. It runs on your PC and opens with a double-click.)*

It runs on your own Windows PC, with your own free Google keys. Your own [Claude Code](https://claude.com/claude-code)
sets it up with you: it asks plain questions, a few at a time, tests your answers against Google, shows you a dry
run, and only then makes the first real run. No subscription, no shared lead database.

> **Status: version 0.6.** Every part has automated tests that run offline, on GitHub,
> for every change. Before release it was run live, from onboarding to the daily email, for different trades in
> several countries. See [CHANGELOG.md](CHANGELOG.md).

## What it found in real tests

Eight test runs in December 2026, each for a different service:

| You sell | It looked at | What a customer had written there |
|---|---|---|
| Pest control | Restaurants in Manchester | Several mice came out and ran around our table during the Sunday roast. |
| Air-conditioning repair | Gyms in Valencia | We train at 31 degrees at nine in the evening, without decent air conditioning. *(from Spanish)* |
| Commercial cleaning | Gyms in Dublin | The men's showers are rusty, dirty and only partly working. |
| Night cleaning | Gyms in Lyon | The washrooms smell strongly of damp and stale air. *(from French)* |
| Laundry and clean linen | Guest houses in Edinburgh | The bedding looked very old and did not seem clean. |
| Bookkeeping staff | Accounting firms in Lakewood, Colorado | Over a month of calls and emails, and still no answer. |
| Online appointment booking | Dentists in Columbus, Ohio | A simple repair was booked for 3:40. I got out at 6:00. |
| Managed Wi-Fi | Hotels in Milan | The internet is down, so the smart TV plays nothing either. *(from Italian)* |

*(Real reviews, retold in short and without the business's name, out of fairness to the owners. In your own list you get the
exact sentence, word for word, next to the name and the phone number.)*

## Why it is different

| | What you get | Why it matters |
|---|---|---|
| **Reasons, not just phone numbers** | Each lead is checked for evidence of the problem you fix: the exact sentence from a Google review, a gap on its website ("no online booking"), long closed hours, and, with the optional paid checks, ads it runs or jobs it posts. What it finds is written next to the lead, and each day's leads come sorted with the most reasons first. | You call the likeliest buyers first, and open with their problem, not a cold pitch. |
| **Quotes nobody made up** | The AI only points at a sentence; Leadvark copies that sentence word for word from the review. | No invented "evidence" in front of a customer. |
| **Never the same business twice** | It remembers every business it has seen and every one already in your sheet. | Your list grows only with new names, and no business is bought or checked twice. |
| **Yours, on your PC** | Your keys, your sheet, your data. Nothing is sent to us: there is no server of ours. | No vendor holds your list, and no competitor buys the same one. |
| **Free to start, honest about cost** | Free up to about 140 leads a day, seven days a week. Before anything paid, it measures a dry run in your area and shows the monthly cost and the most its limits allow. Every paid service has a hard cap. | No surprise bills. |
| **Aimed at your ideal customer** | You say who you want and who you don't. Optional AI checks leave out big chains, public places and the kinds you named, and the next business takes the seat. Your own AI agent can add checks for your trade, try them on real businesses first, and tune them with you each week. | More of each day's list is worth a call, and it gets better the longer you use it. |
| **Any trade, any country, any language** | Tested on real businesses in 12 countries and 8 languages (English, German, French, Spanish, Italian, Dutch, Japanese, Arabic). | It fits your niche, not a template. |
| **A page to call from** | One lead at a time: the number to call, the customer's own words, the signs found. One button gets more leads, one switch turns the daily run on or off. | No spreadsheet skills needed to start calling. |
| **Set up by talking** | Claude Code asks plain questions, tests your answers against Google, shows a dry run, then starts the daily runs. | No settings files, no code. |
| **Grows with you** | From 10 leads a day to 10,000. A calculator on your page shows the cost of any volume first. | Start small; grow when it pays. |
| **Honest blanks** | A blank cell means "not checked", never "no". Rows with faults are held back with the reason. | You can trust what is written. |

## Is this for me?

- **Yes, if you built a service and are looking for your first clients.** Maybe you made it with your own Claude, and the
  next question is who to sell it to. This gives you names to contact every day, the likeliest first.
- **Yes, if you already sell to local businesses** (an agency, a trade supplier, a B2B service) and want new ones all the
  time.
- **For calls, and for email too.** Every lead has a phone number, unless you turn that rule off. About 4 in 10 also have
  an email, taken from the business's own website (104 of 236 businesses in live tests; your trade will differ). Leadvark
  finds the leads. You write to them or call them yourself: see [Responsible use](#responsible-use) first.
- **10 leads a day, or 500, or up to 10,000.** Up to about 140 a day is free, and
  [this table](#more-leads-a-day) shows what more costs.
- **Not for** finding private people, or businesses that are not on Google Maps. It needs a Windows PC.

| | Lead database | Google Maps scraper | By hand | **Leadvark** |
|---|---|---|---|---|
| Fresh every day | Rarely | Yes | Yes | **Yes** |
| Checks each lead for a reason to call | No | No | Yes, slowly | **Yes** |
| Skips businesses you already have | Sometimes | Rarely | If you remember | **Always** |
| Your data stays with you | No | Depends | Yes | **Yes** |
| Cost for 100 leads a day | A monthly seat fee | Per row | Your hours | **Free** (inside Google's free amounts) |

## What it costs you

Leadvark itself is free (MIT licence). You need a paid Claude plan for Claude Code: onboarding (30 to 45 minutes of
conversation) and any check-ins use some of your plan's usage. The daily runs use none: they are a plain program
that Windows starts, with no AI agent in the loop.

At up to about 140 leads a day, every day of the week, the services below cost nothing: Leadvark stays inside their free allowances
by default.

| Service | What it is for | Cost |
|---|---|---|
| Google Places API | Finding businesses, their phone, website, hours and up to 5 reviews | **Free for 1,000 searches a month.** One search returns up to 20 businesses. Leadvark stops at 950 by default. Google asks for a billing account (a card) even for free use; you can also set a daily limit in Google Cloud as a second lock. |
| **The AI that screens the reviews**, your choice: Gemini | Sorts each review by the problem you fix | **Free key, no card**, up to 500 requests a day (about 3,000 leads). Above that Google needs billing: about $0.14 per 1,000 reviews. |
| or Jev (TypeSafe's decision model, through OpenRouter) | The same job | **Paid, cents a month:** about $0.04 per 1,000 reviews, from credit you buy first ($5 is the usual start, plus a small fee). No daily limit. Off unless you choose it and set a monthly cap. |
| AI checks (optional) | Jev also checks each business: is it the kind you want, is the website its own, whose email is it | About $0.08 per 1,000 leads for all four, from the same credit. Off unless you turn them on and set a monthly cap. |
| Apify (optional) | Searching *all* of a business's reviews for your keywords, Google and Facebook ads, job ads | Free plan: $5 of credit a month. Off unless you turn it on and set a monthly cap. |
| Google Sheets + Apps Script | Your lead list and the daily email | Free. |

Before the first real run, Leadvark measures a small dry run in **your** area and **your** trade and shows you what
your chosen volume will use each month ("about 380 of your 950 free searches"). How many leads one search finds
depends on the trade and the town, so the estimate is measured, never guessed.

### More leads a day

It can mine up to 10,000 leads a day. Past the free allowances, Google charges per search. Gemini needs a paid
key from about 3,000 leads a day, and there Jev costs far less. Rough costs with typical numbers (every day of the month, the
optional Apify checks off, the total with Gemini):

| Leads a day | Google searches a month | Google | AI screener: Gemini | or Jev | Total a month | Per lead | Hours a day |
|---|---|---|---|---|---|---|---|
| 50 | 330 | $0 | free | $0.08 | $0 | $0.000 | 0.0 |
| 140 | 930 | $0 | free | $0.21 | $0 | $0.000 | 0.1 |
| 500 | 3,270 | $91 | free | $0.76 | $91 | $0.006 | 0.4 |
| 1,000 | 6,540 | $222 | free | $1.51 | $222 | $0.007 | 0.9 |
| 2,500 | 16,320 | $613 | free | $3.78 | $613 | $0.008 | 2.2 |
| 5,000 | 32,610 | $1,264 | $27 | $7.56 | $1,291 | $0.009 | 2.9 |
| 10,000 | 65,220 | $2,569 | $53 | $15.12 | $2,622 | $0.009 | 3.4 |

These are estimates, not quotes: your trade and town change every number. For your own figure, run
`python -m leadvark estimate --leads-per-day 2000` (any number up to 10,000). After a dry run in your area it uses your
measured numbers and lists the settings to change. Prices come from the services' public price lists (the source
and date are in `leadvark/costs.py`). Big volumes need areas big enough to hold that many businesses: the estimate says
how long yours will last.

## What you need

- Windows 10 or 11, and [Python 3.11 or newer](https://www.python.org/downloads/) (tick "Add python.exe to PATH").
- [Claude Code](https://claude.com/claude-code), on any paid Claude plan.
- A Google account (for the Places key, the free Gemini key and the sheet). Google asks for a card before it gives
  a Places key, even for the free searches.

## Start

1. Download this repo (green **Code** button, then **Download ZIP**, and unzip it), or `git clone` it.
2. In the folder, right-click `setup.ps1` and choose **Run with PowerShell**. It makes a private Python environment
   inside the folder; nothing else on your PC changes.
3. Open the folder in Claude Code and say **"start onboarding"**.

Onboarding takes about 30 to 45 minutes, most of it making the two keys. Claude never asks you to paste a key
into the chat: it opens a Notepad window for each key, and the key stays in a file on your PC that git never uploads.

## Your page

Double-click **Open Leadvark** in the folder (if Windows asks, choose **Run**). Your browser opens a page that only
this PC can reach:

- **Before setup** it shows what to do next and what is already done.
- **After setup** your newest leads are on the left and one call is on the right: who to call, the number (click the
  icon next to it to copy it), what a customer wrote with your own search words marked, and every sign that was found.
  The arrow keys go through the list.
- **The map is your area**, on Leadvark's own search grid, whether that is one town or a whole country. Dark squares are
  searched, light ones are still to dig. Next to it: how long the area lasts at your pace, and how much of your monthly
  limit of Google searches is used.
- **The calculator** says what 5 to 10,000 leads a day would cost you each month. Push the cart along its rail: it shows
  what that volume needs, your own limits next to it, and which of them are too small. To change to it, copy the sentence
  under it to Claude Code, which shows you the cost and waits for your yes.

  ![The calculator: a cart on a rail for the number of leads a day, and what that number needs and costs a month](docs/images/calculator.png)

- **While a run is on** it shows the work as a mine. A lamp looks through what you already have, a pick digs up the map, a
  magnifying glass reads the websites, a sieve keeps the reviews that matter, and a cart brings the leads to your list.
  The small cart on the rail stands at the step the run is really on.
- It shows the 200 newest leads. All of them are in your Google Sheet or Excel file.
- To change what you sell, the area or the signs to look for, tell Claude Code: it tests the new answers first.

![The five steps of a run, drawn as a mine](docs/images/mine.gif)

## How it works

1. **Map squares.** Your area is cut into squares about 11 km tall. Each square is searched once per kind of
   business. Google returns at most 60 places per search, so a square that hits 60 is cut into four smaller squares,
   down to about 280 m. Every square and every place is remembered: a place already found is never fetched or
   checked again. After 120 days a square is searched once more to catch new businesses; that costs one search like
   any other, and the places already known in it are skipped at no extra cost.
2. **Free filters first.** Closed businesses, places outside your country, no phone number, too few reviews,
   chains, names you excluded, and every business already in your sheet are dropped before anything else is spent. If you
   turned on the AI check for your ideal customer, Jev is then asked what each business left is, and one that does not fit
   makes room for the next.
3. **The business's own website.** Its email (only one printed on its own pages), its Facebook page, and your
   website checks (for example "no online booking"). Pages that belong to someone else are dropped: a same-named
   business in another town, a domain taken over by a casino, an internet provider's notice page.
4. **Reviews.** Reviews that contain your keywords and have the stars you chose go to the AI you picked in the setup,
   **Gemini** (Google's, free) or **Jev** (TypeSafe's decision model, a few cents a month). It sorts each one into
   "clear", "hint" or "no" for the problem you described and points at the sentence that shows it. In a test on 207
   real reviews in 8 languages, which Claude had read and sorted first, Gemini agreed on 91% and Jev on 95%. The quote
   in your sheet is that exact sentence: the AI cannot invent words.
5. **More signals** (optional): hours closed per week, a rating range, no website, Google or Facebook ads, a job ad
   related to what you sell.
6. **Checked before writing.** Rows with provable faults are held back with the reason; the rest are added to the
   bottom of your sheet or file. A Google Sheet is read back to confirm every cell arrived as sent.

**A blank cell means "not checked", never "no".** 0 in *Review Signal* means the reviews were read and none showed
the problem; blank means they could not be read.

Then a Windows task runs it on the days you chose, with no window on your screen. With the Google Sheet it also
sends you one email a day: "12 new leads added" or "No new leads today", with the reason. (The email goes through
your sheet, so with the Excel or CSV file there is none; each day's result is in `data\daily\`.)

## Your keys and your data

- Keys live in `google-places-key.txt`, `gemini-key.txt`, `openrouter-key.txt` and `apify-key.txt` in this folder. `.gitignore` keeps them,
  `settings.json`, `sheet.json` and `data/` out of git, and a scan blocks any commit that contains something shaped
  like a key.
- Everything Leadvark learns stays in `data/` on your PC. What leaves your PC:
  - **Google Places**: your search words and map squares.
  - **Gemini, or OpenRouter for Jev** (the one you chose): the text of the reviews to screen, with the problem you
    described. On Gemini's free tier Google may use what is sent to improve its products; OpenRouter does not train on it.
  - **OpenRouter for Jev, for the AI checks you turn on**: what Google lists about a business, a part of its website, and
    your own words for the customers you look for.
  - **Apify** (only for the checks you turn on): Google place IDs with your review keywords, website addresses
    (Google ads), Facebook page addresses (Facebook ads), or your job titles and area (job ads).
  - **The businesses' own websites**: Leadvark reads a few pages of each, like a visitor, from your internet
    connection, so the sites see your IP address. It names itself as a program (`Leadvark`), never as
    a browser, and skips any site whose robots.txt asks programs to stay away. It also looks up each email
    address's mail server (a DNS lookup, as any email program does).
  - **Your own Google Sheet**, which also sends you the daily email. With the Excel or CSV file, nothing is sent.

## Responsible use

Leadvark finds businesses and reasons to call them. How you contact them is your responsibility, and the rules
depend on where you and they are. Some to know before the first call or email:

- **United States:** the Telephone Consumer Protection Act (TCPA) and the
  [National Do Not Call Registry](https://www.donotcall.gov/) cover calls and texts, and the CAN-SPAM Act covers
  commercial email (an honest subject, your postal address, a working opt-out).
- **United Kingdom:** check numbers against the [TPS and CTPS](https://www.tpsonline.org.uk/) before calling. Under
  PECR, emailing sole traders and partnerships needs their consent. The regulator is the [ICO](https://ico.org.uk/).
- **European Union:** a sole trader's phone number or email is personal data under the
  [GDPR](https://commission.europa.eu/law/law-topic/data-protection_en). You need a lawful reason to use it, must
  say where you got it, and must stop when asked.
- **Small businesses often list the owner's own mobile.** Treat it as a person's number, not a switchboard.
- **Google Maps Platform's [terms](https://cloud.google.com/maps-platform/terms)** limit how Places content may be
  stored and used. Read them for your use.

This is a starting list, not legal advice.

## Commands

Claude runs these for you; they are listed so you can see there is nothing hidden.

| Command | What it does |
|---|---|
| `python -m leadvark check` | Tests every key, the sheet and the settings. Spends nothing. |
| `python -m leadvark run --count 10 --dry-run` | A full run that writes nothing. |
| `python -m leadvark run` | A real run (no email). `--resume` continues today's stopped run: the same number of leads, and no search is paid for twice. |
| `python -m leadvark daily` | The daily job the Windows task starts: a self-check, a real run, and the daily email. Once a day. |
| `python -m leadvark estimate` | What your plan will use each month, measured on your own runs. |
| `python -m leadvark estimate --leads-per-day 2000` (`--days 30`, `--table`) | What any daily volume up to 10,000 would cost and how long each run would take. Writes nothing. |
| `python -m leadvark status` | This month's usage against your budgets. |
| `python -m leadvark ui` | Opens your page in the browser, the same as double-clicking **Open Leadvark**. |
| `python -m leadvark schedule install` / `show` / `remove` | The daily Windows task. |
| `python -m leadvark selftest` | A fast check of the install that uses no internet. |
| `python -m leadvark key places` (or `gemini`, `openrouter`, `apify`) | Opens that key's file in Notepad, so the key never passes through the chat. |
| `python -m leadvark sheet-setup` | Connects your Google Sheet (onboarding). |
| `python -m leadvark try-area "<place>"` | Shows how Google understands an area name (onboarding; free). |
| `python -m leadvark try-category --area "<place>" --type <type> --query "<words>"` | Shows what one category finds in a small square of the area (onboarding; free). |
| `python -m leadvark try-check "<name>"` (`--count 30`, `--left-out`, `--fresh`) | Tries one AI check on businesses already found and compares its answers with yours. Writes nothing to your list. Costs a fraction of a cent. |
| `python -m leadvark forget <place id>` | Lets a held-back or skipped business be tried again. |

(Use `.venv\Scripts\python.exe` in place of `python`.) `python -m leadvark --version` shows which version you have;
put it in any bug report.

## More of the right businesses

Leadvark finds businesses in your trade. Which of them are worth a call for **you** is something only you know, so this part
is a conversation too. Tell your agent once a week which leads were good and which were not. It then:

1. **Writes your ideal customer down**, in your words, and keeps a log of what it changed for it.
2. **Turns on the AI checks that help** (after your yes): is this the kind of business you want or a big chain, which kind is
   it, is the website its own, is the email its own. In a test on 572 real places the first one left out 44 of the 68 that did
   not fit, and none of the 378 that did.
3. **Adds checks for your trade.** "Can customers book online?", "Is it open to the public?": a question, its answers, and
   what each one does, in your settings and without code. It tries them on real businesses from your area before they count.
4. **Looks at what was left out**, so that no rule quietly costs you good customers.

The guide it follows is [docs/IDEAL-CUSTOMER.md](docs/IDEAL-CUSTOMER.md). It is written for Claude Code, Codex or any other
agent that can work in a folder ([AGENTS.md](AGENTS.md) points them to it).

## Updating

1. Get the new version: `git pull` in the folder, or download the new ZIP and copy these from your old folder into
   the new one: `settings.json`, `sheet.json`, the `*-key.txt` files and the `data` folder.
2. Run `setup.ps1` again (it updates the packages).
3. Ask Claude Code to run `leadvark check`. If "Google Sheet" says **UPDATE**, the script in your sheet needs the new
   copy: Claude walks you through it (about 3 minutes, see `onboarding/google-sheet.md`).
4. From a version before 0.6, when this was called "Leads Miner and Qualifier": ask Claude Code to set up the daily run
   again, because the command has the new name too. The old Windows task goes away by itself then.

[CHANGELOG.md](CHANGELOG.md) says what changed in each version.

## For developers

[docs/DEVELOPER.md](docs/DEVELOPER.md) explains how it is built, [docs/DECISIONS.md](docs/DECISIONS.md) what was
chosen, tried and dropped, [docs/SETTINGS.md](docs/SETTINGS.md) every
setting, and [ROADMAP.md](ROADMAP.md) what comes next. `tests\run_all.py` runs every test offline, and
`tools\audit.py` runs every quality and security check (tests, secret scan, known-vulnerable packages, linters).

## Who made it

[Jay Wael](https://www.jaywael.com) builds systems that find and qualify leads, from the internet to the CRM. To see
what else he has built, or to get in touch: **[www.jaywael.com](https://www.jaywael.com)**.

## Licence

MIT: see [LICENSE](LICENSE). The page's icons are from
[Lucide](https://lucide.dev), free under its own licence: see [docs/ICONS.md](docs/ICONS.md).
