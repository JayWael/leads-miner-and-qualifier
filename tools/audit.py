"""Audit the whole repo in one go: tests, security, code quality and the things a public repo should have.

    python tools/audit.py                  # every check, a plain table, exit code 1 if any check FAILS
    python tools/audit.py --json out.json  # the same, plus the results as JSON
    python tools/audit.py --offline        # skip the one check that needs the internet (known-vulnerable packages)

Run it with a Python that has the developer tools installed, kept apart from Leadvark's own .venv:

    py -3.11 -m venv .venv-audit
    .venv-audit\\Scripts\\python.exe -m pip install -r requirements-dev.txt
    .venv-audit\\Scripts\\python.exe tools\\audit.py

WHY
---
The pre-commit hook and CI run the tests and the secret scan on every change. That keeps the repo safe, but it does
not say whether the repo is GOOD: whether a package has a known hole, whether the security linter finds something
new, whether the docs still match the code. Those checks were run by hand before the repo went public; this file
makes them one command anyone can repeat, so "the audit is clean" is something a reader can check, not a claim.

Each check answers PASS, WARN (worth a look, not a blocker), FAIL (fix before a release) or SKIP (the tool is not
installed, or the check does not apply here). A missing tool is a SKIP, never a silent PASS.

The thresholds are the ones the repo meets today (December 2026). Raise them as the code improves; never lower one
to make a red line go away.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CODE_DIRS = ["leadvark", "tools"]

# Files that belong to one user and must never be tracked (the same list as .gitignore and tools/scan_secrets.py).
PRIVATE_NAMES = re.compile(r"(^|/)(settings\.json|sheet\.json|[^/]*-key\.txt|Code\.local\.gs|\.env)$|^data/")
# What a reader of a public repo looks for first.
PUBLIC_FILES = ["README.md", "LICENSE", "SECURITY.md", "CHANGELOG.md", "ROADMAP.md", "docs/DEVELOPER.md",
                "docs/DECISIONS.md", "docs/SETTINGS.md", "requirements.txt", ".gitignore"]
COVERAGE_MIN = 80          # percent of lines the offline tests run
PYLINT_MIN = 9.0           # with the repo's own style flags (PYLINT_FLAGS)
# Only three style choices differ from pylint's defaults, and everything else counts: lines up to 120 characters,
# "%" formatting (C0209) and short names like `r`, `s`, `c` in small loops (C0103). Missing docstrings DO count
# against the rating: many small functions explain themselves with a why-comment instead, and the rating says so.
PYLINT_FLAGS = ["--max-line-length=120", "--disable=C0209,C0103"]
BIG_FILE_BYTES = 1_000_000


def run(cmd, timeout=900):
    """(exit code, output) of a command run in the repo, without a console window."""
    try:
        p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=NO_WINDOW, check=False)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)


def has_module(name):
    code, _ = run([sys.executable, "-c", "import %s" % name], timeout=60)
    return code == 0


def tracked_files():
    """Every file git tracks, with forward slashes; None when this is not a git checkout (a zip download)."""
    if not shutil.which("git"):
        return None
    code, out = run(["git", "ls-files"], timeout=60)
    return [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else None


def result(name, status, summary, details=None):
    return {"check": name, "status": status, "summary": summary, "details": details or []}


# --- checks that need no extra tool -----------------------------------------------------------------------------

def check_tests():
    code, out = run([sys.executable, os.path.join("tests", "run_all.py")])
    ran = re.search(r"^Ran (\d+) of \d+ tests", out, re.M)
    count = ran.group(1) if ran else "?"
    if code == 0:
        return result("Offline tests", "PASS", "%s tests passed" % count)
    failed = [line for line in out.splitlines() if line.startswith(("FAIL:", "ERROR:"))]
    return result("Offline tests", "FAIL", "%s tests ran, %d failed" % (count, len(failed)), failed[:20])


def check_secret_scan():
    cmd = [sys.executable, os.path.join("tools", "scan_secrets.py"), "--all"]
    deny = os.environ.get("LEADVARK_DENY_FILE")
    if deny:
        cmd += ["--deny", deny]
    code, out = run(cmd)
    lines = [line for line in out.splitlines() if line.strip()]
    if code == 0:
        return result("Secret scan (every tracked file)", "PASS",
                      lines[-1] if lines else "clean" + (" (private word list applied)" if deny else ""))
    return result("Secret scan (every tracked file)", "FAIL", "the scan found something", lines[:20])


def check_private_files(files):
    if files is None:
        return result("Private files tracked by git", "SKIP", "not a git checkout")
    bad = [f for f in files if PRIVATE_NAMES.search(f)]
    if bad:
        return result("Private files tracked by git", "FAIL", "%d private file(s) are tracked" % len(bad), bad)
    return result("Private files tracked by git", "PASS", "no key, settings, sheet or data file is tracked")


def check_version():
    with open(os.path.join(REPO, "leadvark", "__init__.py"), encoding="utf-8") as fh:
        version = re.search(r'__version__ = "([^"]+)"', fh.read()).group(1)
    with open(os.path.join(REPO, "CHANGELOG.md"), encoding="utf-8") as fh:
        top = re.search(r"^## (\S+)", fh.read(), re.M)
    top = top.group(1) if top else None
    if top == version:
        return result("Version matches the changelog", "PASS", "version %s is the newest CHANGELOG entry" % version)
    return result("Version matches the changelog", "FAIL",
                  "leadvark/__init__.py says %s, the newest CHANGELOG entry is %s" % (version, top))


def workflow_problems(text):
    """Problems in one GitHub Actions workflow: actions not pinned to a full commit, or write permissions."""
    problems = []
    for m in re.finditer(r"uses:\s*([^\s#]+)", text):
        ref = m.group(1)
        if ref.startswith("./"):
            continue                                    # a local action is part of this repo
        if not re.search(r"@[0-9a-f]{40}$", ref):
            problems.append("not pinned to a full commit: %s" % ref)
    if not re.search(r"^permissions:\s*\n\s+contents:\s*read\s*$", text, re.M):
        problems.append("no top-level 'permissions: contents: read'")
    if re.search(r":\s*write\b", text):
        problems.append("asks for a write permission")
    return problems


def check_workflows():
    folder = os.path.join(REPO, ".github", "workflows")
    if not os.path.isdir(folder):
        return result("GitHub Actions safety", "WARN", "no workflow: nothing runs the tests on GitHub")
    problems = []
    for name in sorted(os.listdir(folder)):
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                problems += ["%s: %s" % (name, p) for p in workflow_problems(fh.read())]
    if problems:
        return result("GitHub Actions safety", "FAIL", "%d problem(s)" % len(problems), problems)
    return result("GitHub Actions safety", "PASS", "every action pinned to a commit; read-only token")


def check_public_files():
    missing = [f for f in PUBLIC_FILES if not os.path.exists(os.path.join(REPO, f))]
    if missing:
        return result("Files a public repo needs", "FAIL", "missing: %s" % ", ".join(missing), missing)
    return result("Files a public repo needs", "PASS", ", ".join(PUBLIC_FILES))


def check_file_hygiene(files):
    if files is None:
        return result("Big files, line endings, leftover notes", "SKIP", "not a git checkout")
    big, crlf, notes = [], [], []
    for f in files:
        path = os.path.join(REPO, f)
        if not os.path.isfile(path):
            continue
        if os.path.getsize(path) > BIG_FILE_BYTES:
            big.append("%s (%d KB)" % (f, os.path.getsize(path) // 1024))
        if not f.endswith((".py", ".md", ".json", ".gs", ".ps1", ".yml", ".txt", ".html", ".cmd")):
            continue
        with open(path, "rb") as fh:
            raw = fh.read()
        if b"\r\n" in raw and not f.endswith((".ps1", ".cmd")):
            crlf.append(f)
        if f.endswith(".py") and not f.startswith("tests/") and f != "tools/audit.py":
            for i, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
                if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", line):
                    notes.append("%s:%d: %s" % (f, i, line.strip()[:100]))
    details = (["big file: " + b for b in big] + ["Windows line endings: " + c for c in crlf]
               + ["leftover note: " + n for n in notes])
    if details:
        return result("Big files, line endings, leftover notes", "WARN", "%d item(s) to look at" % len(details),
                      details)
    return result("Big files, line endings, leftover notes", "PASS", "none")


# --- checks that use a developer tool (requirements-dev.txt) ---------------------------------------------------

def check_vulnerable_packages(offline):
    if offline:
        return result("Known-vulnerable packages", "SKIP", "--offline")
    if not has_module("pip_audit"):
        return result("Known-vulnerable packages", "SKIP", "pip-audit is not installed (requirements-dev.txt)")
    code, out = run([sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "--progress-spinner", "off"])
    if code == 0:
        return result("Known-vulnerable packages", "PASS", "no known vulnerability in requirements.txt")
    rows = [line for line in out.splitlines() if re.match(r"^\S+\s+\S+\s+(GHSA|PYSEC|CVE)-", line)]
    return result("Known-vulnerable packages", "FAIL" if rows else "WARN",
                  "%d known vulnerabilit(ies)" % len(rows) if rows else "pip-audit could not finish",
                  rows[:20] or out.splitlines()[-10:])


def check_security_lint():
    if not has_module("bandit"):
        return result("Security lint (bandit)", "SKIP", "bandit is not installed (requirements-dev.txt)")
    code, out = run([sys.executable, "-m", "bandit", "-q", "-r"] + CODE_DIRS + ["-f", "json"])
    try:
        # bandit prints its JSON first and any warnings after it, in the same stream: read the JSON alone.
        found = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]["results"]
    except (ValueError, KeyError):
        return result("Security lint (bandit)", "WARN", "could not read bandit's answer (exit %s)" % code,
                      out.splitlines()[-10:])
    serious = ["%s:%s %s (%s)" % (r["filename"], r["line_number"], r["issue_text"], r["issue_severity"])
               for r in found if r["issue_severity"] in ("MEDIUM", "HIGH")]
    if serious:
        return result("Security lint (bandit)", "FAIL", "%d medium or high finding(s)" % len(serious), serious)
    # Low findings are listed by kind. In December 2026 all of them were the deliberate ones: Leadvark starts
    # PowerShell, schtasks, git and Notepad by name, without a shell, with fixed arguments (B404, B603, B607).
    kinds = {}
    for r in found:
        key = "%s %s" % (r["test_id"], r["test_name"])
        kinds[key] = kinds.get(key, 0) + 1
    return result("Security lint (bandit)", "PASS", "no medium or high finding; %d low, by kind:" % len(found),
                  ["%s: %d" % kv for kv in sorted(kinds.items(), key=lambda kv: -kv[1])])


def check_code_errors():
    if not has_module("ruff"):
        return result("Code errors (ruff: undefined names, unused imports, syntax)", "SKIP",
                      "ruff is not installed (requirements-dev.txt)")
    code, out = run([sys.executable, "-m", "ruff", "check", "--select", "F,E9", "--output-format", "concise"]
                    + CODE_DIRS + ["tests"])
    found = [line for line in out.splitlines() if re.match(r"^\S+:\d+:\d+:", line)]
    if code not in (0, 1):                              # 1 = findings; anything else = ruff itself failed
        return result("Code errors (ruff: undefined names, unused imports, syntax)", "WARN",
                      "ruff could not run (exit %s)" % code, out.splitlines()[-10:])
    if found:
        return result("Code errors (ruff: undefined names, unused imports, syntax)", "FAIL",
                      "%d finding(s)" % len(found), found[:30])
    return result("Code errors (ruff: undefined names, unused imports, syntax)", "PASS", "none")


def check_pylint():
    if not has_module("pylint"):
        return result("Code quality rating (pylint)", "SKIP", "pylint is not installed (requirements-dev.txt)")
    code, out = run([sys.executable, "-m", "pylint"] + CODE_DIRS + PYLINT_FLAGS)
    m = re.search(r"rated at (-?[\d.]+)/10", out)
    if not m:
        return result("Code quality rating (pylint)", "WARN", "no rating (exit %s)" % code, out.splitlines()[-10:])
    rating = float(m.group(1))
    kinds = {}
    for k in re.findall(r"\(([a-z-]+)\)$", out, re.M):
        kinds[k] = kinds.get(k, 0) + 1
    top = ["%s: %d" % kv for kv in sorted(kinds.items(), key=lambda kv: -kv[1])[:10]]
    return result("Code quality rating (pylint)", "PASS" if rating >= PYLINT_MIN else "WARN",
                  "%.2f/10 with the repo's style flags (minimum %.1f)" % (rating, PYLINT_MIN), top)


def check_dead_code():
    if not has_module("vulture"):
        return result("Dead code (vulture)", "SKIP", "vulture is not installed (requirements-dev.txt)")
    _, out = run([sys.executable, "-m", "vulture"] + CODE_DIRS + ["--min-confidence", "80"])
    found = [line for line in out.splitlines() if line.strip()]
    if found:
        return result("Dead code (vulture)", "WARN", "%d possibly unused item(s)" % len(found), found[:20])
    return result("Dead code (vulture)", "PASS", "nothing unused at 80% confidence")


def check_complexity():
    if not has_module("radon"):
        return result("Very complex functions (radon)", "SKIP", "radon is not installed (requirements-dev.txt)")
    _, out = run([sys.executable, "-m", "radon", "cc", "-n", "E", "-s"] + CODE_DIRS)
    found, current = [], ""
    for line in out.splitlines():
        if line and not line[0].isspace():
            current = line.strip()                      # radon prints each file's name, then its functions
        elif re.search(r"\b[EF] \(\d+\)", line):
            place, name = line.split()[1:3]             # "F 137:0 run - F (46)"
            found.append("%s:%s %s() %s" % (current, place.split(":")[0], name, line.split(" - ")[-1].strip()))
    if found:
        return result("Very complex functions (radon)", "WARN",
                      "%d function(s) rated E or F (ROADMAP: split one when a change touches it)" % len(found),
                      found)
    return result("Very complex functions (radon)", "PASS", "none rated E or F")


def check_coverage():
    if not has_module("coverage"):
        return result("Test coverage", "SKIP", "coverage is not installed (requirements-dev.txt)")
    with tempfile.TemporaryDirectory() as folder:
        data = "--data-file=" + os.path.join(folder, "coverage")
        code, out = run([sys.executable, os.path.join("tests", "run_all.py"), "--quiet",
                         "--coverage", os.path.join(folder, "coverage")])
        if code != 0:
            return result("Test coverage", "FAIL", "the tests failed under coverage", out.splitlines()[-10:])
        run([sys.executable, "-m", "coverage", "combine", data, folder])
        code, out = run([sys.executable, "-m", "coverage", "report", data])
    m = re.search(r"^TOTAL.*?(\d+)%\s*$", out, re.M)
    if not m:
        return result("Test coverage", "WARN", "no total in coverage's report", out.splitlines()[-10:])
    pct = int(m.group(1))
    low = [line for line in out.splitlines() if re.search(r"\s(\d+)%\s*$", line)
           and int(re.search(r"(\d+)%\s*$", line).group(1)) < 60 and not line.startswith("TOTAL")]
    return result("Test coverage", "PASS" if pct >= COVERAGE_MIN else "WARN",
                  "%d%% of Leadvark's lines run in the offline tests (minimum %d%%)" % (pct, COVERAGE_MIN),
                  ["under 60%: " + line.split()[0] for line in low])


CHECKS = [check_tests, check_secret_scan, check_version, check_workflows, check_public_files, check_code_errors,
          check_security_lint, check_pylint, check_dead_code, check_complexity, check_coverage]


def audit(offline=False):
    files = tracked_files()
    results = [c() for c in CHECKS[:5]]
    results.insert(2, check_private_files(files))
    results.append(check_file_hygiene(files))
    results.append(check_vulnerable_packages(offline))
    results += [c() for c in CHECKS[5:]]
    return results


def table(results):
    lines = ["AUDIT of %s" % REPO, ""]
    for r in results:
        lines.append("%-5s %s: %s" % (r["status"], r["check"], r["summary"]))
        for d in r["details"][:30]:
            lines.append("        %s" % d)
    counts = {s: sum(r["status"] == s for r in results) for s in ("PASS", "WARN", "FAIL", "SKIP")}
    lines += ["", "%(PASS)d passed, %(WARN)d to look at, %(FAIL)d failed, %(SKIP)d skipped" % counts]
    return "\n".join(lines)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Audit this repo: tests, security, code quality, public-repo hygiene.")
    ap.add_argument("--json", help="also write the results to this file")
    ap.add_argument("--offline", action="store_true", help="skip the known-vulnerable-packages check")
    args = ap.parse_args(argv)
    results = audit(offline=args.offline)
    print(table(results))
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(results, fh, indent=1)
    return 1 if any(r["status"] == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
