"""`python -m leadvark check`: is everything Leadvark needs actually working? Spends nothing.

WHY
---
Each outside service can be quietly wrong: a missing key, a key for the wrong API, a sheet script deployed with the
wrong access. Found halfway through a run, after money was spent, that looks like a bug in Leadvark. Found here it
is one clear line. Every check gives one of three states:

    READY    checked and working
    MISSING  not set up; the run works without it, and the line says what is lost
    BROKEN   set up but failing; this is the one that wastes a run

Every live check uses a free route: Google's IDs-only search (unlimited and free), Apify's account page, Gemini's
model list, OpenRouter's page about the key itself, the sheet script's "ping".
"""
import importlib.util
import os

from . import (apify, checks as ai_checks, common, jev, output as output_mod, places, settings as settings_mod, sheet_setup,
               try_check)


def checks():
    s = settings_mod.load()
    out = []

    def add(name, state, note):
        out.append((name, state, note))

    # openpyxl writes the Excel file, the default output, so it is checked like the others.
    missing = [m for m in ("dns", "bs4", "openpyxl") if importlib.util.find_spec(m) is None]
    add("python packages", "BROKEN" if missing else "READY",
        ("run setup.ps1 (missing: %s)" % ", ".join(missing)) if missing else "installed")
    probs = settings_mod.problems(s) if settings_mod.exists() else ["settings.json does not exist yet"]
    add("settings.json", "BROKEN" if probs else "READY", "; ".join(probs) if probs else "complete")

    key = common.read_key("places")
    if not key:
        add("Google Places key", "MISSING", "required: no leads without it (onboarding/google-places-key.md)")
    else:
        ok, msg = places.probe_key(key, (s["area"]["country_codes"] or [""])[0])
        add("Google Places key", "READY" if ok else "BROKEN", msg)

    # The chosen screener's key always gets a line, and Jev's when the AI checks need it. Another one only when it is
    # there: in onboarding a key is made before settings.json says what it is for.
    chosen = s["signals"]["review_complaints"]["screener"]
    lost = "the review signal stays blank (not checked) without it"
    okey = common.read_key("openrouter")
    if okey:
        ok, msg = jev.check_key(okey)
        add("OpenRouter key (Jev)", "READY" if ok else "BROKEN", msg)
    elif settings_mod.uses_jev(s):
        add("OpenRouter key (Jev)", "MISSING", lost if chosen == "jev" else "the AI checks are not asked without it")
    if ai_checks.switched_on(s) and not probs:
        # Said here because a check is written once and then trusted: this list is read after every change of settings.
        new = [c["name"] for c in ai_checks.own_checks(s) if not os.path.exists(try_check.file_of(c["name"]))]
        add("AI checks", "READY", "on: %s%s" % (", ".join(ai_checks.switched_on(s)), "; not tried on real businesses yet: %s "
            "(python -m leadvark try-check \"%s\", after a dry run)" % (", ".join(new), new[0]) if new else ""))
    gkey = common.read_key("gemini")
    if not gkey:
        if chosen != "jev":
            add("Gemini key (AI screener)", "MISSING", lost)
    else:
        try:
            common.http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                             headers={"x-goog-api-key": gkey}, retries=2)
            add("Gemini key (AI screener)", "READY", "the key works")
        except common.HttpError as exc:
            add("Gemini key (AI screener)", "BROKEN", "Google refused it (HTTP %s)" % exc.code)

    akey = common.read_key("apify")
    uses_apify = (s["signals"]["review_complaints"]["source"] in ("apify", "both") or s["signals"]["ads"]["on"]
                  or s["signals"]["hiring"]["on"])
    if not akey:
        add("Apify key", "MISSING" if uses_apify else "READY",
            "your settings use Apify, so those checks stay blank" if uses_apify else "not used by your settings")
    else:
        ok, msg = apify.check_token(akey)
        left = apify.account_left(akey) if ok else None
        cap = float(s["budgets"].get("apify_monthly_usd") or 0)
        note = msg + ("; $%.2f left on the account this month" % left if left is not None else "")
        if uses_apify and cap <= 0:
            note += "; your monthly cap is $0, so nothing will run until you set one"
        add("Apify key", "READY" if ok else "BROKEN", note)

    try:
        out_obj = output_mod.make(s)
        if isinstance(out_obj, output_mod.SheetOutput):
            info = out_obj.ping()
            note = "%s; header %s" % (common.count(info.get("rows"), "row"), "matches" if info.get("header_ok")
                                      else "does NOT match Leadvark's columns")
            # Version 1 scripts sent no version. An old script still works, so this is UPDATE, not BROKEN, but it
            # refuses new rows once the sheet passes its first 1,000.
            have, want = str(info.get("version") or "1"), sheet_setup.script_version()
            state = "READY" if info.get("header_ok") else "BROKEN"
            if want and have != want and state == "READY":
                state = "UPDATE"
                note += ("; the script in your sheet is version %s, Leadvark's is %s: paste the new script and "
                         "deploy a New version (onboarding/google-sheet.md, \"Updating the script\")" % (have, want))
            add("Google Sheet", state, note)
        else:
            n = sum(1 for _ in out_obj.iter_keys())
            add(out_obj.label, "READY", "%s (%s so far)" % (out_obj.path, common.count(n, "lead")))
    except output_mod.OutputError as exc:
        add("output", "BROKEN", str(exc))
    return out


def main():
    rows = checks()
    width = max(len(r[0]) for r in rows)
    for name, state, note in rows:
        print("%-8s %s  %s" % (state, name.ljust(width), note))
    return 1 if any(state == "BROKEN" for _, state, _ in rows) else 0
