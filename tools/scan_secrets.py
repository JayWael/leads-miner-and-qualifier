"""Refuse to commit anything that looks like a key, a token, or someone's private address.

    python tools/scan_secrets.py --staged          # what the pre-commit hook runs
    python tools/scan_secrets.py --all             # every tracked file (before a push)
    python tools/scan_secrets.py --deny FILE ...   # also refuse every word listed in FILE (one per line)

WHY
---
This repo is meant to go public. A key pushed once is public forever, even if a later commit deletes it, because
the history keeps it. So every commit is scanned first, and the scan fails closed: anything that looks like a key
stops the commit until a person looks.

What it looks for:
* key files by name (google-places-key.txt, gemini-key.txt, apify-key.txt, openrouter-key.txt, sheet.json,
  settings.json);
* Google API keys (AIza...), Apify tokens (apify_api_...), GitHub tokens, private key blocks, OpenAI-style keys;
* Apps Script web app addresses and Google Sheet addresses (they point at one person's sheet);
* email addresses, except example ones, GitHub's no-reply addresses and the co-author line;
* `--deny FILE`: any extra words a maintainer keeps OUTSIDE the repo (their own name variants, company names,
  personal ids), so the list of private words is never itself published. One word or phrase per line, matched as a
  whole word ("shop" does not match "shops" or "workshop"); a line `allow: <path> <word>` lets one word stand in one
  file (the licence holder's name in LICENSE, say). tools/traces_check.py reads the same file the same way.
"""
import argparse
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN_FILES = {"google-places-key.txt", "gemini-key.txt", "apify-key.txt", "openrouter-key.txt", "sheet.json",
                   "settings.json", "Code.local.gs", ".env"}
PATTERNS = [
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("Apify token", re.compile(r"apify_api_[A-Za-z0-9]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("API secret", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("Apps Script web app address", re.compile(r"script\.google\.com/macros/s/AKfy[0-9A-Za-z_\-]{20,}")),
    ("Google Sheet address", re.compile(r"docs\.google\.com/spreadsheets/d/[0-9A-Za-z_\-]{25,}")),
    ("OAuth client id", re.compile(r"\d{6,}-[0-9a-z]{20,}\.apps\.googleusercontent\.com")),
]
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
ALLOWED_EMAIL = re.compile(r"(@example\.(com|org|net)$|\.example$|@users\.noreply\.github\.com$"
                           r"|^noreply@anthropic\.com$|@(test|invalid|localhost)$"
                           r"|\.(png|jpg|jpeg|svg|gif|webp)$)", re.I)
# Example and placeholder addresses the code itself lists as junk to filter out (leadvark/website.py) and fixtures.
ALLOWED_FILES_FOR_EMAILS = ("leadvark/website.py", "tests/")
TEXT_EXT = (".py", ".md", ".txt", ".json", ".gs", ".ps1", ".cmd", ".bat", ".html", ".csv", ".yml", ".yaml",
            ".toml", ".cfg", ".ini", "", ".gitignore", ".sh")


def files(mode):
    """The files to scan. Raises when git fails: an empty list would read as "clean" (fail closed, not open)."""
    if mode == "staged":
        out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd=REPO,
                             capture_output=True, text=True, check=True).stdout
    else:
        out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f.strip()]


def staged_text(path, mode):
    if mode == "staged":
        res = subprocess.run(["git", "show", ":" + path], cwd=REPO, capture_output=True, check=True)
        data = res.stdout
    else:
        with open(os.path.join(REPO, path), "rb") as fh:
            data = fh.read()
    return data.decode("utf-8", errors="replace")


def scan(paths, mode, deny):
    problems = []
    for p in paths:
        name = os.path.basename(p)
        if name in FORBIDDEN_FILES or name.endswith(("-key.txt", ".damaged")):
            problems.append("%s: a key or private settings file must never be committed" % p)
            continue
        if not p.lower().endswith(TEXT_EXT) and "." in name:
            continue                               # binary (the xlsx template): built from code, checked by tests
        text = staged_text(p, mode)
        for label, rx in PATTERNS:
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                problems.append("%s:%d: looks like a %s" % (p, line, label))
        if not p.replace("\\", "/").startswith(ALLOWED_FILES_FOR_EMAILS):
            for m in EMAIL.finditer(text):
                if not ALLOWED_EMAIL.search(m.group(0)):
                    line = text.count("\n", 0, m.start()) + 1
                    problems.append("%s:%d: an email address (%s...)" % (p, line, m.group(0)[:3]))
        problems += deny_hits(p, text, deny)
    return problems


def load_deny(path):
    """(words, allowed) from a deny file: words lower-cased; allowed = {(path, word)} from `allow:` lines."""
    words, allowed = [], set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("allow:"):
                parts = line[6:].strip().split(None, 1)
                if len(parts) == 2:
                    allowed.add((parts[0].replace("\\", "/"), parts[1].lower()))
                continue
            words.append(line.lower())
    return words, allowed


def deny_hits(path, text, deny):
    """One problem per private word found as a whole word, unless an `allow:` line lets it stand in this file.
    The word itself is never printed: the report would publish what the list keeps private."""
    words, allowed = deny if isinstance(deny, tuple) else (deny, set())
    rel, low, out = path.replace("\\", "/"), text.lower(), []
    for w in words:
        if (rel, w) in allowed:
            continue
        for m in re.finditer(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(w), low):
            out.append("%s:%d: a word from the private deny list" % (path, low.count("\n", 0, m.start()) + 1))
    return out


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--staged", action="store_true")
    g.add_argument("--all", action="store_true")
    ap.add_argument("--deny", help="a file outside the repo with one private word per line")
    a = ap.parse_args()
    mode = "all" if a.all else "staged"
    deny = ([], set())
    deny_file = a.deny or os.environ.get("LEADVARK_DENY_FILE", "")
    if deny_file:
        deny = load_deny(deny_file)
    try:
        listed = files(mode)
        problems = scan(listed, mode, deny)
    except (OSError, subprocess.CalledProcessError) as exc:
        print("SECRET SCAN FAILED: git could not list or read the files (%s), so nothing was checked." % exc)
        return 1
    if problems:
        print("SECRET SCAN FAILED: nothing was committed.")
        for p in problems:
            print("  " + p)        # the match itself is never printed, only where it is
        return 1
    print("secret scan: clean (%d files%s)" % (len(listed), ", deny list applied" if deny[0] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
