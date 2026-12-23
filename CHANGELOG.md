# Changelog

## 0.6.1 (2026-12-24)

- **The README shows what it found in real tests:** eight services, eight kinds of business, and what a customer had written
  about each. Nothing in the program changed.

## 0.6.0 (2026-12-23)

- **The name is now Leadvark**, with a logo of its own: a tunnel dug down and across to one lead. It was called "Leads Miner
  and Qualifier" before. What it does is the same.
- **The command has the new name too:** `python -m leadvark` in place of `python -m miner`, and the page opens with "Open
  Leadvark". If you already had a daily run, ask your agent to set it up again: the new Windows task takes the place of the
  old one. Your settings, keys, sheet and everything it remembers stay as they are.

## 0.5.1 (2026-12-23)

- **Your own AI checks see where a button leads.** A check on the website now also gets the links and buttons that match its
  words, so a "Reserve" button that opens a booking service is told apart from a heading or an email address.
- `leadvark try-check` on a website check picks only businesses that list a website of their own, and `leadvark check` names the
  checks that are on but were never tried on real businesses.
- The guide for your agent is stricter: try a check before it may leave anybody out, change a setting before the next run,
  and find a rule for a wrong lead, not just its name.

## 0.5.0 (2026-12-23)

- **AI checks for your ideal customer.** Four optional questions that Jev answers about each business: is it the kind you want
  or a big chain, a public body or a kind you named as unwanted; which of your categories is it really; is the website its
  own; is the email its own. A business that does not fit makes room for the next one, so the run still brings the number you
  asked for. All four together cost about $0.08 per 1,000 leads. They are off until you say yes: tell your agent "turn on the
  AI checks". They need an OpenRouter key and a monthly limit.
- **Your own checks, without code.** Your agent can add any question that matters in your trade to your settings: its answers,
  and whether each one counts as a sign, is a note, or leaves the business out. `leadvark try-check` tries it on real
  businesses from your area first and compares its answers with yours.
- **A guide that brings the list closer to your ideal customer**, for Claude Code, Codex or any other agent:
  `docs/IDEAL-CUSTOMER.md`. New: `AGENTS.md`, for agents that look for that file.
- Onboarding now asks who your ideal customer is, and who is not (`offer.not_buyers`).
- `leadvark status` and your page show what Jev cost this month, also when only the checks use it.
- Nothing changes for a setup that does not turn the checks on.

## 0.4.0 (2026-12-23)

- **Choose the AI that screens your reviews.** Gemini stays the default and free. New: Jev, TypeSafe's decision model,
  through OpenRouter. It is paid, about $0.04 per 1,000 reviews, with a monthly limit you set (`budgets.jev_monthly_usd`)
  and no daily one. To switch, tell Claude Code "use Jev for the reviews": it helps you make the key and asks for the
  limit. The calculator and the estimate show what both would cost.
- **Every day of the week.** New setups run seven days a week unless you choose fewer, and the costs are counted for 30
  days a month. Your own saved days stay as they are.
- The costs of the AI screening are now counted from the number of reviews, which is closer to what is really used.

## 0.3.0 (2026-12-18)

The first public release.

- **Finds businesses on Google Maps, square by square.** Your areas are cut into map squares; a busy square is split
  until Google can list all of it. Every square and place is remembered, so a place already found is never bought
  or checked again, and a square is searched once more after 120 days for new businesses.
- **Free filters before anything is spent:** closed businesses, places outside your areas or countries, no phone,
  too few reviews, chains (the same name or website at several places), names you excluded, and every business
  already in your list. A place whose website is a brand's page for one branch is flagged and taken last.
- **Reads each business's own website:** an email printed on its own pages, its Facebook page, a mobile layout, and
  your own "has" / "lacks" word checks, in any language. Pages that belong to someone else are dropped. robots.txt
  is obeyed.
- **Screens reviews for the problem you fix** with Gemini's free tier and quotes the exact sentence. The first
  answer for a review sticks, so a rerun never changes it or pays for it again.
- **Optional paid checks through Apify**, each with a monthly dollar cap: all of a business's reviews searched for
  your keywords, Google and Facebook ads, and job ads.
- **Writes to your Google Sheet** (with a daily email), **an Excel file** (a new file every 25,000 rows) **or a
  CSV**. Faulty rows are held back with the reason; every row sent to the Google Sheet is read back.
- **Runs itself:** a Windows task on the days you choose, with one email a day (with the Google Sheet) and a
  same-day resume after a passing failure. The email's subject counts the whole day's leads.
- **A page of its own:** double-click "Open Leadvark" to see the newest leads one at a time, with a run, a trial
  run and the daily run one click away, a map of how much of your area is searched, and a calculator for any volume.
  While a run is on, the page draws its five steps as work in a mine. Only this PC can reach it.
- **Set up by your own Claude Code:** plain questions, area and category tests against Google, a dry run, and a
  measured cost estimate before the first real run.
- **Up to 10,000 leads a day.** `python -m leadvark estimate --leads-per-day N` shows the cost and run time of any
  volume, and the limits to set: inside the free amounts while the estimate is free, and with the most they allow
  stated when it is not. It also says when Google Cloud's own daily limit, set in onboarding, must be raised. The store is one SQLite file; website reading and AI screening run in parallel; an offline load test
  (`tools/load_test.py`) runs a full 10,000-lead day with every service faked. Memory stays at a few hundred MB
  with a long history (a million rows already written: about 300 MB).
- **One bad site, batch or outage never stops a day:** a broken or endlessly slow website is "not read", an
  unreadable AI answer skips only its batch, an AI outage stops the screening early, a Google outage stops the
  search after 5 failures and the next firing searches again for the rest of the day's number, an answer cut off
  halfway is retried (a paid start is never sent twice), an odd field in an answer costs that field only, a damaged
  file is rebuilt or stops the day safely, and only one run goes at a time. When this PC loses its own connection while
  websites are being read, the run waits and goes on where it was. A website is reported as gone only
  after it failed twice, each time with this PC online.
- **Never spends past your caps:** every answer a paid service sends is counted, even one cut off halfway, and a
  paid Apify run that may have started without our hearing back is counted at the most it can cost.
- **Built to be trusted:** keys stay in git-ignored files and never pass through the chat, the offline tests run on
  GitHub for every change (among them a fault test that breaks Google, Gemini, Apify and the websites in every way
  we know of and checks the same promises each time), a secret scan runs before every commit, and `tools/audit.py`
  runs the standard quality and security checks.
