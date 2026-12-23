# Making your Apify key (optional)

Only needed for: searching all of a business's reviews for your keywords, the Google and Facebook ads check, and
the job-ad check. About 3 minutes. No card needed for the free plan.

1. Open https://console.apify.com/sign-up and make a free account (the free plan gives $5 of credit each month).
2. Open **Settings**, then **API & Integrations** (https://console.apify.com/settings/integrations).
3. Copy your **Personal API token**.
4. Tell Claude you have it. Claude opens Notepad: paste the token on the first line, save, and close Notepad.
5. Tell Claude your monthly cap in dollars. **$4.50** stays inside the free $5.

## The three locks on spending

1. **Your monthly cap.** Leadvark keeps its own record of every dollar each run cost (as Apify reports it) and
   starts nothing that could go past your cap.
2. **A ceiling on every run.** Each run is started with a maximum charge, so Apify itself stops a run that would
   cost more than expected.
3. **Your account balance.** Before a paid step, Leadvark asks Apify how much of this month's credit is left.

A review search costs about $0.002 per run plus $0.0004 per review read (measured on real runs). Every run's
real cost is recorded as Apify reports it, and `leadvark estimate` turns your dry run's recorded costs into a monthly
figure before you confirm anything.

## If it fails

| The check says | What to do |
|---|---|
| HTTP 401 | The token was copied wrong. Paste it again. |
| "your monthly cap is $0" | Tell Claude a cap; nothing paid runs at $0. |
| A run ended FAILED or TIMED-OUT | Those cells stay blank ("not checked") and the next run tries again. Nothing is guessed. |
