import unittest
from decimal import Decimal
import isolated_checks as ic


def _doc(ev, **kw):
    d = {"schema": "console-receipt/v1", "task_id": "t1", "seat": "s1",
         "result": "pass", "evidence": ev}
    d.update(kw)
    return d
class TestIsolatedChecks(unittest.TestCase):
    def test_alarm_freshness_same_fresh_region(self):
        for a in (0, 1, 899):
            self.assertEqual((ic.classify_alarm_age(a)["level"], ic.freshness(a)), ("fresh", "fresh"))
    def test_boundaries_900_3600_contrast(self):
        cases = [(899, "fresh", "fresh"), (900, "warn", "fresh"), (901, "warn", "stale"),
                 (3599, "warn", "stale"), (3600, "critical", "stale"), (3601, "critical", "expired")]
        for age, alarm, fresh in cases:
            self.assertEqual((ic.classify_alarm_age(age)["level"], ic.freshness(age)), (alarm, fresh))
    def test_custom_thresholds_and_decimal(self):
        self.assertEqual((ic.classify_alarm_age(50, 60, 120)["level"], ic.freshness(50, 60, 120)), ("fresh", "fresh"))
        self.assertEqual((ic.classify_alarm_age(120, 60, 120)["level"], ic.freshness(120, 60, 120)), ("critical", "stale"))
        self.assertEqual((ic.classify_alarm_age(Decimal("900"))["level"], ic.freshness(Decimal("900"))), ("warn", "fresh"))
    def test_alarm_bool_nan_unknown(self):
        for bad in (True, False, float("nan"), float("inf"), -1, "10"):
            self.assertEqual(ic.classify_alarm_age(bad)["level"], "unknown")
    def test_freshness_bool_nan_unknown(self):
        for bad in (True, False, float("nan"), float("inf"), -1, "10"):
            self.assertEqual(ic.freshness(bad), "unknown")
    def test_threshold_validation_bool_nan(self):
        for fn in (ic.classify_alarm_age, ic.freshness):
            for args in ((10, True, 3600), (10, 900, float("nan")), (10, 3600, 900)):
                self.assertRaises(ValueError, fn, *args)
    def test_receipt_good_evidence_matches_path_check(self):
        for p in ("evidence/run.json", "logs/a/b.txt", "x"):
            self.assertEqual(ic.check_evidence_path(p), [])
            self.assertEqual(ic.check_receipt(_doc(p), "t1", "s1"), [])
    def test_receipt_bad_path_both_reject(self):
        for p in ("/abs/a.txt", "~/home.txt", "a/../b", "a//b", "C:/x", " a\\b"):
            self.assertNotEqual(ic.check_evidence_path(p), [])
            self.assertIn("bad_evidence", ic.check_receipt(_doc(p), "t1", "s1"))
    def test_receipt_mismatches_and_path_edges(self):
        d = _doc("a.txt")
        self.assertEqual(set(ic.check_receipt(d, "t2", "s1")), {"task_mismatch"})
        self.assertEqual(set(ic.check_receipt(d, "t1", "s2")), {"seat_mismatch"})
        self.assertEqual(ic.check_receipt(d, "t1", "s1"), [])
        self.assertEqual(ic.check_receipt([], "t1", "s1"), ["not_dict"])
        self.assertIn("bad_schema", ic.check_receipt(_doc("a.txt", schema="x"), "t1", "s1"))
        self.assertIn("bad_result", ic.check_receipt(_doc("a.txt", result="ok"), "t1", "s1"))
        self.assertEqual(ic.check_evidence_path(None), ["not_str"])
        self.assertIn("empty", ic.check_evidence_path("   "))
        self.assertIn("nul", ic.check_evidence_path("a\x00b"))
    def test_reserve_gap_and_blocking(self):
        r = ic.reserve_status(1, 4, 1, 4)
        r2 = ic.reserve_status(4, 4, 0, 4)
        r3 = ic.reserve_status(2, 2, 0, 4)
        self.assertEqual((r["gap"], r["reserve_needed"], r["reserve_blocked"]), (2, True, True))
        self.assertEqual((r2["gap"], r2["reserve_needed"], r2["reserve_blocked"]), (0, False, False))
        self.assertEqual((r3["gap"], r3["reserve_blocked"]), (2, False))
    def test_reserve_invalid_bool_rejected(self):
        for args in ((True, 4, 0), (1, False, 0), (1, 4, -1), (1, 4, True)):
            self.assertRaises(ValueError, ic.reserve_status, *args)
        self.assertEqual(ic.reserve_status(0, 0, 5, 4)["gap"], 0)
        self.assertEqual(ic.reserve_status(0, 0, 0, 0)["gap"], 0)
    def test_backlog_ranking_consistency(self):
        items = [{"status": "完成"}, {"status": "阻塞"}, {"status": "待审"}, {"status": "封驳返工"}]
        scores = [ic.score_backlog_item(i, 1000)["score"] for i in items]
        self.assertEqual(scores, sorted(scores))
        self.assertEqual(scores, [0, 10, 30, 40])
        self.assertEqual(ic.score_backlog_item({"status": "完成"}, Decimal("5"))["score"], 0)
    def test_backlog_patrol_and_blocked_boosts(self):
        now = 1000
        base = ic.score_backlog_item({"status": "待审"}, now)
        overdue = ic.score_backlog_item({"status": "待审", "patrol_ts": 999}, now)
        soon = ic.score_backlog_item({"status": "待审", "patrol_ts": 1000 + 86400}, now)
        blocked = ic.score_backlog_item({"status": "待审", "blocked": True}, now)
        self.assertEqual(base, {"score": 30, "reasons": ["status_pending_review"]})
        self.assertEqual((overdue["score"], soon["score"], blocked["score"]), (55, 40, 35))
        self.assertIn("patrol_overdue", overdue["reasons"])
        self.assertGreater(overdue["score"], soon["score"])
    def test_backlog_bool_and_nan_rejected(self):
        bad = [({"status": "待审"}, True), ({"status": "待审"}, float("nan")),
               ({"status": "待审", "blocked": 1}, 1000),
               ({"status": "待审", "patrol_ts": Decimal("NaN")}, 1000),
               ({"status": "unknown"}, 1000)]
        for item, ts in bad:
            self.assertRaises(ValueError, ic.score_backlog_item, item, ts)

if __name__ == "__main__":
    unittest.main()
