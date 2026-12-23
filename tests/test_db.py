"""The database (leadvark/db.py): verdicts are not checked twice, and a new branch found mid-sweep turns a waiting
candidate into a chain."""
import copy
import os

from helpers import REAL_SAVED, SETTINGS, HomeCase, TODAY, places_fixture

from leadvark import common, db, filters, known, settings as settings_mod, sweep


def stored(rec):
    db.put_places([(rec, filters.store_keys(rec))])


class OlderDatabase(HomeCase):
    def test_a_database_from_before_the_shared_site_columns_is_filled_once(self):
        import json
        import sqlite3
        from leadvark import website
        path = db.path()
        __import__("os").makedirs(__import__("os").path.dirname(path), exist_ok=True)
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE places (place_id TEXT PRIMARY KEY, category_key TEXT NOT NULL DEFAULT '',"
                    " name TEXT NOT NULL DEFAULT '', website TEXT NOT NULL DEFAULT '', chain_name TEXT NOT NULL"
                    " DEFAULT '', site_key TEXT NOT NULL DEFAULT '', verdict TEXT, verdict_rules TEXT NOT NULL"
                    " DEFAULT '', rec TEXT NOT NULL)")
        for i in range(3):                       # a portal that three unrelated businesses list
            rec = {"place_id": "old%d" % i, "name": ("Rosa Tavern", "Blue Kebab", "Lucky Noodle")[i],
                   "website": "https://portal.example/shop%d/" % i}
            old.execute("INSERT INTO places (place_id, name, website, rec) VALUES (?,?,?,?)",
                        (rec["place_id"], rec["name"], rec["website"], json.dumps(rec)))
        old.commit()
        old.close()
        self.assertTrue(db.needs_backfill())
        sweep.backfill_store_keys()
        self.assertFalse(db.needs_backfill())
        self.assertEqual(db.shared_domains(3), [("portal.example", 3)])
        self.assertEqual(db.name_word_counts(["tavern"]), {"tavern": 1})
        self.assertEqual(website.learn_shared_sites_from_store(), {"portal.example": "directory"})
        db.connect().execute("PRAGMA user_version = 1")          # a fill cut off halfway runs again in full
        sweep.backfill_store_keys()
        self.assertEqual(db.name_word_counts(["tavern"]), {"tavern": 1})        # not counted twice


class Database(HomeCase):
    def records(self):
        cat = {"label": "Restaurant", "included_type": "restaurant"}
        return [sweep.to_record(p, sweep.make_sq(53.4, -2.3, 0.1), cat, TODAY) for p in places_fixture()]

    def test_a_stored_verdict_is_not_checked_again_until_the_rules_change(self):
        s = self.settings()
        recs = self.records()
        for r in recs:
            r["category_key"] = sweep.category_key(s["categories"][0])
            stored(r)
        calls = []
        real = filters.verdict
        self.patch(filters, "verdict", lambda *a, **k: calls.append(a[0]["place_id"]) or real(*a, **k))
        first = sweep.candidates_now(s, known.Known())
        self.assertEqual(len(calls), len(recs))
        calls.clear()
        sweep.candidates_now(s, known.Known())
        self.assertEqual(sorted(calls), sorted(r["place_id"] for r in first))     # only the candidates again
        calls.clear()
        sweep.candidates_now(self.settings(leads__min_reviews=1), known.Known())
        self.assertEqual(len(calls), len(recs))                                  # new rules: all of them again

    def test_the_rules_check_reads_the_store_a_page_at_a_time(self):
        s = self.settings()
        for r in self.records():
            r["category_key"] = sweep.category_key(s["categories"][0])
            stored(r)
        wanted = [sweep.category_key(s["categories"][0])]
        gen = db.ids_to_check(wanted, "rules-a", size=2)
        self.assertFalse(isinstance(gen, list))                                   # never one big list
        first_two = [next(gen), next(gen)]
        db.set_verdicts([(pid, "too few reviews") for pid in first_two], "rules-a")   # written between pages
        rest = list(gen)
        everything = first_two + rest
        self.assertEqual(len(everything), len(set(everything)))                   # none read twice
        self.assertEqual(len(everything), len(self.records()))                    # none skipped
        self.assertFalse(set(first_two) & set(db.ids_to_check(wanted, "rules-a")))  # checked ones stay checked

    def test_forget_lets_a_place_be_checked_again(self):
        r = self.records()[0]
        stored(r)
        known.mark([r], "rejected", "held back for bad data")
        self.assertIn("skipped", known.Known().match(r["place_id"]))
        self.assertTrue(known.forget(r["place_id"]))
        self.assertEqual(known.Known().match(r["place_id"]), "")
        self.assertFalse(known.forget(r["place_id"]))

    def test_output_rows_are_known_by_phone_and_by_name_and_street(self):
        k = known.Known()
        k.add_many("already in your sheet", [{"place_id": "", "phone": "+441614960101", "name": "", "street": ""},
                                             {"place_id": "", "phone": "", "name": "Copper Pot", "street": "2 Mill St"}])
        self.assertEqual(k.match(phone="+44 161 496 0101"), "already in your sheet")
        self.assertEqual(k.match(name="Copper Pot", street="2 Mill St"), "already in your sheet")
        self.assertEqual(k.match(name="Copper Pot", street="9 Other Rd"), "")
        self.assertEqual(known.Known().match(phone="+44 161 496 0101"), "")       # each run reads the output again


class SavedForReal(HomeCase):
    """The other tests skip the wait for the disk (helpers.py); Leadvark itself never may: a square that is paid for and a
    lead that is written must survive a power cut."""

    def test_leadvark_waits_until_a_save_is_on_the_disk(self):
        self.assertEqual(REAL_SAVED, "FULL")
        self.patch(db, "SAVED", REAL_SAVED)
        self.assertEqual(db.connect().execute("PRAGMA synchronous").fetchone()[0], 2)          # 2 = FULL
        forced = []
        self.patch(os, "fsync", forced.append)
        common.save_json(os.path.join(self.home, "some.json"), {"a": 1})
        self.assertEqual(len(forced), 1)


class ChainFoundMidSweep(HomeCase):
    def test_a_new_branch_turns_a_waiting_candidate_into_a_chain(self):
        from leadvark import places
        raw = copy.deepcopy(SETTINGS)
        raw["leads"]["chain_min_places"] = 2
        s = settings_mod.load(raw)
        ck = sweep.category_key(s["categories"][0])
        branch = dict(places_fixture()[0])

        def search(key, box, cat, settings, mask_name=None, max_pages=3):
            p = dict(branch, id="ChIJbranch%s" % sweep.sq_id(box))
            return [p], 1
        self.patch(places, "search_box", search)
        first = sweep.to_record(branch, sweep.make_sq(53.4, -2.3, 0.1), s["categories"][0], TODAY)
        first["category_key"] = ck
        stored(first)
        report = {}
        got = sweep.discover(s, "k", known.Known(), 5, report, max_requests=1)
        self.assertNotIn(first["place_id"], {r["place_id"] for r in got})
        self.assertGreaterEqual(report["not_candidates_by_reason"].get("chain", 0), 1)
