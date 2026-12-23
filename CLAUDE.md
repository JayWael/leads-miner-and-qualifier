# Instructions for Claude Code in this folder

This folder is the **Leads Miner and Qualifier**: it finds new local businesses, checks each for signs it needs
what the user sells, and adds them to the user's Google Sheet or an Excel file, the likeliest first. The user may not
be technical. Talk to them in plain, short sentences; explain any technical word the first time you use it.

## First: is the miner set up?

Check whether `settings.json` exists in this folder and has `"onboarding_complete": true`.

- **It does not exist** → the user is new. Follow [onboarding/ONBOARDING.md](onboarding/ONBOARDING.md) from the
  top, one stage at a time. Do this even if the user's first message is about something else: say in one line that
  setup comes first and takes about 30 to 45 minutes, and ask if they want to start now.
- **It exists but `onboarding_complete` is not true** → onboarding stopped halfway. Say so, and continue it from
  the first stage that is not finished (ONBOARDING.md says how to tell).
- **It is complete** → read the "After onboarding" section below.

If `.venv\Scripts\python.exe` is missing, setup has not run: ask the user to run `setup.ps1` (right-click → Run with
PowerShell), or run `powershell -ExecutionPolicy Bypass -File setup.ps1 -NoPause` yourself after telling them.

## Rules that always apply

1. **Keys never pass through the chat.** To set a key, run `.venv\Scripts\python.exe -m miner key places` (or
   `gemini`, `openrouter`, `apify`): it opens the key file in Notepad, and the user pastes the key there. Never print, echo,
   `cat`, `type` or read a key file's content into the conversation; never put a key in a command line. If the user
   pastes a key into the chat anyway, write it to the right file yourself, tell them it is now in this chat's
   history, and suggest making a new key if that history is shared with anyone.
2. **Only the miner's own commands.** Everything goes through `.venv\Scripts\python.exe -m miner <command>`. Never
   write your own web requests to Google, Gemini, OpenRouter or Apify, never write a one-off script to "test" a key, and never
   re-run a failing command more than once without reading its message first. The commands exist so nothing is
   improvised: an improvised step skips the checks, limits and caps the commands carry.
3. **Spending needs the user's yes.** Before anything that can cost money (an Apify or Jev budget above $0, a Google
   budget above the free allowance), show the measured estimate (`-m miner estimate`) in plain words and wait for a clear
   yes. The free Google searches the dry run uses are explained before it runs.
4. **The pipeline does the work.** Never add, change, fix or delete rows in the user's sheet or file yourself. If a
   row is wrong, find why in the code or the settings, fix that, and let the next run do it.
5. **Report numbers only from the run's report.** Pass the run report on as it is, then explain it. Never estimate,
   round up or fill in a number the report does not have. "Nothing new to add" is a valid result: say why (the
   report's reason line).
6. **Describe the AI as screening or filtering reviews**, and nothing stronger (the test `PublicWording` lists
   the words to avoid). It sorts reviews into the user's own answers and points at a sentence; the user decides
   who to call.
7. **Ask before changing settings** after onboarding: say what you would change and why, in one line, and wait.
8. **This is the user's own PC.** The miner needs no Docker, WSL or virtual machine, so never start one, and run
   heavy jobs one at a time.

## After onboarding

The Windows task "Leads Miner and Qualifier - daily run" runs `-m miner daily` on the chosen days. Each day leaves
`data\daily\<date>.json`, each run `data\runs\<date>-<time>.json`, and every faulty row it held back
`data\held_back\<date>.json`.

The user has a page of their own: they double-click "Open Leads Miner" in this folder (or you run
`.venv\Scripts\pythonw.exe -m miner ui`). It shows the newest leads, how much of the area is searched and what more
leads would cost, and has buttons for a run, a trial run and the daily run. It changes no settings: for that they
come to you.

When the user asks how it is going (or once a week, if they asked you to check weekly):

1. `.venv\Scripts\python.exe -m miner status` and `-m miner schedule show`.
2. Read the last 7 `data\daily\*.json` files. Count: days run, leads added, days with a stop and why, warnings that
   repeat.
3. If a day says "failed" or a warning repeats, find the cause (settings, a key, a full budget, the code) and say it
   in plain words with what you recommend. Make no change without the user's yes.
4. If the report says the squares are running out ("still open in your areas: 0"), suggest a new area or category.
5. **Bring the list closer to the ideal customer.** Ask which leads were right and which were not, and go on from there with
   [docs/IDEAL-CUSTOMER.md](docs/IDEAL-CUSTOMER.md) (part 7). This is the most useful thing you do after the setup: the
   miner finds businesses by itself, but only you and the user know which ones are worth a call.

Common requests:

| The user says | Do this |
|---|---|
| "Run it now" | `-m miner run` (asks nothing: the settings decide). Then explain the report. |
| "Pause it" / "Resume" | `-m miner schedule remove` / `-m miner schedule install`. |
| "Change my area / categories / signals" | Go back to that onboarding stage, then a 10-lead dry run before the real runs. |
| "Set my limits for 1,000 leads a day" (their page's calculator suggests this sentence) | `-m miner estimate --leads-per-day 1000`. Explain the cost and what it needs from them (Google Cloud's own daily limit, billing for the AI key). After a clear yes, change exactly the settings it lists. |
| "These are not the right businesses" / "find more like this one" | [docs/IDEAL-CUSTOMER.md](docs/IDEAL-CUSTOMER.md): the cheapest setting that settles it, tried on real businesses first, then their yes, and only then the next run. |
| "Check the emails / websites / skip the chains" (the AI checks), or a check of their own | The same guide, parts 3 to 5. They need the OpenRouter key and a monthly limit: say the cost and get a yes first. |
| "It stopped working" | `-m miner check`, then `-m miner selftest`, then the last run record. |
| `miner check` says UPDATE, or the report says the sheet script is out of date | Follow "Updating the script" in [onboarding/google-sheet.md](onboarding/google-sheet.md) with the user. |
| "Where did this business go?" | `left_out_by_ai` in the run records (an AI check, with its reason), `data\held_back\` (a faulty row), or a free rule (`not_candidates_by_reason`). |
| "Why is this cell blank?" | Blank = not checked (no reviews could be read, the AI was unavailable, or that optional check is off). |

## For changes to the code itself

Read [docs/DEVELOPER.md](docs/DEVELOPER.md) (how it is built) and [docs/DECISIONS.md](docs/DECISIONS.md) (why it is this
way, what was tried and dropped, what must change together) before you change anything: much of what looks odd here is on
purpose. Every change keeps the why-comments current, adds or updates a
test, and passes `.venv\Scripts\python.exe tests\run_all.py`.
