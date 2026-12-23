# Roadmap

Ideas for later, roughly in order of value. Each has a reason; none is promised.

## Next

- **Refresh older rows.** Each run also re-checks a few older leads (still open? new phone? new complaint in the
  reviews?) and updates a "Last checked" column. Rows written
  while the AI screener or Apify was down go first: their blank cells mean "not checked", and today nothing goes
  back to check them.
- **Only leads with a reason** (`leads.min_signals`). Today every new business that passes the free filters is
  written, sorted so the ones with the most signals come first; one with no signal is still a lead with a phone. A
  setting could hold back the ones with fewer than N signals (kept in the store, so they are not paid for again if
  the user lowers it). The cost: a day would need more searches for the same number of rows.
- **A "Not leads" tab.** Businesses the filters dropped, with the reason, so a user can see what the rules cost
  them and loosen one. Today the counts are in each run record only.
- **Pool left.** A line in the daily email: how many candidate businesses are still waiting in the user's areas, so
  they know weeks ahead when to add an area.
- **A review age limit** (`max_review_age_years`). A complaint from 6 years ago counts the same as one from last
  month. The quote shows the age, so the user can see it today;
  a setting would let old complaints stop counting. Apify gives only "N years ago", so the limit can only be rough.
- **Spot big chains without the AI check.** `checks.business` leaves out most national brands (44 of 68 clear misfits
  in the test, and nearly every chain). With it off, a brand with one branch in the searched squares is only flagged, when
  its website is a branch page (`filters.branch_page`), or named by the user (`leads.skip_name_words`). A list of
  national brands per country, or the brand's own store finder, could close the gap for free.
- **`try-check` for the website, email and category checks.** Today it tries `business` and the user's own checks, which
  are the ones whose words the user can change.
- **Refill the seats of a website check without a limit.** A check of the user's own that leaves businesses out after
  reading their website has as many spare places as leads asked for (`run.SPARE_PLACES`). Leaving out more than half
  brings a short run, which says so.
- **Search only the area's own box when it is smaller than a map square.** A search covers a whole grid square (about
  11 km), so for a small circle most of its 60 answers lie outside (kept, never leads). Clipping the search to the
  area would roughly halve searches per lead for small areas, which matters at big daily volumes where Google is
  most of the bill. A square would then be "done" only for that area, so widening the area later must reopen it.
- **Apify review searches side by side at big volumes.** Batches of 200 places run one after another, a few minutes
  each; at thousands of leads a day with the paid review search on, that is hours. Two or three at once would fit a
  paid Apify plan (the free plan's memory limit refuses them).
- **Keep less of each place in the database.** The store keeps each place's full record (with its reviews) so a
  place is never paid for twice. Keeping only what the rules and the known-business gate need, and the place ID,
  would make the database smaller and keep less of Google's content on the PC (Google Maps Platform's terms limit how
  long Places content may be kept).
- **Pause and resume shortcuts** on the desktop, for users who never open Claude Code between runs.
- **Edit the review answers on real reviews during onboarding.** Label 20 real reviews with the user, then compare
  the AI's answers before the first run.
- **A business's page on someone else's site.** A listed website can be a shopping centre's shop-guide page, so the
  website checks describe the centre's page. By its address alone it looks like a chain's branch page
  (`mall.example/shop_123/`); telling them apart needs more evidence, for example the same site listed by other
  businesses that do not share the name.
- **Areas across the 180° line of longitude** (Fiji, the Aleutians). The square grid cannot cover a box that
  wraps around; today the run names such an area in a warning and skips it. The fix splits the box in two.
- **Cache Apify reviews per place, not per batch.** A resumed run makes different batches, so a batch bought before
  the stop is bought again. The cost stays inside the Apify cap; caching per place would avoid it.
- **Connect to the address that was checked.** A business's website is checked to be on the public internet before
  it is read, and the connection then looks the name up again. A hostile name server could answer differently the
  second time; connecting to the checked address closes that gap.
- **Trim the database at big volumes.** Every place found is kept so it is never bought twice: 25 to 50 GB a year
  at 10,000 leads a day. Old reviews inside rejected places could be dropped, keeping only what the "already seen"
  check needs.
- **Split the longest functions.** Radon rates a few functions as very complex (`tools/audit.py` lists them;
  `run.run` and `reviews.apply` are the biggest). Each is one fixed order of steps and is tested, so this is for
  readability, not a known bug; split one only when a change touches it.

## Known limits

Seen with real businesses before the release. None writes something untrue; each costs an email, a hint or time.

- **An email that stands only in the page's hidden data** (schema.org JSON-LD) or as a scrambled address on the home
  page is not found: about 1 blank email in 20 leads.
- **A home page that takes more than 25 seconds** leaves no time for the contact page, and the row does not say so.
- **A website that does not answer is waited for twice**, up to 100 seconds more in a small run.
- **A chain with two web addresses** gets its "small chain?" flag on some of its rows only.
- **The AI checks miss some and never see everything.** Jev knows brands by name, not small regional chains, and it sees the
  listing or a part of the website, nothing else (DECISIONS.md, part 6, has what it got wrong).
- **The AI can point at a true sentence that says little on its own** ("Left at 4:05 pm.").
- **The centre of a named area is the middle of Google's box around it**, which can be a few km from the town hall. It
  changes the order of the search, not what is found; a circle around a point is exact.
- **The page opens Google Sheets, not your sheet**, because the sheet's script does not tell its own address.

## Later

- **Email checks beyond MX**: catch-all domains, role addresses; only if users ask for email outreach.
- **Mac and Linux**: the scheduler (`schedule.py`) and Notepad steps are Windows-only; everything else is portable.
- **More review sources** (TripAdvisor, Yelp) through Apify, for trades where Google reviews are thin.
- **A sheet "Status" column the miner never touches**, with a filter view for calling.
- **More languages for contact-page hints** in `website.py` (today: English, Spanish, Portuguese, German, French,
  Italian, Dutch words).

## Not planned

- **Calling, emailing or messaging the businesses.** The miner finds and qualifies leads; what the user does next
  is theirs.
- **Scraping Google Maps pages directly.** The official API is cheaper at this volume, and stable.
