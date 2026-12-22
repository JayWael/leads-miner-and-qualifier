# Security

## Reporting a problem

If you find a way this tool could leak a key, read files it should not, or spend a user's money without their yes,
please report it privately: use **Report a vulnerability** on the repository's Security tab. Please do not open a
public issue with the details. If that button is missing, open an issue titled "Security contact, please" with no
details in it, and the maintainer will reply with a private way to send them.

## What the tool is built to protect

- **Keys** stay in one-line, git-ignored files in the folder (`*-key.txt`, `sheet.json`). The miner never prints
  them, and the errors that web services send back pass through `common.redact`, which hides every key the miner
  has read, before anyone sees them. Claude Code is told never to
  read them into a chat (`CLAUDE.md`, rule 1).
- **The user's disk.** The miner opens web addresses only (`http` and `https`). A business listing whose "website"
  is a `file://` address is dropped, not read (`leadnorm.normalise_url`, `common.web_only`).
- **The user's network.** A listed website that points into a private network (the user's router, say), or that
  redirects there, is not fetched (`common.public_only`). A site's robots.txt "no" is honoured (`website.py`).
- **The user's sheet and files.** The Apps Script web app accepts writes only with the secret token made on the
  user's own PC (`miner/sheet_setup.py`). It writes every text cell as plain text (the Excel file does the same),
  and the CSV file puts an apostrophe before any cell that starts with = + - @ (`output.csv_safe`), so nothing a
  business typed into Google can run as a formula. The script sends at most 5 emails a day, one address each.
- **Money.** Paid services are off until the user sets a cap, and the miner stops at the cap (`docs/SETTINGS.md`).
- **The repository.** A secret scan runs before every commit (`.githooks/pre-commit`) and on GitHub for every push
  (`.github/workflows/tests.yml`).

## Supported versions

Only the newest version gets fixes. The miner needs Python 3.11 or newer: older Pythons no longer get security
fixes, and neither do the package versions that still run on them.
