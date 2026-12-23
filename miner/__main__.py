"""The one command line for everything: `python -m miner <command>`. `python -m miner --help` lists them.

Every command a user or their Claude Code needs is here, so nothing is ever improvised: a hand-written web request
or a one-off script is how the worst failures of tools like this start (see docs/DEVELOPER.md, design rule 1).
"""
import argparse
import os
import subprocess
import sys

from . import common


def _key(name):
    """Open the key file in Notepad so the user pastes the key there: it never passes through chat."""
    if name not in common.KEY_FILES:
        print("Unknown key. Use one of: %s" % ", ".join(common.KEY_FILES))
        return 1
    path = os.path.join(common.home(), common.KEY_FILES[name])
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8"):
            pass
    # Not waited for: Notepad stays open for the user after this command ends.
    subprocess.Popen(["notepad.exe", path], creationflags=common.NO_WINDOW)  # pylint: disable=consider-using-with
    print("Opened %s in Notepad. Paste the key on the first line, save, and close Notepad." % common.KEY_FILES[name])
    return 0


def _forget(place_id):
    from . import known
    if not known.forget(place_id):
        print("That place id is not in the ledger.")
        return 1
    print("Forgotten: the next run may pick it up again (unless it is already in your output).")
    return 0


def _status():
    from . import checks, costs, settings as settings_mod
    s = settings_mod.load()
    led = costs.load()
    from . import __version__
    print("Leads Miner and Qualifier %s (CHANGELOG.md says what changed)" % __version__)
    # Plain names, not Google's price-type names ("atmosphere", "enterprise", "pro"): the user reads this, and the
    # run report already uses the same words (run.py, report_text).
    names = (("atmosphere", "with reviews"), ("enterprise", "without reviews"),
             ("pro", "area lookups and setup tests"))
    caps = s["budgets"]["places_monthly"]
    print("Google searches this month: %s" % "; ".join(
        "%d %s (your limit %s)" % (costs.places_used(k, led), label, caps.get(k, 0)) for k, label in names))
    print("Apify this month: $%.2f of your $%.2f cap" % (costs.apify_spent(led), float(
        s["budgets"].get("apify_monthly_usd") or 0)))
    if s["signals"]["review_complaints"]["screener"] == "jev":
        print("AI screener (Jev) this month: $%.4f for %s (your budget $%.2f)" % (
            costs.jev_spent(led), common.count(costs.jev_calls(led), "question"), float(s["budgets"]["jev_monthly_usd"])))
    else:
        print("AI screener (Gemini) calls today: %d (cap %s)" % (costs.gemini_calls_today(led),
                                                                 s["budgets"]["gemini_daily_calls"]))
    if checks.switched_on(s):
        print("AI checks switched on: %s. Jev this month: $%.4f of your $%.2f budget" % (
            ", ".join(checks.switched_on(s)), costs.jev_spent(led), float(s["budgets"]["jev_monthly_usd"])))
    from . import daily
    try:
        rec = common.load_json(daily.record_path(), None)
    except ValueError:
        rec = {"status": "unknown (today's record is damaged)"}
    print("Today's scheduled run: %s" % (rec.get("status", "?") if isinstance(rec, dict) else "not started"))
    return 0


def parser():
    """Every command and option. Its own function so tests/test_repo.py can check that each command the docs tell
    a user or Claude to run really exists."""
    from . import __version__
    p = argparse.ArgumentParser(prog="python -m miner", description="Find and qualify local business leads.")
    p.add_argument("--version", action="version", version="Leads Miner and Qualifier %s" % __version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="check every key, the output and the settings (spends nothing)")
    st = sub.add_parser("selftest", help="fast offline check of the install")
    st.add_argument("--setup", action="store_true", help="before onboarding: settings.json may not exist yet")
    r = sub.add_parser("run", help="one lead run")
    number = r.add_mutually_exclusive_group()             # a resumed run keeps its own number
    number.add_argument("--count", type=int, help="how many new leads (default: leads.per_run in settings.json)")
    number.add_argument("--resume", action="store_true",
                        help="continue today's stopped run: the same number of leads, no search paid for twice")
    r.add_argument("--dry-run", action="store_true", help="do everything except writing to your sheet or file")
    r.add_argument("--json", action="store_true", help="also print the full run record")
    d = sub.add_parser("daily", help="the scheduled daily run (what the Windows task starts)")
    d.add_argument("--force", action="store_true", help="run again although today's run already finished")
    e = sub.add_parser("estimate", help="what your plan will cost, measured on your last dry run")
    e.add_argument("--leads-per-day", type=int, help="what this many leads a day would cost (1 to 10000)")
    e.add_argument("--days", type=int, default=0, help="run days a month (default: from your schedule, or 22)")
    e.add_argument("--table", action="store_true", help="the cost for seven volumes from 100 to 10,000 leads a day")
    e.add_argument("--json", action="store_true")
    sc = sub.add_parser("schedule", help="set up, show or remove the Windows task")
    sc.add_argument("action", choices=["install", "show", "remove"])
    ss = sub.add_parser("sheet-setup", help="connect your Google Sheet")
    ss.add_argument("--url", help="the web app address (step 2)")
    ss.add_argument("--no-open", action="store_true", help="do not open Notepad")
    k = sub.add_parser("key", help="open a key file in Notepad (places, gemini, openrouter or apify)")
    k.add_argument("name")
    ta = sub.add_parser("try-area", help="see how Google understands an area name")
    ta.add_argument("name")
    tc = sub.add_parser("try-category", help="see what one category finds in a small square of an area")
    tc.add_argument("--area", required=True)
    tc.add_argument("--type", default="", help="a Google place type, for example restaurant")
    tc.add_argument("--query", default="", help="the search words, for example 'restaurant'")
    tk = sub.add_parser("try-check", help="try one AI check on businesses already found, and compare it with your answers")
    tk.add_argument("name", help="the check's name in settings.json, or: business")
    tk.add_argument("--count", type=int, default=30, help="how many businesses (default 30)")
    tk.add_argument("--left-out", action="store_true", help="try it on businesses the miner left out")
    tk.add_argument("--fresh", action="store_true", help="take other businesses than last time")
    f = sub.add_parser("forget", help="let a held-back or skipped business be tried again")
    f.add_argument("place_id")
    sub.add_parser("status", help="this month's usage against your budgets")
    u = sub.add_parser("ui", help="open your page in the browser: the newest leads and a button for a run")
    u.add_argument("--no-open", action="store_true", help="start it without opening the browser")
    return p


def main(argv=None):
    from . import costs
    common.force_utf8_output()
    args = parser().parse_args(argv)
    try:
        return _command(args)
    except costs.Damaged as exc:              # any command that reads the spending record: a plain message, no crash
        print(exc)
        return 1


def _command(args):
    if args.cmd == "check":
        from . import preflight
        return preflight.main()
    if args.cmd == "selftest":
        from . import selftest
        return selftest.main(setup=args.setup)
    if args.cmd == "run":
        from . import run
        return run.main(args)
    if args.cmd == "daily":
        from . import daily
        return daily.main(force=args.force)
    if args.cmd == "estimate":
        from . import estimate
        return estimate.main(as_json=args.json, leads_per_day=args.leads_per_day, days=args.days, table=args.table)
    if args.cmd == "schedule":
        from . import schedule
        return {"install": schedule.install, "show": schedule.show, "remove": schedule.remove}[args.action]()
    if args.cmd == "sheet-setup":
        from . import sheet_setup
        return sheet_setup.save_url(args.url) if args.url else sheet_setup.make_copy(no_open=args.no_open)
    if args.cmd == "key":
        return _key(args.name)
    if args.cmd == "try-area":
        from . import onboard
        return onboard.try_area(args.name)
    if args.cmd == "try-category":
        from . import onboard
        return onboard.try_category(args.area, args.type, args.query)
    if args.cmd == "try-check":
        from . import try_check
        return try_check.main(args.name, args.count, args.left_out, args.fresh)
    if args.cmd == "forget":
        return _forget(args.place_id)
    if args.cmd == "ui":
        from . import ui
        return ui.main(open_browser=not args.no_open)
    if args.cmd == "status":
        return _status()
    return 2


if __name__ == "__main__":
    sys.exit(main())
