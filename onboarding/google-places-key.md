# Making your Google Places key

About 10 minutes. You need a Google account and a payment card. **Google asks for a card even for free use**; the
miner stays inside the free allowance (1,000 review-carrying searches a month), and step 6 adds a second lock.

1. Open https://console.cloud.google.com and sign in.
2. **Make a project.** Click the project picker at the top of the page, then **New project**. Name it
   "Leads Miner and Qualifier" and click **Create**. Make sure the new project is selected in the picker.
3. **Turn on billing.** Open the menu (three lines, top left), then **Billing**. Link a billing account to the
   project, or create one with your card. (Google Maps services do not run without it, even inside the free
   allowance.)
4. **Turn on the Places API.** Open https://console.cloud.google.com/apis/library/places.googleapis.com
   ("Places API (New)") and click **Enable**.
5. **Make the key.** Open the menu, then **APIs & Services**, then **Credentials**. Click **Create credentials**,
   then **API key**. A key appears. Click **Edit API key** (or the key's name). Under **API restrictions** choose
   **Restrict key**, tick **Places API (New)**, and click **Save**. Now the key can only search places. (If Google
   made the key for you while you turned on Maps, it may be called "Maps Platform API Key" and its
   **Restrictions** column may already say Places API (New): then this step is done.)
6. **Set a daily limit (the second lock).** Open
   https://console.cloud.google.com/google/maps-apis/quotas and pick **Places API (New)** in the list at the top.
   Find the row **SearchTextRequest per day** (it starts at 75,000). Click the three dots at the end of that row,
   then **Edit quota**, type **150**, click **Done**, then **Submit request**, and **Confirm** (Google warns that
   the limit goes down; that is the point). Even a bug could then never use more than 150 searches in a day. (The
   miner's own budget is the first lock.) That covers up to about 600 leads a day; for more, `miner estimate` says
   what to raise it to.
7. **Give the key to the miner.** Tell Claude you have it. Claude opens Notepad: copy the key from the Google page
   (the copy icon next to it), paste it on the first line in Notepad, save, and close Notepad.

Claude then runs a check that uses Google's free "IDs only" search, which costs nothing.

## If it fails

| The check says | What to do |
|---|---|
| HTTP 403, "API not enabled" or "has not been used in project" | Step 4 was skipped, or the key is from another project. Enable the API in the same project as the key; wait 2 minutes. |
| HTTP 403, "billing" | Step 3: link a billing account to this project. |
| HTTP 400, "API key not valid" | The key was copied with a space or cut short. Paste it again (Claude reopens Notepad). |
| HTTP 403, "not authorized" / "restricted" | In step 5, the restriction must be **Places API (New)**, not "Places API". |

## What you might pay, and how to see it

Nothing while the miner's monthly budget (950 by default) stays under Google's free 1,000. Google's price list:
https://developers.google.com/maps/billing-and-pricing/pricing. To see your use: menu, **Billing**, **Reports**.
The free allowance is per billing account: if other projects on the same billing account use Places searches, they
share it. Tell Claude, and it lowers the miner's budget.
