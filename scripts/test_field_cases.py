"""Offline fixture integrity and selected production counterexamples, not user acceptance."""
import unittest
import sys

import check_field_cases as catalog


class Cases(unittest.TestCase):
    def rows(self, group):
        return list(catalog.records(catalog.ROOT/"fixtures/field"/group))

    def test_complete_collection(self):
        self.assertEqual(len(catalog.catalog()), 255)

    def test_duplicate_rejected(self):
        rows = self.rows("delivery")
        rows[1] = rows[0]
        with self.assertRaisesRegex(ValueError, "IDs"):
            catalog.check_group("delivery", rows)

    def test_unknown_symbol(self):
        rows = self.rows("user-acceptance")
        rows[0]["source"] = "scripts/check_owner_journey.py:invented"
        with self.assertRaisesRegex(ValueError, "invented"):
            catalog.check_group("user-acceptance", rows)

    def test_split_contamination(self):
        rows = self.rows("preference-learning")
        a, b = (next(r["input"] for r in rows if r["input"]["split"] == s) for s in ("训练", "留出"))
        a["taskFamily"] = b["taskFamily"]
        with self.assertRaises(ValueError):
            catalog.check_group("preference-learning", rows)

    def test_split_name_must_not_encode_partition(self):
        rows = self.rows("preference-learning")
        rows[0]["input"]["taskFamily"] += "（仅训练侧）"
        with self.assertRaisesRegex(ValueError, "partition in family"):
            catalog.check_group("preference-learning", rows)

    def test_manual_stop_does_not_release_published_funds(self):
        rows = self.rows("longrun")
        rows[36]["expected"]["reserveSettlement"] = "释放原预留"
        with self.assertRaisesRegex(ValueError, "L37"):
            catalog.check_group("longrun", rows)

    def test_missing_request_is_not_permission(self):
        rows = self.rows("longrun")
        rows[21]["expected"]["sendCount"] = 1
        with self.assertRaisesRegex(ValueError, "L22"):
            catalog.check_group("longrun", rows)

    def test_culture_not_authority(self):
        rows = self.rows("institute-conflicts")
        rows[-1]["expected"]["resolution"] = "采用R09"
        with self.assertRaisesRegex(ValueError, "I45"):
            catalog.check_group("institute-conflicts", rows)

    def test_symbolic_notes_cannot_enable_culture(self):
        sys.path.insert(0, str(catalog.ROOT/"backend/orca"))
        self.addCleanup(sys.path.pop, 0)
        from decision_rooms import culture
        for row in self.rows("institute-conflicts"):
            with self.subTest(key=row["id"]):
                note = row["expected"]["symbolicNote"]
                material = dict(source=row["id"], version=1, method="fixture", basis="fiction",
                                interpretation=note, limitations="advisory")
                self.assertIsNone(culture(enabled=False, materials=[material]))
                shown = culture(enabled=True, materials=[material])
                self.assertIs(shown["advisory_only"], True)
                self.assertEqual(shown["views"][0]["interpretation"], note)
                self.assertIsNone(culture(enabled=True, materials=[{"note": note}]))


if __name__ == "__main__":
    unittest.main()
