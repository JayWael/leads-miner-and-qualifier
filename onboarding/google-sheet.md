# Connecting your Google Sheet

About 10 minutes. Leadvark writes to your sheet through a small script that lives inside the sheet and runs as
you. Nobody else's account is involved, and nothing expires.

## Make the sheet

1. Open https://drive.google.com. Click **New**, then **File upload**, and choose `templates\leads-template.xlsx`
   from this folder.
2. Right-click the uploaded file, then **Open with**, then **Google Sheets**.
3. In the sheet: **File**, then **Save as Google Sheets**. A new copy opens: **use this one** (its icon is green).
   You can delete the uploaded .xlsx file.

Shorter way: open https://sheets.new and give the sheet a name. The script makes the **Leads** tab and its header
row by itself on its first run. You only miss the **Read me** tab; the same explanations are in
`templates\leads-template.xlsx`.

## Add the script

4. Tell Claude the sheet exists. Claude runs `leadvark sheet-setup`: Notepad opens with the script, which already
   holds your secret token (the token stops strangers from writing into your sheet).
5. In the sheet: **Extensions**, then **Apps Script**. A code editor opens with a file called `Code.gs`.
6. Select everything in the editor and delete it. In Notepad press **Ctrl+A**, then **Ctrl+C**; in the editor press
   **Ctrl+V**. Press **Ctrl+S** to save. Close Notepad.
   - Check: the list next to **Run** now offers **authorize** and **doPost**. If it still says **myFunction**, the
     old code was not deleted and your paste landed inside it: press **Ctrl+A**, **Delete**, and paste again.
7. **Give it permission once.** In the toolbar, pick the function **authorize** from the list next to **Run**, then
   click **Run**. Google asks for permission:
   - **Review permissions**, then choose your account.
   - Google says "Google hasn't verified this app". That is normal for a script you wrote yourself: click
     **Advanced**, then **Go to ... (unsafe)**.
   - Click **Allow**. It asks to see and edit **this one spreadsheet** (not your other files: the script is
     limited to the sheet it lives in) and to send email as you (for the daily email, at most 5 a day).

## Publish it as a web app

8. Click **Deploy** (top right), then **New deployment**. Click the gear next to "Select type" and choose
   **Web app**.
   - **Execute as:** Me.
   - **Who has access:** Anyone. (The secret token is what protects it: without the token, the script does
     nothing.)
9. Click **Deploy**, then copy the **Web app URL**. It starts with `https://script.google.com/macros/s/` and ends
   with `/exec`.
10. Paste the URL to Claude in the chat. (The address alone is not secret: nothing works without the token.)
    Claude runs `leadvark sheet-setup --url <the URL>`, which tests it.

## If it fails

| The test says | What to do |
|---|---|
| "wrong token" | The script in the sheet is not the copy from Notepad. Repeat step 6 with the Notepad copy, then **Deploy**, **Manage deployments**, edit (pencil), **Version: New version**, **Deploy**. |
| "did not answer (HTTP 401/403)" | "Who has access" is not **Anyone**. Fix it under **Deploy**, **Manage deployments**. |
| "header row ... is not Leadvark's column list" | Row 1 of the **Leads** tab was changed. Copy it back from the template, or empty the tab (the script writes the header into an empty tab). |
| Any change to the script | After changing it, always deploy a **New version** (Manage deployments); otherwise the old version keeps running. |

## Updating the script

A new version of Leadvark sometimes comes with a new version of the script. `leadvark check` then shows **UPDATE**
next to "Google Sheet", and the daily report says the script is out of date. The old script keeps working, but it
cannot add rows once the sheet passes its first 1,000. To update (about 3 minutes):

1. Tell Claude. Claude runs `leadvark sheet-setup`: Notepad opens with the new script and your **same** token.
2. In the sheet: **Extensions**, then **Apps Script**. Select everything, delete it, paste the Notepad copy, and
   press **Ctrl+S**.
3. **Deploy**, then **Manage deployments**, then the pencil. Under **Version**, choose **New version**, then
   **Deploy**. The web app address stays the same, so nothing else changes.
4. Claude runs `leadvark check`: "Google Sheet" says **READY** again.

## A full sheet

Google allows 10 million cells in one spreadsheet: about 370,000 leads. Leadvark checks the room left before each
run. When a sheet gets close, the report says so; when it is full, the run stops before spending anything. Make a
new sheet (the steps above) and connect it with `leadvark sheet-setup`.

## Using the sheet

- Leadvark only ever adds rows at the bottom of the **Leads** tab. Do not edit row 1 or move columns.
- Add your own columns to the **right** of the last one (for notes, call results), or use another tab.
- The **Read me** tab explains every column. A blank cell means "not checked", never "no".
