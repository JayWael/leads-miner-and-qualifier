"""Look for traces of the maintainer's own use of the miner anywhere a visitor can read: `python tools/traces_check.py`.

WHY
---
This project started as one person's private tool and was rewritten as a general one. A public repository should
read as what it is now. Words that tie it to the maintainer's own business, customers, places or other projects, and
why-comments that tell an old story instead of giving the reason, are found here before they are published. The secret scan (scan_secrets.py) looks for keys; this looks for history.

WHAT IT READS
-------------
* every file git would publish (tracked, plus new files not ignored), including the text inside the Excel template;
* with `--history`: every file of every commit, every commit message, and every author and committer name and email.

WHAT IT LOOKS FOR
-----------------
1. **Private words** from a file kept OUTSIDE the repository (`--words FILE`, or the LEADMINER_DENY_FILE
   environment variable): one word or phrase per line, matched as whole words, any case. A line
   `allow: <path> <word>` lets one word stand in one file (the LICENSE holder's name, for example). These are
   failures.
2. **Signs of an older private system**: talk of a "production" system this one came from, sibling projects,
   another tracker's issue numbers (OLD_SYSTEM below). Failures.
3. **Dated stories**: a date or a numbered live test in a code comment, a docstring or a Markdown page. Reasons age well,
   stories do not. A date that cites a price page ("read 2026-12-16") is fine. Warnings, listed for a person.

Exit code 1 when there is a failure. Warnings alone exit 0.
"""
import argparse
import io
import os
import re
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_secrets  # noqa: E402  (a sibling script in tools/)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

OLD_SYSTEM = [
    re.compile(r"\bproduction\b", re.I),                         # this repo never needs the word
    re.compile(r"\b(?:miner|tool|version) this one is based on\b", re.I),
    re.compile(r"\b(?:once (?:got|served|saved|erased|blocked|carried|became|wrote|lost|cost)|was once|were once)\b",
               re.I),                                            # "it once happened" stories (say the rule instead)
    re.compile(r"\bsibling (?:job|engine|project|tool|repo)", re.I),
    re.compile(r"\bjob[- ]hunt(?:ing)? engine\b", re.I),
    re.compile(r"\b(?:ISS|R)-\d{2,3}\b"),                       # issue numbers of another tracker
]
DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")
CITED_DATE = re.compile(r"(?:read|checked|as of|on Google's page|pricing)[^\n]{0,40}20\d\d-\d\d-\d\d", re.I)
LIVE_TEST = re.compile(r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
                       r"\d+(?:st|nd|rd|th)) live (?:test|onboarding test)\b", re.I)
CODE_EXT = (".py", ".gs", ".js", ".ps1", ".cmd")
PROSE_EXT = (".md", ".html", ".txt")
NO_DATE_CHECK = ("CHANGELOG.md",)


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, check=True).stdout


def load_words(path):
    """The deny file, read exactly as the secret scan reads it (one format, one reader)."""
    return scan_secrets.load_deny(path) if path else ([], set())


def text_of(name, data):
    """A file's readable text; for an Office file, the text of every XML part inside it."""
    if name.lower().endswith((".xlsx", ".docx", ".pptx")):
        out = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for part in z.namelist():
                if part.endswith((".xml", ".rels")):
                    out.append(z.read(part).decode("utf-8", "replace"))
        return "\n".join(out)
    if b"\0" in data[:4096]:
        return ""                                       # another binary file: nothing a reader sees as text
    return data.decode("utf-8", "replace")


def comment_lines(name, text):
    """(line number, line) for the lines a reader takes as prose: comments and docstrings in code, every line of a
    Markdown or HTML file."""
    if name.endswith(PROSE_EXT):
        return list(enumerate(text.splitlines(), 1))
    if not name.endswith(CODE_EXT):
        return []
    out, in_doc = [], False
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        quotes = s.count('"""') + s.count("'''")
        if in_doc or quotes or s.startswith(("#", "//", "*", "/*", "REM ", "::")) or " # " in line or " // " in line:
            out.append((n, line))
        if quotes % 2 == 1:
            in_doc = not in_doc
    return out


def check_text(where, name, text, words, allow, fails, warns):
    rel = name.replace("\\", "/")
    for hit in scan_secrets.deny_hits(rel, text, (words, allow)):
        fails.append(hit.replace(rel, where, 1).replace("a word from the private deny list", "private word"))
    for rx in OLD_SYSTEM if rel != "tools/traces_check.py" else ():    # its own list would match itself
        for m in rx.finditer(text):
            fails.append("%s:%d: sign of an older private system: %r"
                         % (where, text.count("\n", 0, m.start()) + 1, m.group(0)))
    if os.path.basename(rel) in NO_DATE_CHECK:
        return
    for n, line in comment_lines(rel, text):
        # A Markdown quote ("> ...") is a sample of the miner's output, whose review cells carry dates.
        if DATE.search(line) and not CITED_DATE.search(line) and not line.lstrip().startswith(">"):
            warns.append("%s:%d: a date in a comment: %s" % (where, n, line.strip()[:110]))
        elif LIVE_TEST.search(line):
            warns.append("%s:%d: a numbered live test in a comment: %s" % (where, n, line.strip()[:110]))


def published_files():
    names = git("ls-files", "-z").decode("utf-8").split("\0")
    names += git("ls-files", "-z", "--others", "--exclude-standard").decode("utf-8").split("\0")
    return sorted({n for n in names if n and os.path.exists(os.path.join(REPO, n))})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--words", default=os.environ.get("LEADMINER_DENY_FILE", ""),
                    help="the private word file, kept outside the repository")
    ap.add_argument("--history", action="store_true", help="also every commit, message and author")
    ap.add_argument("--no-warnings", action="store_true", help="list failures only")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")       # comments quote Japanese, Arabic ...
    words, allow = load_words(a.words)
    fails, warns = [], []
    for name in published_files():
        with open(os.path.join(REPO, name), "rb") as fh:
            check_text(name, name, text_of(name, fh.read()), words, allow, fails, warns)
    if a.history:
        seen = set()
        for commit in git("rev-list", "--all").decode().split():
            for entry in git("ls-tree", "-r", "-z", commit).decode("utf-8").split("\0"):
                if not entry:
                    continue
                meta, name = entry.split("\t", 1)
                blob = meta.split()[2]
                if blob in seen:
                    continue
                seen.add(blob)
                f2, w2 = [], []
                check_text("%s@%s" % (name, commit[:7]), name, text_of(name, git("cat-file", "blob", blob)),
                           words, allow, f2, w2)
                fails.extend(f2)
        log = git("log", "--all", "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e").decode("utf-8", "replace")
        for rec in filter(None, (r.strip() for r in log.split("\x1e"))):
            sha, *fields = rec.split("\x1f")
            check_text("commit %s" % sha[:7], "COMMIT_MESSAGE", "\n".join(fields), words, allow, fails, [])
    for line in fails:
        print("FAIL  " + line)
    if not a.no_warnings:
        for line in warns:
            print("WARN  " + line)
    print("traces check: %d failure(s), %d warning(s)%s%s" % (
        len(fails), len(warns), ", private word list applied" if words else ", NO private word list given",
        ", history included" if a.history else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
