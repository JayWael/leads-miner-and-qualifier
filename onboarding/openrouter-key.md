# Making your OpenRouter key (for Jev, the paid AI)

About 5 minutes. Only if you chose **Jev** to screen the reviews, or if you want the **AI checks** (is it the kind of
business you want, is the website its own, and so on). To screen reviews for free with Gemini, use
[gemini-key.md](gemini-key.md) instead.

Jev is an AI model that does one thing: it reads a text and picks one answer from a list. TypeSafe makes it, and
OpenRouter sells access to it. You buy credit first and each review takes a tiny amount of it, so there is no bill
afterwards.

1. Open https://openrouter.ai and sign up (or sign in).
2. Open https://openrouter.ai/settings/credits and add credit. **$5 is plenty to start with**; OpenRouter adds a small
   fee ($0.80 on $5). Leave automatic top-up off.
3. Open https://openrouter.ai/settings/keys and click **Create key**. Name it "Leads Miner and Qualifier" and give it a
   **credit limit** of a dollar or two. That is a second lock: even if the key leaked, nobody could spend more with it.
4. Tell Claude you have it. Claude opens Notepad: copy the key, paste it on the first line in Notepad, save, and close
   Notepad. OpenRouter shows a key only once; if you lose it, delete it there and make a new one.

Claude then checks it by asking OpenRouter about the key itself, which is free.

## What it costs

About $0.04 for 1,000 reviews. A day of 20 leads screens about 25 reviews (more if Apify searches all reviews), so a
month costs about 3 cents. The four AI checks together cost about $0.08 for 1,000 leads: another 5 cents a month at that
pace. The miner also has its own limit, `budgets.jev_monthly_usd`: it counts what every answer
cost and sends nothing once that limit could be passed.

## What it is used for

- **Reviews** (if you chose Jev for them): it sorts the ones that contain your keywords into your answers ("clear", "hint",
  "no") and picks the sentence that shows it.
- **AI checks** (the ones you switched on): it picks an answer to one question about a business.

The miner sends public text only: the review, what Google lists about the business, a part of its website. With it goes your
own description of the problem and of the customers you look for. Nothing about you or your customers.

## If it fails

| The check or the report says | What to do |
|---|---|
| "did not accept the key" | Paste the key again (Claude reopens Notepad); make sure nothing else is on the line. |
| "your OpenRouter credit, or this key's own limit there, is used up" | Look at https://openrouter.ai/settings/credits, then at the key's own limit on the keys page. Until then the review cells stay blank and the AI checks are skipped. |
| "its spending limit is reached, or it was switched off" | Raise the key's limit on the keys page, or make a new key. |
| "your Jev budget for this month is used up" | That is the miner's own limit. Claude can raise `budgets.jev_monthly_usd` after your yes. |
