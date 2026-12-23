# Making your free Gemini key (the review screener)

Only if you chose Gemini to screen the reviews. For Jev, use [openrouter-key.md](openrouter-key.md) instead.

About 3 minutes. No card needed.

**One rule matters: the key must live in a Google project with no billing.** A key in a project that has a billing
account (for example the project of your Places key) is a paid key: Google bills every request and the free limits
do not apply. AI Studio shows which one you have in its **Billing Tier** column.

1. Open https://aistudio.google.com/apikey and sign in with your Google account. Accept the terms if asked.
2. Click **Create API key**. Name it "Leads Miner and Qualifier". Under the project, choose **Create project** (any name), then
   **Create key**.
   - If Google says you have reached your project limit, choose an existing project instead, but only one whose
     **Billing Tier** shows **Free tier** on the API keys page. Never the project of your Places key.
3. On the API keys page, check that your new key's **Billing Tier** says **Free tier**.
4. Tell Claude you have it. Claude opens Notepad: copy the key (the copy icon), paste it on the first line in
   Notepad, save, and close Notepad.

Claude then checks it by asking Gemini for its list of models, which is free.

## What it is used for

Only to sort reviews that contain your keywords into your three answers ("clear", "hint", "no") and point at the
sentence that shows it. About one request per 8 reviews, so a day of 20 leads usually needs a handful.

## The free limits

Google sets them per project, and every key in the same project shares them. They change from time to time; AI
Studio shows the current ones under **Rate Limit**. When last read (16 Dec 2026):

| Model | Requests a minute | Requests a day |
|---|---|---|
| Flash Lite (used first) | 15 | 500 |
| Flash (stand-in) | 5 | 20 |

The miner sends at most about 13 requests a minute, and waits out a full minute when Google says "too many". It
moves to Flash only when Flash Lite has used up its day. When both have, the review cells stay blank for the rest of
that day ("not checked"), and the next day carries on.

On Google's free tier, Google may use what is sent to improve its products. The miner only sends public review text
and your one-sentence problem description; nothing about you or your customers.

## If it fails

| The check says | What to do |
|---|---|
| HTTP 400 or 403, "API key not valid" | Paste the key again (Claude reopens Notepad); make sure nothing else is on the line. |
| HTTP 429 | The free daily limit is used up. It resets the next day; the review cells stay blank until then. |
| "not available in your country" | Gemini's free tier is not offered everywhere. The miner still works; the review signal stays blank. |
