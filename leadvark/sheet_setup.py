"""`python -m leadvark sheet-setup`: connect the user's Google Sheet without anyone seeing the secret token.

    python -m leadvark sheet-setup              # step 1: make a token and a ready-to-paste copy of the script
    python -m leadvark sheet-setup --url URL    # step 2: save the web app's address and test it

WHY THE TOKEN NEVER APPEARS IN CHAT
-----------------------------------
The token is what stops strangers writing into the user's sheet. Claude never prints keys or tokens. So step 1
writes the token into `sheet.json` and into `apps-script/Code.local.gs` (both git-ignored) and opens that copy in
Notepad: the user copies it from Notepad into Google's script editor. Claude only ever sees "done".
The web app address is not a secret on its own (nothing works without the token), so the user may paste it in chat.
"""
import os
import re
import secrets
import subprocess

from . import common, output as output_mod


def script_version():
    """The VERSION line of the shipped apps-script/Code.gs: what the script in the user's sheet should say. A copy
    pasted before an update keeps running the old code until the user pastes the new one (Google cannot know)."""
    with open(os.path.join(common.REPO, "apps-script", "Code.gs"), encoding="utf-8") as fh:
        found = re.search(r"var VERSION = '([^']+)';", fh.read())
    return found.group(1) if found else ""


def local_copy_path():
    return os.path.join(common.home(), "apps-script", "Code.local.gs")


def _config():
    """sheet.json, or {} when there is none yet. A damaged one is set aside and made again (a new token, so the script
    is pasted once more): this command is what the run's own message sends the user to when the file is damaged."""
    cfg = common.load_json(output_mod.sheet_config_path(), {}, damaged={})
    return cfg if isinstance(cfg, dict) else {}


def make_copy(no_open=False):
    cfg = _config()
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(24)
        common.save_json(output_mod.sheet_config_path(), cfg)
    with open(os.path.join(common.REPO, "apps-script", "Code.gs"), encoding="utf-8") as fh:
        code = fh.read()
    if "PASTE-TOKEN-HERE" not in code:
        raise RuntimeError("apps-script/Code.gs has no token placeholder")
    # Only the TOKEN line is changed; the placeholder check inside doPost stays as shipped.
    code = code.replace("var TOKEN = 'PASTE-TOKEN-HERE';", "var TOKEN = '%s';" % cfg["token"], 1)
    os.makedirs(os.path.dirname(local_copy_path()), exist_ok=True)
    with open(local_copy_path(), "w", encoding="utf-8") as fh:
        fh.write(code)
    if not no_open:
        # Not waited for: Notepad stays open for the user after this command ends.
        subprocess.Popen(["notepad.exe", local_copy_path()],  # pylint: disable=consider-using-with
                         creationflags=common.NO_WINDOW)
    print("Ready: a copy of the script with your secret token is in apps-script\\Code.local.gs%s."
          % ("" if no_open else " (opened in Notepad)"))
    print("Next: paste it into your sheet (Extensions > Apps Script), deploy it as a web app, and give me the "
          "web app address. Steps: onboarding/google-sheet.md")
    return 0


def save_url(url):
    url = url.strip()
    if not url.startswith("https://script.google.com/") or not url.rstrip("/").endswith("/exec"):
        print("That does not look like a web app address. It starts with https://script.google.com/macros/s/ "
              "and ends with /exec.")
        return 1
    cfg = _config()
    if not cfg.get("token"):
        print("Run `python -m leadvark sheet-setup` first (it makes the token).")
        return 1
    cfg["url"] = url
    common.save_json(output_mod.sheet_config_path(), cfg)
    try:
        info = output_mod.SheetOutput(url, cfg["token"]).ping()
    except output_mod.OutputError as exc:
        print("Saved, but the test failed: %s" % exc)
        return 1
    if not info.get("header_ok"):
        print("Connected, but row 1 of the Leads tab is not Leadvark's header. Use the template, or clear the tab "
              "(the script writes the header into an empty tab).")
        return 1
    print("Connected: the sheet answered, its header matches, and it has %s." % common.count(info.get("rows") or 0,
                                                                                         "lead row"))
    return 0
