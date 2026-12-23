"""Checks on the repo itself: the sheet script and template match the code, the secret scan catches keys, no
console window can pop up, public text describes the AI as screening, never as judging, and the docs name every
command, the true default of every setting, and only names that exist in the code."""
import contextlib
import glob
import importlib
import io
import json
import os
import re
import shlex
import sys
import tempfile
import unittest

from helpers import REPO

from leadvark import __main__ as cli
from leadvark import calculator, costs, daily, leadnorm, reviews, schedule, selftest, settings, signals

sys.path.insert(0, os.path.join(REPO, "tools"))
import make_template  # noqa: E402
import scan_secrets  # noqa: E402


def repo_files(exts):
    for root, dirs, files in os.walk(REPO):
        # Any .venv* folder (Leadvark's .venv, the audit's .venv-audit) holds other people's packages.
        dirs[:] = [d for d in dirs if d not in (".git", "data", "__pycache__") and not d.startswith(".venv")]
        for f in files:
            if f.endswith(exts):
                yield os.path.join(root, f)


class SheetParts(unittest.TestCase):
    def test_apps_script_lists_the_same_columns(self):
        self.assertEqual(selftest._gs_columns(), leadnorm.COLUMNS)

    def test_template_header_and_text_format(self):
        from openpyxl import load_workbook
        path = os.path.join(tempfile.mkdtemp(), "t.xlsx")
        make_template.build(path)
        ws = load_workbook(path)["Leads"]
        self.assertEqual([c.value for c in ws[1]], leadnorm.COLUMNS)
        phone_col = leadnorm.IDX["Phone (international)"] + 1
        self.assertEqual(ws.cell(row=2, column=phone_col).number_format, "@")

    def test_committed_template_matches_the_code(self):
        from openpyxl import load_workbook
        ws = load_workbook(os.path.join(REPO, "templates", "leads-template.xlsx"))["Leads"]
        self.assertEqual([c.value for c in ws[1]], leadnorm.COLUMNS)


class AppsScript(unittest.TestCase):
    def test_code_gs_rules_in_node(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is not installed (the sheet script checks need it)")
        res = subprocess.run([node, os.path.join(REPO, "tests", "apps_script_harness.js")], capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class SecretScan(unittest.TestCase):
    # Fake keys are built at run time so this file never contains a key-shaped string itself.
    def test_patterns_catch_keys(self):
        samples = {
            "Google API key": "AIza" + "B" * 35,
            "Apify token": "apify_api_" + "c" * 30,
            "GitHub token": "ghp_" + "d" * 36,
            "Apps Script web app address": "https://script.google.com/macros/s/AKfy" + "e" * 40 + "/exec",
            "Google Sheet address": "https://docs.google.com/spreadsheets/d/" + "f" * 44 + "/edit",
        }
        for label, text in samples.items():
            hits = [lbl for lbl, rx in scan_secrets.PATTERNS if rx.search(text)]
            self.assertIn(label, hits)

    def test_key_files_are_refused_by_name(self):
        problems = scan_secrets.scan(["google-places-key.txt", "sheet.json"], "all", [])
        self.assertEqual(len(problems), 2)

    def test_private_words_match_whole_words_and_allow_lines(self):
        deny = (["shop", "jane roe"], {("LICENSE", "jane roe")})
        self.assertEqual(scan_secrets.deny_hits("a.md", "workshops and shops", deny), [])
        hits = scan_secrets.deny_hits("a.md", "A shop.\nBy JANE ROE", deny)
        self.assertEqual(hits, ["a.md:1: a word from the private deny list", "a.md:2: a word from the private deny list"])
        self.assertEqual(scan_secrets.deny_hits("LICENSE", "Jane Roe", deny), [])     # allowed in that file only

    def test_a_failing_git_fails_the_scan(self):
        # An empty file list must never read as "clean".
        import contextlib
        import io
        import subprocess
        import sys

        def broken_git(args, **k):              # what git does outside a repository: exit code 128, no output
            if k.get("check"):
                raise subprocess.CalledProcessError(128, args, "", "fatal: not a git repository")
            return subprocess.CompletedProcess(args, 128, stdout="", stderr="fatal: not a git repository")
        old_run, old_argv = scan_secrets.subprocess.run, sys.argv
        scan_secrets.subprocess.run, sys.argv = broken_git, ["scan_secrets.py", "--all"]
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(scan_secrets.main(), 1)
        finally:
            scan_secrets.subprocess.run, sys.argv = old_run, old_argv
        self.assertIn("SECRET SCAN FAILED", out.getvalue())

    def test_gitignore_covers_every_private_file(self):
        with open(os.path.join(REPO, ".gitignore"), encoding="utf-8") as fh:
            ignore = fh.read()
        for pattern in ("*-key.txt", "sheet.json", "settings.json", "Code.local.gs", "/data/", ".venv/"):
            self.assertIn(pattern, ignore)


class NoConsoleWindows(unittest.TestCase):
    def test_every_subprocess_hides_its_window(self):
        for path in repo_files((".py",)):
            if os.sep + "tests" + os.sep in path or os.sep + "tools" + os.sep in path:
                continue
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            for m in re.finditer(r"subprocess\.(run|Popen|call|check_output)\(", text):
                call = text[m.start(): text.find("\n\n", m.start())]
                self.assertIn("NO_WINDOW", call, "%s: a subprocess call without NO_WINDOW" % path)


class PublicWording(unittest.TestCase):
    """The project's rule for public text: the AI screens, filters or drafts reviews and nothing stronger."""
    WORDS = re.compile(r"\b(judg\w*|scor(e|es|ed|ing))\b", re.I)

    def test_no_judging_or_scoring_words(self):
        for path in repo_files((".py", ".md", ".gs", ".ps1", ".json", ".html", ".cmd")):
            if path.endswith("test_repo.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    self.assertIsNone(self.WORDS.search(line), "%s:%d: %s" % (path, n, line.strip()))


class ReadmeCommands(unittest.TestCase):
    def test_who_made_it_is_said_at_the_top_with_a_link(self):
        # At the bottom, where it stood first, nobody saw it.
        with open(os.path.join(REPO, "README.md"), encoding="utf-8") as f:
            self.assertIn("[Jay Wael](https://www.jaywael.com)", f.read()[:600])

    def test_the_readme_lists_every_command(self):
        # The README promises "nothing hidden": every command must be listed there.
        with open(os.path.join(REPO, "leadvark", "__main__.py"), encoding="utf-8") as f:
            commands = set(re.findall(r'add_parser\("([a-z-]+)"', f.read()))
        with open(os.path.join(REPO, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertGreater(len(commands), 10)
        missing = sorted(c for c in commands if "-m leadvark %s" % c not in readme)
        self.assertEqual(missing, [])

    def test_every_command_the_docs_give_really_exists(self):
        # The reverse promise: Claude follows the onboarding files word for word, so a command or option they name
        # that Leadvark does not have would stop a user's setup halfway.
        files = ["README.md", "CLAUDE.md", "AGENTS.md"] + glob.glob(os.path.join(REPO, "docs", "*.md")) + glob.glob(
            os.path.join(REPO, "onboarding", "*.md"))
        p, seen, bad = cli.parser(), 0, []
        for name in files:
            with open(os.path.join(REPO, name), encoding="utf-8") as f:
                lines = f.read().splitlines()
            for n, line in enumerate(lines, 1):
                for a, b in re.findall(r"-m leadvark ([^`\n|)]+)|`leadvark ([a-z][^`\n]*)`", line):
                    text = re.sub(r"\((or|`)[^)]*\)", "", (a or b).strip().rstrip(".,;:"))
                    text = re.sub(r"<[^>]+>", "X", text).split(" / ")[0].replace("`", "")
                    if not text or text == "X":                      # "leadvark <command>" is the generic form
                        continue
                    seen += 1
                    try:
                        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                            p.parse_args(shlex.split(text))                # `--version` prints and exits 0
                    except SystemExit as exc:
                        if exc.code:
                            bad.append("%s:%d leadvark %s" % (os.path.basename(name), n, text))
        self.assertGreater(seen, 40)
        self.assertEqual(bad, [])

    def test_the_readme_cost_table_is_the_calculators_own(self):
        # The README's table is printed by `leadvark estimate --table` with the typical numbers; a change to a price or
        # a ratio must reach the README too.
        with open(os.path.join(REPO, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn(calculator.table(), readme)


class DecisionsDoc(unittest.TestCase):
    """docs/DECISIONS.md against the code. WHY: it tells a newcomer what must change together, so a name in it that no
    longer exists, or a pair of numbers that no longer agree, would send them the wrong way."""

    def read(self, *parts):
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()

    def test_every_name_it_gives_exists(self):
        named, missing = 0, []
        for name in set(re.findall(r"`([^`\s]+)`", self.read("docs", "DECISIONS.md"))):
            module, _, thing = name.partition(".")
            if os.path.exists(os.path.join(REPO, "leadvark", module + ".py")) and thing and thing != "py":
                named += 1
                if not hasattr(importlib.import_module("leadvark." + module), thing):
                    missing.append(name)
            elif name.endswith((".py", ".gs", ".html", ".md", ".js")):
                named += 1
                if not any(os.path.exists(os.path.join(REPO, d, name)) for d in ("", "leadvark", "tests", "docs", "apps-script")):
                    missing.append(name)
        self.assertEqual(missing, [])
        self.assertGreater(named, 25)

    def test_numbers_kept_in_two_places_agree(self):
        self.assertEqual(calculator.PLACES_PER_BATCH, reviews.PLACES_PER_APIFY_RUN)
        self.assertEqual(calculator.PLACES_PER_BATCH, signals.ADS_ROWS_PER_RUN)
        with open(schedule.__file__, encoding="utf-8") as f:
            self.assertIn("-ExecutionTimeLimit (New-TimeSpan -Hours %d)" % calculator.SCHEDULE_HOURS, f.read())
        self.assertIn("type **%d**" % costs.GOOGLE_CLOUD_DAILY_LIMIT, self.read("onboarding", "google-places-key.md"))

    def test_the_errors_daily_never_retries_are_worded_as_they_are_raised(self):
        # daily.py knows them by their words: reworded where they are raised, a hopeless day would be tried three times.
        code = "".join(self.read("leadvark", os.path.basename(p)) for p in glob.glob(os.path.join(REPO, "leadvark", "*.py"))
                       if not p.endswith("daily.py"))
        self.assertEqual([words for words in daily.NO_RETRY if words not in code], [])


class SettingsDoc(unittest.TestCase):
    """docs/SETTINGS.md against leadvark.settings.DEFAULTS. WHY: a default changed in the code and not in the doc is a
    promise the code no longer keeps, and nobody re-reads a table once it is written. The doc's tables say each default in
    backticks; a row may pair several fields with several defaults ("`false` / `100`")."""

    def _get(self, path):
        cur = settings.DEFAULTS
        for part in path.split("."):
            if isinstance(cur, list):
                return "a list entry's field"         # e.g. categories[].query: documented per entry
            if not isinstance(cur, dict) or part not in cur:
                return KeyError
            cur = cur[part]
        return cur

    def test_every_documented_setting_exists_and_shows_its_true_default(self):
        h2 = h3 = ""
        has_default, documented, problems = False, set(), []
        with open(os.path.join(REPO, "docs", "SETTINGS.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        for line in lines:
            if line.startswith(("## ", "### ")):
                names = re.findall(r"`([^`]+)`", line.split(":")[0])
                prefix = names[0] + "." if len(names) == 1 else ""
                h2, h3 = (prefix, "") if line.startswith("## ") else (h2, prefix)
                continue
            if line.startswith("| Field"):
                has_default = line.rstrip(" |").endswith("Default")
                continue
            if not line.startswith("| `"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            fields = re.findall(r"`([^`]+)`", cells[0])
            # The section's own field first: `checks` is a section of its own and a field of `website`.
            paths = [h2 + h3 + f if self._get(h2 + h3 + f) is not KeyError or f.split(".")[0] not in settings.DEFAULTS else f
                     for f in fields]
            documented.update(paths)
            problems += ["%s is documented but is not a setting" % p for p in paths if self._get(p) is KeyError]
            values = re.findall(r"`([^`]+)`", cells[-1]) if has_default else []
            if values and len(values) != len(fields):
                problems.append("%s: cannot pair the fields with the defaults %s" % (fields, values))
                continue
            for path, value in zip(paths, values):
                code = self._get(path)
                if code is not KeyError and json.loads(value) != code:
                    problems.append("%s: the doc says %s, the code %s" % (path, value, json.dumps(code)))
        self.assertGreater(len(documented), 40)
        self.assertEqual(problems, [])

        def leaves(d, pre=""):
            for k, v in d.items():
                if isinstance(v, dict) and v:
                    yield from leaves(v, pre + k + ".")
                else:
                    yield pre + k
        undocumented = [p for p in leaves(settings.DEFAULTS)          # a list is documented by its entries' fields
                        if p not in documented and not any(d.startswith(p + ".") for d in documented)]
        self.assertEqual(undocumented, [], "settings the doc never names")


if __name__ == "__main__":
    unittest.main()
