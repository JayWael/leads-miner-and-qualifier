"""Where leads go: the user's own Google Sheet (through a small Apps Script in that sheet), an Excel file on the PC,
or a CSV file.

WHY AN APPS SCRIPT, NOT A GOOGLE CLOUD LOGIN
--------------------------------------------
Writing to Google Sheets from Python normally needs a Google Cloud project, an OAuth consent screen and a login
token. For a personal project left in Google's "Testing" mode, that token expires every 7 days, so a daily run
would silently stop writing within a week. Instead:

* the user uploads `templates/leads-template.xlsx` to Google Drive and opens it as a Google Sheet;
* pastes `apps-script/Code.gs` into the sheet (Extensions > Apps Script) and deploys it as a web app that runs as
  them;
* Leadvark sends rows to that web app's address with a secret token (in `sheet.json`, git-ignored).
Nothing depends on anyone else's Google account, and the same script sends the daily email from the user's own
Gmail (MailApp), so no email setup is needed either.

WHY THE WRITE IS CHECKED AFTERWARDS
-----------------------------------
A write can succeed and still be wrong: a shifted column writes cleanly and reports success. So after appending,
Leadvark reads the new rows back and compares them with what it sent. The header is checked before every write,
and the script refuses to write when the sheet's header differs from leadnorm.COLUMNS.

WHY THE FILE ON THE PC IS AN EXCEL FILE, NOT A CSV
--------------------------------------------------
A CSV only holds text, so Excel guesses what each value is when it opens one:
* "+49 89 1234 5678" becomes a number like 4.99E+11, its "+" gone (in every country);
* on a German, French or Spanish Windows, Excel splits CSV columns at ";", so every row lands in column A, and a
  rating such as "4.8" can turn into a date;
* a review quote that starts with "=" would run as a formula.
An .xlsx file stores each cell's kind, so the Excel file is written the way the sheet script writes the Google
Sheet: text columns as text, number columns as numbers. It starts as a copy of `templates/leads-template.xlsx`
(header, frozen first row, text formats, the "Read me" tab). CSV stays for people who import leads into another
tool; onboarding offers the Excel file.

A file that is open in Excel cannot be replaced (Windows locks it). The write then stops with a plain message and
the rows are built again by the next run; the file is saved through a temporary copy, so a crash mid-save never
leaves a half-written file.
"""
import csv
import os
import re
import shutil
import uuid

from . import common, leadnorm


class OutputError(RuntimeError):
    pass


def sheet_config_path():
    return os.path.join(common.home(), "sheet.json")


class SheetOutput:
    label = "Google Sheet"

    def __init__(self, url, token):
        self.url = url
        self.token = token

    def call(self, action, **kw):
        body = dict(kw, token=self.token, action=action)
        try:
            data = common.http_json(self.url, body, timeout=90, retries=3)
        except common.HttpError as exc:
            raise OutputError("the sheet's script did not answer (HTTP %s). Is the web app deployed with access "
                              "'Anyone'?" % exc.code) from exc
        if not data.get("ok"):
            raise OutputError("the sheet's script said: %s" % data.get("error"))
        return data

    @staticmethod
    def _read(parse):
        """parse(), where an answer without the expected fields raises OutputError, the one error the run handles."""
        try:
            return parse()
        except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as exc:
            raise OutputError("the sheet's script gave an answer that could not be read (%s: %s)"
                              % (type(exc).__name__, exc)) from exc

    def ping(self):
        return self.call("ping")

    KEYS_PAGE = 50000                   # rows per "keys" answer (the script's own limit is the same)

    def iter_keys(self):
        """Every row's identity, page by page. A script from before version 2 sends every row in one answer and
        no total, so one call is all there is."""
        offset = 0
        while True:
            data = self.call("keys", offset=offset, limit=self.KEYS_PAGE)
            keys = self._read(lambda d=data: [{"place_id": k[0], "phone": k[1], "name": k[2], "street": k[3]}
                                              for k in d.get("keys") or []])
            yield from keys
            offset += len(keys)
            if "total" not in data or not keys or offset >= self._read(lambda d=data: int(d["total"])):
                return

    def read_keys(self):
        return list(self.iter_keys())

    def rows_left(self):
        """How many more leads the spreadsheet can take (Google allows 10 million cells), or None when the script
        is older than version 2 and does not say."""
        left = self.ping().get("rows_left")
        return None if left is None else self._read(lambda: int(left))

    # Rows per request. A run of thousands of leads goes in several requests: one huge request can pass the web
    # app's time limit (6 minutes) and size limit, and the script reads back at most 2,000 rows at a time.
    CHUNK = 500

    def append(self, rows):
        if not rows:
            return {"appended": 0}
        total = {"appended": 0, "readback_ok": True, "readback_problems": []}
        for start in range(0, len(rows), self.CHUNK):
            try:
                res = self._append_chunk(rows[start:start + self.CHUNK])
            except OutputError as exc:
                # The parts already in the sheet, for an honest report.
                exc.appended = total["appended"] + getattr(exc, "chunk_appended", 0)
                raise
            total["appended"] += res.get("appended", 0)
            total.setdefault("first_row", res.get("first_row"))
            total["last_row"] = res.get("last_row")
            total["readback_ok"] = total["readback_ok"] and res["readback_ok"]
            total["readback_problems"] = (total["readback_problems"] + res["readback_problems"])[:10]
        return total

    def _append_chunk(self, rows):
        values = [leadnorm.row_values(r) for r in rows]
        # The batch id makes a retried append safe: the script writes each batch once (see Code.gs).
        res = self.call("append", columns=leadnorm.COLUMNS, rows=values, batch=uuid.uuid4().hex)
        # The script answers "ok" only after writing the whole batch, so its rows are in the sheet from here on, even
        # when the rest of its answer is odd or the check below fails.
        res["appended"] = len(values)

        def differences():
            rows_back = self.call("readback", first_row=res["first_row"], last_row=res["last_row"]).get("rows") or []
            return rows_back, ["%s / %s: sent %r, sheet has %r" % (sent[0], col, a, b)
                               for sent, got in zip(values, rows_back)
                               for col, a, b in zip(leadnorm.COLUMNS, sent, got)
                               if str(a).strip() != str(b).strip() and not _same_number(a, b)]
        try:
            back, bad = self._read(differences)
        except OutputError as exc:
            exc.chunk_appended = res["appended"]
            raise
        if len(back) != len(values):
            bad.append("sent %d rows, read back %d" % (len(values), len(back)))
        res["readback_ok"] = not bad
        res["readback_problems"] = bad[:10]
        return res

    def email(self, subject, body, to=""):
        return self.call("email", subject=subject, body=body, to=to)


def _number(v):
    """4.8 or "4.8" -> 4.8, "12" -> 12; None when it is not a number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        f = float(str(v).strip())
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _same_number(a, b):
    """True when two cells hold the same number. A sheet in a German, French or Spanish locale shows 4.8 as
    "4,8", which is the same number, not a changed row."""
    try:
        return abs(float(str(a).replace(",", ".")) - float(str(b).replace(",", "."))) < 1e-9
    except (TypeError, ValueError):
        return False


_PLAIN_NUMBER = re.compile(r"^[+-]?[\d\s().-]+$")


def csv_safe(value):
    """A cell a spreadsheet will show as text, never run as a formula.

    WHY: a CSV opened in Excel or imported into Google Sheets runs any cell that starts with = + - @ as a formula,
    and names, addresses, websites and review quotes come from strangers on the internet. Such a cell gets a
    leading apostrophe, the standard way to say "this is text". Phone numbers ("+441614960101") and plain numbers
    ("-2") are left as they are: they are numbers, not formulas, and importers need them unchanged."""
    s = "" if value is None else str(value)
    if s[:1] in ("=", "@", "\t", "\r") or (s[:1] in ("+", "-") and not _PLAIN_NUMBER.match(s)):
        return "'" + s
    return value


def csv_plain(value):
    """csv_safe() undone, for reading the file back."""
    s = str(value or "")
    return s[1:] if s[:1] == "'" and s[1:2] in ("=", "@", "+", "-", "\t", "\r") else s


class CsvOutput:
    label = "CSV file"

    def __init__(self, path=None):
        self.path = path or common.data_dir("leads.csv")

    def iter_keys(self):
        """Each row's identity, one row at a time (a year of big runs makes a CSV of millions of rows)."""
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8-sig", newline="") as fh:
                rd = csv.DictReader(fh)
                if rd.fieldnames and rd.fieldnames != leadnorm.COLUMNS[:len(rd.fieldnames)]:
                    raise OutputError("%s has different columns from this version of Leadvark" % self.path)
                for r in rd:
                    yield {"place_id": r.get("Place ID", ""), "phone": csv_plain(r.get("Phone (international)")),
                           "name": csv_plain(r.get("Business Name")), "street": csv_plain(r.get("Street"))}
        except PermissionError as exc:
            raise OutputError(LOCKED % self.path) from exc

    def read_keys(self):
        return list(self.iter_keys())

    def append(self, rows):
        new = not os.path.exists(self.path) or os.path.getsize(self.path) == 0     # an empty file has no header
        size = 0 if new else os.path.getsize(self.path)
        try:
            with open(self.path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(leadnorm.COLUMNS)
                for r in rows:
                    w.writerow([csv_safe(v) for v in leadnorm.row_values(r)])
                common.to_disk(fh)               # before the ledger says these leads are written
        except PermissionError as exc:
            raise OutputError(LOCKED % self.path) from exc
        except OSError as exc:
            # A full disk, say. The file goes back to how it was (a new one is removed, so the next write starts it
            # with its header), and no half-written row is left at its end; the next run writes these leads again.
            try:
                if new:
                    os.remove(self.path)
                else:
                    with open(self.path, "r+b") as fh:
                        fh.truncate(size)
            except OSError:
                pass
            raise OutputError("%s could not be written: %s" % (self.path, exc)) from exc
        return {"appended": len(rows), "file": self.path, "readback_ok": True}

    def email(self, subject, body, to=""):
        raise OutputError("the daily email needs the Google Sheet output")


LOCKED = ("%s is open in another program (Excel?), which locks it. Close it: the next run adds these leads, "
          "and nothing was spent twice")


def template_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates",
                        "leads-template.xlsx")


class ExcelOutput:
    """leads.xlsx in data/, then leads-2.xlsx, leads-3.xlsx ... once a file holds ROWS_PER_FILE leads.

    WHY SEVERAL FILES: an Excel file cannot be added to; the whole file is read and written again. Measured on a
    20,000-row file: 9 seconds to read its keys and 27 seconds to add 2,000 rows, and both grow with the file. A new
    file every ROWS_PER_FILE rows keeps every run's write the same size, and the keys of a file that has not
    changed since the last run come from the database (db.file_keys_get) instead of reading the file again."""
    label = "Excel file"
    ROWS_PER_FILE = 25000

    def __init__(self, path=None):
        self.path = path or common.data_dir("leads.xlsx")

    def numbered(self, n):
        base, ext = os.path.splitext(self.path)
        return self.path if n == 1 else "%s-%d%s" % (base, n, ext)

    def files(self):
        """The files that exist, in order."""
        out, n = [], 1
        while os.path.exists(self.numbered(n)):
            out.append(self.numbered(n))
            n += 1
        return out

    @staticmethod
    def _sig(path):
        st = os.stat(path)
        return "%d:%d" % (st.st_size, st.st_mtime_ns)

    @staticmethod
    def _open(path, read_only=False):
        from openpyxl import load_workbook
        wb = problem = None
        try:
            wb = load_workbook(path, read_only=read_only)
            if "Leads" not in wb.sheetnames:
                problem = "%s has no tab named Leads" % path
            else:
                ws = wb["Leads"]
                header = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1), ())]
                if header[:len(leadnorm.COLUMNS)] == leadnorm.COLUMNS:
                    return wb, ws
                problem = ("%s has different columns from this version of Leadvark (row 1 of the Leads tab was "
                           "changed?)" % path)
        except PermissionError as exc:
            problem, cause = LOCKED % path, exc
        except Exception as exc:                    # a damaged file or one saved in another format
            problem, cause = "%s could not be opened as an Excel file (%s)" % (path, type(exc).__name__), exc
        else:
            cause = None
        if wb:
            wb.close()        # a read-only workbook keeps the file open, and Windows will not replace an open file
        raise OutputError(problem) from cause

    def _read_file(self, path):
        wb, ws = self._open(path, read_only=True)
        out = []
        try:
            for r in ws.iter_rows(min_row=2, values_only=True):
                r = list(r) + [None] * (len(leadnorm.COLUMNS) - len(r))
                if any(v not in (None, "") for v in r[:len(leadnorm.COLUMNS)]):
                    out.append(_key(dict(zip(leadnorm.COLUMNS, r))))
        except Exception as exc:                    # the rows are read here, not at _open: damage shows only now
            raise OutputError("%s could not be read as an Excel file (%s)" % (path, type(exc).__name__)) from exc
        finally:
            wb.close()
        return out

    def _keys_of(self, path):
        from . import db
        sig = self._sig(path)
        keys = db.file_keys_get(path, sig)
        if keys is None:
            keys = self._read_file(path)
            db.file_keys_put(path, sig, keys)
        return keys

    def iter_keys(self):
        """Each row's identity, one file at a time (a file holds at most ROWS_PER_FILE rows)."""
        for path in self.files():
            yield from self._keys_of(path)

    def read_keys(self):
        return list(self.iter_keys())

    def append(self, rows):
        from . import db
        n = max(1, len(self.files()))
        left, written = list(rows), []
        try:
            while left:
                path = self.numbered(n)
                if not os.path.exists(path):
                    self._new_file(path)
                before = self._keys_of(path)
                if len(before) >= self.ROWS_PER_FILE:
                    n += 1
                    continue
                part = left[:self.ROWS_PER_FILE - len(before)]
                self._write(path, part)
                left = left[len(part):]
                db.file_keys_put(path, self._sig(path), before + [_key(r) for r in part])
                written.append(path)
        except OutputError as exc:
            exc.appended = len(rows) - len(left)      # the files already saved, for an honest report
            raise
        return {"appended": len(rows), "file": written[-1] if written else self.path, "files": written,
                "readback_ok": True}

    def _write(self, path, rows):
        wb, ws = self._open(path)
        # The template formats 1,000 empty rows as text, so the sheet's own row count says nothing: the new rows go
        # under the last row that holds a value.
        last = 1
        for n in range(ws.max_row, 1, -1):
            if any(ws.cell(n, c).value not in (None, "") for c in range(1, len(leadnorm.COLUMNS) + 1)):
                last = n
                break
        for k, r in enumerate(rows):
            for c, (col, v) in enumerate(zip(leadnorm.COLUMNS, leadnorm.row_values(r)), start=1):
                cell = ws.cell(last + 1 + k, c)
                if v in (None, ""):
                    cell.value = None
                elif col in leadnorm.NUMBER_COLUMNS and _number(v) is not None:
                    cell.value = _number(v)
                else:
                    cell.value = str(v)
                    cell.data_type = "s"            # never a formula, even when the text starts with "="
                    cell.number_format = "@"
        self._swap_in(path, wb.save)

    def _new_file(self, path):
        """Start a file from the template."""
        self._swap_in(path, lambda tmp: shutil.copyfile(template_path(), tmp))

    @staticmethod
    def _swap_in(path, write):
        """Write a copy, force it to disk, swap it in (common.save_json says why): the file holds every lead so far,
        and a power cut or a full disk must leave the old one whole."""
        tmp = path + ".saving.xlsx"
        try:
            write(tmp)
            with common.when_free(lambda: open(tmp, "r+b")) as fh:
                common.to_disk(fh)
            common.replace_file(tmp, path)
        except OSError as exc:
            try:
                os.remove(tmp)
            except OSError:
                pass                              # never made, or held by an antivirus scan: the next save reuses it
            if isinstance(exc, PermissionError):
                raise OutputError(LOCKED % path) from exc
            raise OutputError("%s could not be written: %s" % (path, exc)) from exc

    def email(self, subject, body, to=""):
        raise OutputError("the daily email needs the Google Sheet output")


def _key(row):
    """The four cells that identify a business, from a row dict (column name -> value)."""
    return {"place_id": str(row.get("Place ID") or ""), "phone": str(row.get("Phone (international)") or ""),
            "name": str(row.get("Business Name") or ""), "street": str(row.get("Street") or "")}


def make(settings):
    if settings["output"]["kind"] == "excel":
        return ExcelOutput()
    if settings["output"]["kind"] == "csv":
        return CsvOutput()
    try:
        cfg = common.load_json(sheet_config_path(), {})
    except ValueError as exc:
        raise OutputError("sheet.json could not be read (%s): run `python -m leadvark sheet-setup` again" % exc) from exc
    if not isinstance(cfg, dict) or not cfg.get("url") or not cfg.get("token"):
        raise OutputError("the Google Sheet is not connected yet: run `python -m leadvark sheet-setup`")
    return SheetOutput(cfg["url"], cfg["token"])
