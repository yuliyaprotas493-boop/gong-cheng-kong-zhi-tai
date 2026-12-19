import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from glm_queue_reserve import assess_from_counts, assess_queue


class TestAssessFromCounts(unittest.TestCase):
    VALID = [
        (1, False, 0, 0, True),
        (0, False, 0, 0, False),
        (1, True, 0, 0, False),
        (1, False, 1, 0, False),
        (1, False, 0, 1, False),
        (3, False, 0, 0, True),
    ]

    def test_fixed_cases(self):
        for unfinished, only_unknown, ledger, running, expected in self.VALID:
            with self.subTest(unfinished=unfinished, only_unknown=only_unknown,
                              ledger=ledger, running=running):
                res = assess_from_counts(unfinished, only_unknown, ledger, running)
                self.assertIs(res["reserve_needed"], expected)
                self.assertEqual(res["action"],
                                 "generate_reserve" if expected else "none")

    def test_full_truth_table(self):
        for unfinished in (0, 1, 2):
            for only_unknown in (False, True):
                for ledger in (0, 1):
                    for running in (0, 2):
                        expected = (unfinished > 0 and not only_unknown
                                    and ledger == 0 and running == 0)
                        with self.subTest(unfinished=unfinished,
                                          only_unknown=only_unknown,
                                          ledger=ledger, running=running):
                            res = assess_from_counts(unfinished, only_unknown,
                                                     ledger, running)
                            self.assertIs(res["reserve_needed"], expected)
                            self.assertEqual(res["action"],
                                             "generate_reserve" if expected
                                             else "none")

    def test_invalid_counts(self):
        for bad in (-1, True, 1.0, "1", None):
            with self.subTest(bad=bad):
                for args in ((bad, False, 0, 0),
                             (1, False, bad, 0),
                             (1, False, 0, bad)):
                    with self.assertRaises(ValueError):
                        assess_from_counts(*args)

    def test_invalid_only_unknown(self):
        for bad in (1, "yes"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    assess_from_counts(1, bad, 0, 0)


class TestDispatchableBasis(unittest.TestCase):
    """改法3：reserve 以可派数为准；旧签名无可派数时明标名义口径。"""

    def test_all_blocked_pending_needs_reserve(self):
        # 名义待派 4 条全被挡（可派 0）+ 无在跑 → 需要储备、全被挡
        res = assess_from_counts(11, False, 4, 0,
                                 dispatchable_pool_count=0,
                                 nominal_pool_count=4)
        self.assertTrue(res["reserve_needed"])
        self.assertTrue(res["reserve_blocked"])
        self.assertEqual(res["dispatchable_pool_count"], 0)
        self.assertEqual(res["reserve_basis"], "dispatchable")

    def test_dispatchable_pending_no_reserve(self):
        res = assess_from_counts(3, False, 2, 0,
                                 dispatchable_pool_count=2,
                                 nominal_pool_count=2)
        self.assertFalse(res["reserve_needed"])
        self.assertFalse(res["reserve_blocked"])

    def test_blocked_but_running_not_needed_yet_blocked(self):
        res = assess_from_counts(3, False, 2, 4,
                                 dispatchable_pool_count=0,
                                 nominal_pool_count=2)
        self.assertFalse(res["reserve_needed"])
        self.assertTrue(res["reserve_blocked"])

    def test_only_unknown_not_blocked(self):
        res = assess_from_counts(1, True, 1, 0,
                                 dispatchable_pool_count=0,
                                 nominal_pool_count=1)
        self.assertFalse(res["reserve_needed"])
        self.assertFalse(res["reserve_blocked"])

    def test_legacy_nominal_basis_marked(self):
        # 向后兼容：不传可派数仍按名义待派判，且明标名义口径
        res = assess_from_counts(3, False, 4, 0)
        self.assertFalse(res["reserve_needed"])
        self.assertFalse(res["reserve_blocked"])
        self.assertIsNone(res["dispatchable_pool_count"])
        self.assertEqual(res["reserve_basis"], "nominal_pending")

    def test_invalid_dispatchable_raises(self):
        for bad in (-1, True, 1.0, "0"):
            with self.assertRaises(ValueError):
                assess_from_counts(1, False, 1, 0,
                                   dispatchable_pool_count=bad)


class TestAssessQueue(unittest.TestCase):
    def test_basic(self):
        result = assess_queue(False, 0, 0, 5, 5)
        self.assertTrue(result["reserve_needed"])
        self.assertEqual(result["action"], "generate_reserve")
        result = assess_queue(True, 0, 0, 0, 0)
        self.assertFalse(result["reserve_needed"])
        self.assertEqual(result["action"], "none")
        result = assess_queue(False, 1, 0, 0, 0)
        self.assertFalse(result["reserve_needed"])
        self.assertEqual(result["action"], "none")

    def test_negative_raises(self):
        with self.assertRaises(ValueError):
            assess_queue(False, -1, 0, 0, 0)


if __name__ == "__main__":
    unittest.main()
