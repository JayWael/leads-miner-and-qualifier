"""`python -m leadvark selftest`: fast offline checks that the install is whole. No network, no keys used, no cost.

WHY
---
The daily run starts this first and does nothing if it fails (daily.py): a half-installed Leadvark should stop with a
clear line, not spend half a run and then crash. The checks are the ones that broke in real life: a missing
package, the sheet script and Leadvark disagreeing about the columns, a settings file with a hole in it, and a
key file that git would publish.
"""
import importlib.util
import os
import re
import subprocess
import sys

from . import common, leadnorm, settings as settings_mod


def _gs_columns():
    path = os.path.join(common.REPO, "apps-script", "Code.gs")
    with open(path, encoding="utf-8") as fh:
        code = fh.read()
    m = re.search(r"var COLUMNS = \[(.*?)\];", code, re.S)
    return re.findall(r"'([^']*)'", m.group(1)) if m else []


def run_checks(need_settings=True):
    """A list of plain-English failures; empty means everything checked is fine. Setup passes
    need_settings=False: before onboarding, a missing settings.json is expected, not a failure."""
    failed = []
    if sys.version_info < (3, 11):
        failed.append("Python %d.%d is too old (3.11 or newer is needed): run setup.ps1 again after installing a "
                      "newer Python" % sys.version_info[:2])
    for mod in ("dns", "bs4", "openpyxl"):
        if importlib.util.find_spec(mod) is None:
            failed.append("the Python package %s is missing: run setup.ps1" % mod)
    try:
        if _gs_columns() != leadnorm.COLUMNS:
            failed.append("apps-script/Code.gs and leadvark/leadnorm.py list different columns")
    except OSError:
        failed.append("apps-script/Code.gs is missing")
    if settings_mod.exists():
        failed.extend("settings: %s" % p for p in settings_mod.problems(settings_mod.load()))
    elif need_settings:
        failed.append("settings.json does not exist yet: onboarding creates it")
    # A key file that git would track is one push away from being public.
    if os.path.isdir(os.path.join(common.REPO, ".git")):
        try:
            res = subprocess.run(["git", "ls-files"], cwd=common.REPO, capture_output=True, text=True, timeout=30,
                                 creationflags=common.NO_WINDOW, check=False)
            tracked = set(res.stdout.split())
            for name in list(common.KEY_FILES.values()) + ["sheet.json", "settings.json"]:
                if name in tracked:
                    failed.append("%s is tracked by git: remove it from git at once (git rm --cached %s)"
                                  % (name, name))
        except (OSError, subprocess.SubprocessError):
            pass
    return failed


def main(setup=False):
    failed = run_checks(need_settings=not setup)
    if failed:
        for f in failed:
            print("FAIL  " + f)
        return 1
    print("OK    the install is whole (packages, columns, %skey files not tracked)"
          % ("" if setup else "settings, "))
    return 0
