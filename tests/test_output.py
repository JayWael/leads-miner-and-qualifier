"""The validator, the CSV output, and the sheet output (with a fake sheet script)."""
import csv
import os
import unittest

from helpers import HomeCase

from leadvark import common, leadnorm, output, validate


def row(name, pid, phone, **extra):
    r = leadnorm.empty_row()
    r.update({"Business Name": name, "Place ID": pid, "Phone (international)": phone, "Phone": phone,
              "Reviews": 10, "Street": "1 Test Street"})
    r.update(extra)
    return r


class Validator(HomeCase):
    def test_bad_rows_are_held_back_good_rows_pass(self):
        s = self.settings()
        rows = [row("A%d" % i, "p%d" % i, "+4416149601%02d" % i) for i in range(9)]
        rows.append(row("Bad", "p99", "0161 496 0199"))                   # not international
        good, held, warns, refused, why = validate.check(rows, s)
        self.assertEqual(len(good), 9)
        self.assertEqual(len(held), 1)
        self.assertFalse(refused)

    def test_more_than_one_in_five_bad_refuses_the_batch(self):
        s = self.settings()
        rows = [row("A", "p1", "+441614960101"), row("B", "p2", "bad"), row("C", "p3", "bad")]
        good, held, warns, refused, why = validate.check(rows, s)
        self.assertTrue(refused)
        self.assertEqual(good, [])
        self.assertIn("more than 1 in 5", why)

    def test_duplicate_in_batch_and_directory_site_and_placeholder_email(self):
        s = self.settings()
        rows = [row("A", "p1", "+441614960101"), row("A again", "p2", "+441614960101"),
                row("C", "p3", "+441614960103", Website="https://www.yelp.co.uk/biz/c"),
                row("D", "p4", "+441614960104", Email="john@doe.com")] + \
               [row("E%d" % i, "e%d" % i, "+4416149602%02d" % i) for i in range(12)]
        good, held, warns, refused, why = validate.check(rows, s)
        reasons = {h["row"]["Business Name"]: " ".join(h["reasons"]) for h in held}
        self.assertNotIn("A again", reasons)                           # a second listing is skipped, not a fault
        self.assertNotIn("A again", [g["Business Name"] for g in good])
        self.assertIn("A again: skipped, the same business as A (same phone or place) in this run", warns)
        self.assertIn("directory", reasons["C"])
        self.assertIn("placeholder", reasons["D"])
        self.assertFalse(refused)


    def test_one_fault_or_one_duplicate_never_stops_a_small_batch(self):
        # A second listing of the same business is not a fault: counted as one, a single copy in a batch of 4
        # would refuse the whole batch as "more than 1 in 5".
        s = self.settings()
        rows = [row("A", "p1", "+966500000107"), row("A copy", "p2", "+966500000107"),
                row("B", "p3", "+966500000108"), row("C", "p4", "+966500000109")]
        good, held, warns, refused, why = validate.check(rows, s)
        self.assertFalse(refused, why)
        self.assertEqual([g["Business Name"] for g in good], ["A", "B", "C"])
        rows[2]["Phone (international)"] = "bad"
        good, held, warns, refused, why = validate.check(rows, s)
        self.assertFalse(refused, why)                                 # 1 faulty of 4: held back, the rest written
        self.assertEqual(len(held), 1)
        rows[3]["Phone (international)"] = "bad"
        self.assertTrue(validate.check(rows, s)[3])                    # 2 faulty of 4: something is broken

    def test_leads_without_opening_hours_make_one_warning_not_one_each(self):
        # One warning per business would push real problems out of the report's first 8.
        s = self.settings()
        rows = [row("A%d" % i, "p%d" % i, "+4416149601%02d" % i) for i in range(9)]
        rows[0]["Hours Closed / Week"] = 72.0
        good, held, warns, refused, why = validate.check(rows, s)
        self.assertEqual(warns, ["8 leads list no opening hours on Google, so the Hours Closed / Week cell is blank"])
        for r in rows[1:8]:
            r["Hours Closed / Week"] = 0.0
        self.assertEqual(validate.check(rows, s)[2],
                         ["1 lead lists no opening hours on Google, so the Hours Closed / Week cell is blank"])


class HttpAnswers(HomeCase):
    def test_html_error_page_is_retried_not_a_crash(self):
        import urllib.request
        answers = [b"<html>Service busy</html>", b'{"ok": true}']

        class Resp:
            def __init__(self, raw):
                self.raw = raw

            def read(self):
                return self.raw

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        self.patch(urllib.request, "urlopen", lambda req, timeout=60: Resp(answers.pop(0)))
        self.patch(common.time, "sleep", lambda s: None)
        self.assertEqual(common.http_json("https://script.google.com/macros/s/x/exec", {"a": 1}), {"ok": True})

    def test_html_error_page_every_time_is_an_http_error(self):
        import urllib.request

        class Resp:
            def read(self):
                return b"<html>quota</html>"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        self.patch(urllib.request, "urlopen", lambda req, timeout=60: Resp())
        self.patch(common.time, "sleep", lambda s: None)
        with self.assertRaises(common.HttpError):
            common.http_json("https://script.google.com/macros/s/x/exec", {"a": 1})


class Csv(HomeCase):
    def test_append_keeps_plus_and_reads_keys_back(self):
        out = output.CsvOutput()
        out.append([row("Harbour Lane Bistro", "p1", "+441614960101", Country="GB")])
        out.append([row("Copper Pot Kitchen", "p2", "+441614960102")])
        keys = out.read_keys()
        self.assertEqual([k["place_id"] for k in keys], ["p1", "p2"])
        with open(out.path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], leadnorm.COLUMNS)
        self.assertEqual(rows[1][leadnorm.IDX["Phone (international)"]], "+441614960101")
        self.assertEqual(len(rows), 3)                                     # one header, never repeated

    def test_a_full_disk_leaves_no_half_row_and_says_so(self):
        out = output.CsvOutput()
        out.append([row("Harbour Lane Bistro", "p1", "+441614960101")])
        size = __import__("os").path.getsize(out.path)
        real = output.csv_safe
        calls = []

        def disk_full(v):
            calls.append(1)
            if len(calls) > 40:                            # partway through the second row
                raise OSError(28, "No space left on device")
            return real(v)
        self.patch(output, "csv_safe", disk_full)
        with self.assertRaises(output.OutputError):
            out.append([row("Copper Pot Kitchen", "p2", "+441614960102"), row("Third", "p3", "+441614960103")])
        self.assertEqual(__import__("os").path.getsize(out.path), size)
        self.assertEqual([k["place_id"] for k in out.read_keys()], ["p1"])

    def test_a_failed_first_write_leaves_no_headerless_file(self):
        out = output.CsvOutput()
        real, calls = output.csv_safe, []

        def disk_full(v):
            calls.append(1)
            if len(calls) > 5:
                raise OSError(28, "No space left on device")
            return real(v)
        self.patch(output, "csv_safe", disk_full)
        with self.assertRaises(output.OutputError):
            out.append([row("Harbour Lane Bistro", "p1", "+441614960101")])
        self.assertFalse(__import__("os").path.exists(out.path))
        self.patch(output, "csv_safe", real)
        out.append([row("Harbour Lane Bistro", "p1", "+441614960101")])
        self.assertEqual([k["place_id"] for k in out.read_keys()], ["p1"])     # header written: readable

    def test_a_cell_that_starts_like_a_formula_is_written_as_text(self):
        # Names, addresses and quotes come from strangers: "=HYPERLINK(...)" must never run in Excel or Sheets.
        out = output.CsvOutput()
        out.append([row("=HYPERLINK(\"http://bad.example\")", "p1", "+441614960101", Street="@SUM(A1)")])
        with open(out.path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[1][leadnorm.IDX["Business Name"]], "'=HYPERLINK(\"http://bad.example\")")
        self.assertEqual(rows[1][leadnorm.IDX["Street"]], "'@SUM(A1)")
        self.assertEqual(rows[1][leadnorm.IDX["Phone (international)"]], "+441614960101")      # a number: as is
        key = out.read_keys()[0]
        self.assertEqual((key["name"], key["street"]), ("=HYPERLINK(\"http://bad.example\")", "@SUM(A1)"))
        for cell in ("-2+3+cmd|' /C calc'!A0", "+ Plumbing", "\tx"):
            self.assertEqual(output.csv_safe(cell), "'" + cell)
        for cell in ("-2", "4.8", "+44 161-496 0101", "Joe's"):
            self.assertEqual(output.csv_safe(cell), cell)


    def test_a_file_open_in_excel_gives_a_plain_message(self):
        out = output.CsvOutput()
        out.append([row("Harbour Lane Bistro", "p1", "+441614960101")])

        def locked(*a, **kw):
            raise PermissionError(13, "Permission denied")
        output.open = locked                            # what Windows does while Excel has the file open
        self.addCleanup(delattr, output, "open")
        with self.assertRaises(output.OutputError) as ctx:
            out.append([row("Copper Pot Kitchen", "p2", "+441614960102")])
        self.assertIn("open in another program", str(ctx.exception))


class SurvivesPowerCuts(HomeCase):
    """Leads count as written only once their file is on the disk, and a failed save leaves the old file whole."""

    @staticmethod
    def row(name):
        return dict(leadnorm.empty_row(), **{"Business Name": name, "Place ID": name})

    def test_every_output_is_forced_to_disk_and_a_full_disk_leaves_it_as_it_was(self):
        for make in (output.CsvOutput, output.ExcelOutput):
            with self.subTest(make.label):
                out, forced, real = make(), [], common.to_disk
                self.patch(common, "to_disk", lambda fh, f=forced, r=real: (f.append(fh.name), r(fh)))
                out.append([self.row("first")])
                self.assertTrue(forced)

                def full(fh):
                    raise OSError(28, "No space left on device")
                self.patch(common, "to_disk", full)
                with self.assertRaises(output.OutputError) as caught:
                    out.append([self.row("second")])
                self.assertIn("could not be written", str(caught.exception))
                self.assertEqual([r["name"] for r in make().read_keys()], ["first"])
                self.assertFalse([f for f in os.listdir(os.path.dirname(out.path)) if ".saving" in f])
                self.patch(common, "to_disk", real)

    def test_control_characters_in_a_quote_do_not_stop_the_save(self):
        odd = "We saw a mouse" + chr(11) + "here" + chr(1) + chr(0xFFFE) + chr(0xFFFF)
        row = dict(self.row("a"), **{"Review Quote": odd})
        self.assertEqual(output.ExcelOutput().append([row])["appended"], 1)
        self.assertEqual([r["name"] for r in output.ExcelOutput()._read_file(output.ExcelOutput().path)], ["a"])

    def test_a_file_damaged_inside_is_a_plain_message(self):
        import zipfile
        out = output.ExcelOutput()
        out.append([self.row("a")])
        with zipfile.ZipFile(out.path) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        for keep in (-200, 1500, 900):                        # damaged at the end, in the first rows, in the header
            with zipfile.ZipFile(out.path, "w") as z:
                for n, data in parts.items():
                    z.writestr(n, data[:keep] + b"<<" if n.startswith("xl/worksheets/sheet") else data)
            with self.assertRaises(output.OutputError):
                output.ExcelOutput().read_keys()

    def test_a_scan_holding_the_new_copy_for_a_moment_is_waited_out(self):
        import builtins
        real, refused = open, []

        def held(path, mode="r", *a, **k):
            if mode == "r+b" and len(refused) < 2:
                refused.append(path)
                raise PermissionError(13, "in use")
            return real(path, mode, *a, **k)
        self.patch(common.time, "sleep", lambda seconds: None)
        self.patch(builtins, "open", held)
        self.assertEqual(output.ExcelOutput().append([self.row("a")])["appended"], 1)
        self.assertEqual(len(refused), 2)

    def test_the_rows_already_saved_are_reported_when_the_next_file_cannot_be_started(self):
        out = output.ExcelOutput()
        out.ROWS_PER_FILE = 2

        def no_room(path):
            raise output.OutputError("disk full")
        out.append([self.row("a")])
        self.patch(out, "_new_file", no_room)
        with self.assertRaises(output.OutputError) as caught:
            out.append([self.row(n) for n in "bcd"])
        self.assertEqual(caught.exception.appended, 1)
        self.assertEqual(len(out.read_keys()), 2)


class Excel(HomeCase):
    """A CSV shows wrongly in Excel on many PCs (output.py says how), so the default file is an Excel file."""

    def cells(self, path):
        from openpyxl import load_workbook
        wb = load_workbook(path)
        return wb, wb["Leads"]

    def test_text_stays_text_numbers_stay_numbers_and_nothing_runs_as_a_formula(self):
        out = output.ExcelOutput()
        out.append([row("Salon Eins", "p1", "+498999998001", **{"Postal Code": "01067", "Rating": 4.8,
                                                                "Review Quote": '=HYPERLINK("http://x","y")'})])
        out.append([row("Salon Zwei", "p2", "+498999998002", Reviews="651")])
        wb, ws = self.cells(out.path)
        self.assertEqual([c.value for c in ws[1]][:len(leadnorm.COLUMNS)], leadnorm.COLUMNS)
        self.assertIn("Read me", wb.sheetnames)                          # the template's explanations come along
        col = {name: i + 1 for i, name in enumerate(leadnorm.COLUMNS)}
        self.assertEqual(ws.cell(2, col["Phone (international)"]).value, "+498999998001")
        self.assertEqual(ws.cell(2, col["Phone (international)"]).data_type, "s")
        self.assertEqual(ws.cell(2, col["Postal Code"]).value, "01067")  # the leading 0 stays
        self.assertEqual(ws.cell(2, col["Rating"]).value, 4.8)
        self.assertEqual(ws.cell(2, col["Rating"]).data_type, "n")
        self.assertEqual(ws.cell(2, col["Review Quote"]).data_type, "s")  # text, not a formula
        self.assertEqual(ws.cell(3, col["Reviews"]).value, 651)          # a number that came as text
        self.assertEqual(ws.cell(3, col["Business Name"]).value, "Salon Zwei")   # row 3, not after row 1,001
        self.assertEqual([k["place_id"] for k in out.read_keys()], ["p1", "p2"])

    def test_a_file_open_in_excel_is_left_as_it_was(self):
        out = output.ExcelOutput()
        out.append([row("Salon Eins", "p1", "+498999998001")])
        before = open(out.path, "rb").read()

        self.patch(common.time, "sleep", lambda s: None)              # replace_file waits between tries
        def locked(src, dst):
            raise PermissionError(13, "Permission denied")
        self.patch(output.os, "replace", locked)
        with self.assertRaises(output.OutputError) as ctx:
            out.append([row("Salon Zwei", "p2", "+498999998002")])
        self.assertIn("open in another program", str(ctx.exception))
        self.assertEqual(open(out.path, "rb").read(), before)
        self.assertFalse(os.path.exists(out.path + ".saving.xlsx"))

    def test_a_full_file_continues_in_a_numbered_file_and_unchanged_files_are_not_read_again(self):
        self.patch(output.ExcelOutput, "ROWS_PER_FILE", 3)
        out = output.ExcelOutput()
        res = out.append([row("Shop %d" % i, "p%d" % i, "+4416149601%02d" % i) for i in range(7)])
        self.assertEqual([os.path.basename(f) for f in res["files"]], ["leads.xlsx", "leads-2.xlsx", "leads-3.xlsx"])
        reads = []
        real = output.ExcelOutput._read_file
        self.patch(output.ExcelOutput, "_read_file", lambda self_, p: reads.append(p) or real(self_, p))
        self.assertEqual([k["place_id"] for k in out.read_keys()], ["p%d" % i for i in range(7)])
        self.assertEqual(reads, [])                       # every file's keys were saved when it was written
        out.append([row("Shop 7", "p7", "+441614960107")])
        self.assertEqual(len(output.ExcelOutput(out.numbered(3)).read_keys()), 2)
        wb = __import__("openpyxl").load_workbook(out.numbered(1))   # a change by hand is noticed
        wb["Leads"].cell(4, 1).value = "Renamed by hand"
        wb.save(out.numbered(1))
        self.assertEqual(out.read_keys()[2]["name"], "Renamed by hand")
        self.assertEqual(reads, [out.numbered(1)])

    def test_a_changed_header_is_refused(self):
        out = output.ExcelOutput()
        out.append([row("Salon Eins", "p1", "+498999998001")])
        wb, ws = self.cells(out.path)
        ws.cell(1, 2).value = "My own column"
        wb.save(out.path)
        with self.assertRaises(output.OutputError):
            out.read_keys()
        os.replace(out.path, out.path + ".moved.xlsx")       # the refused file was closed again (Windows check)


class Sheet(HomeCase):
    def fake_script(self, store, corrupt=False):
        def http(url, body=None, headers=None, timeout=60, retries=3, method=None):
            if body["token"] != "t0ken":
                return {"ok": False, "error": "wrong token"}
            if body["action"] == "keys":
                return {"ok": True, "keys": [[r[-1], r[3], r[0], r[6]] for r in store]}
            if body["action"] == "append":
                assert len(body["batch"]) == 32               # every append carries a batch id
                first = len(store) + 2
                for r in body["rows"]:
                    store.append([str(v) for v in r])
                if corrupt:
                    store[-1][2] = "shifted"
                return {"ok": True, "appended": len(body["rows"]), "first_row": first, "last_row": len(store) + 1}
            if body["action"] == "readback":
                return {"ok": True, "rows": store[body["first_row"] - 2: body["last_row"] - 1]}
            return {"ok": True, "header_ok": True, "rows": len(store)}
        return http

    def test_a_write_that_fails_halfway_says_how_many_rows_went_in(self):
        store = []
        ok = self.fake_script(store)
        sent = []

        def http(url, body=None, **kw):
            if body["action"] == "append":
                sent.append(1)
                if len(sent) == 3:
                    return {"ok": False, "error": "Service invoked too many times"}
            return ok(url, body, **kw)
        self.patch(common, "http_json", http)
        sh = output.SheetOutput("https://script.google.com/macros/s/x/exec", "t0ken")
        sh.CHUNK = 2
        with self.assertRaises(output.OutputError) as caught:
            sh.append([row("Shop %d" % i, "p%d" % i, "+4416149601%02d" % i) for i in range(6)])
        self.assertEqual(caught.exception.appended, 4)
        self.assertEqual(len(store), 4)

    def test_rows_written_before_a_failed_check_are_counted(self):
        store = []
        ok = self.fake_script(store)

        def http(url, body=None, **kw):
            if body["action"] == "readback" and len(store) > 2:
                return {"ok": False, "error": "Service invoked too many times"}
            return ok(url, body, **kw)
        self.patch(common, "http_json", http)
        sh = output.SheetOutput("https://script.google.com/macros/s/x/exec", "t0ken")
        sh.CHUNK = 2
        with self.assertRaises(output.OutputError) as caught:
            sh.append([row("Shop %d" % i, "p%d" % i, "+4416149601%02d" % i) for i in range(6)])
        self.assertEqual(caught.exception.appended, len(store))   # 4: the second chunk is in, its check failed

    def test_append_reads_back_and_spots_a_changed_cell(self):
        store = []
        self.patch(common, "http_json", self.fake_script(store))
        sh = output.SheetOutput("https://script.google.com/macros/s/x/exec", "t0ken")
        res = sh.append([row("Harbour Lane Bistro", "p1", "+441614960101")])
        self.assertTrue(res["readback_ok"])
        self.assertEqual(sh.read_keys()[0]["place_id"], "p1")
        self.patch(common, "http_json", self.fake_script(store, corrupt=True))
        res = sh.append([row("Copper Pot Kitchen", "p2", "+441614960102")])
        self.assertFalse(res["readback_ok"])

    def test_a_big_run_goes_to_the_sheet_in_chunks(self):
        store, calls = [], []
        script = self.fake_script(store)

        def counting(url, body=None, **k):
            calls.append(body["action"])
            return script(url, body, **k)
        self.patch(common, "http_json", counting)
        sh = output.SheetOutput("https://script.google.com/macros/s/x/exec", "t0ken")
        res = sh.append([row("Shop %d" % i, "p%d" % i, "+4416149%05d" % i) for i in range(1201)])
        self.assertEqual(res["appended"], 1201)
        self.assertTrue(res["readback_ok"])
        self.assertEqual(calls.count("append"), 3)                    # 500 + 500 + 201
        self.assertEqual(len(store), 1201)

    def test_keys_are_read_page_by_page(self):
        store = [["r%d" % i] + [""] * 26 for i in range(5)]

        def http(url, body=None, **k):
            if body["action"] == "keys":
                part = store[body["offset"]:body["offset"] + body["limit"]]
                return {"ok": True, "total": len(store), "keys": [[r[0], "", "", ""] for r in part]}
            return {"ok": True}
        self.patch(common, "http_json", http)
        sh = output.SheetOutput("https://script.google.com/macros/s/x/exec", "t0ken")
        self.patch(sh, "KEYS_PAGE", 2)
        self.assertEqual([k["place_id"] for k in sh.read_keys()], ["r0", "r1", "r2", "r3", "r4"])

    def test_a_comma_decimal_sheet_is_not_a_changed_row(self):
        # A sheet in a German, French or Spanish locale shows 4.8 as "4,8".
        self.assertTrue(output._same_number("4.8", "4,8"))
        self.assertFalse(output._same_number("4.8", "4,9"))

    def test_wrong_token_is_a_clear_error(self):
        self.patch(common, "http_json", self.fake_script([]))
        with self.assertRaises(output.OutputError):
            output.SheetOutput("https://script.google.com/macros/s/x/exec", "nope").ping()


if __name__ == "__main__":
    unittest.main()
