import unittest
from isolated_checks import health_summary, receipt_verdict, queue_plan

def _doc(**o): return {**{"schema": "console-receipt/v1", "task_id": "t1", "seat": "s1", "result": "pass", "evidence": "reports/ok.txt"}, **o}
def _item(s="待审", **o): return {**{"status": s}, **o}

class HealthSummaryTest(unittest.TestCase):
    def test_ok(self): self.assertEqual(health_summary(0, 0), {"alarm": "fresh", "quota": "fresh", "overall": "ok"})
    def test_boundaries(self):
        cases = [((899, 900), "fresh", "fresh", "ok"), ((900, 901), "warn", "stale", "warn"), ((3599, 3600), "warn", "stale", "warn"), ((3600, 3601), "critical", "expired", "critical")]
        for (a, q), al, qu, ov in cases:
            self.assertEqual(health_summary(a, q), {"alarm": al, "quota": qu, "overall": ov}, (a, q))
    def test_unknown_is_warn(self):
        exp = {"alarm": "unknown", "quota": "unknown", "overall": "warn"}
        for a, q in [(None, None), (-1, -0.1), (True, False), (float("nan"), float("inf")), ("x", "")]:
            self.assertEqual(health_summary(a, q), exp, (a, q))
    def test_mixed_severity(self):
        self.assertEqual(health_summary(0, 5000)["overall"], "critical")
        self.assertEqual(health_summary(4000, 0)["overall"], "critical")
        self.assertEqual(health_summary(None, 0), {"alarm": "unknown", "quota": "fresh", "overall": "warn"})


class ReceiptVerdictTest(unittest.TestCase):
    def test_valid(self): self.assertEqual(receipt_verdict(_doc(), "t1", "s1"), {"ok": True, "errors": []})
    def test_empty_doc_errors_order(self):
        self.assertEqual(receipt_verdict({}, "t1", "s1"), {"ok": False, "errors": ["bad_schema", "task_mismatch", "seat_mismatch", "bad_result", "bad_evidence"]})
    def test_mismatch_and_bad_result(self):
        got = receipt_verdict(_doc(task_id="t2", seat="s2", result="maybe"), "t1", "s1")
        self.assertEqual(got, {"ok": False, "errors": ["task_mismatch", "seat_mismatch", "bad_result"]})
    def test_non_dict_doc(self):
        for doc in (None, [], "x"):
            self.assertEqual(receipt_verdict(doc, "t1", "s1"), {"ok": False, "errors": ["not_dict"]}, doc)
    def test_path_errors_merged_ordered_unique(self):
        got = receipt_verdict(_doc(evidence="/../a\\b"), "t1", "s1")
        self.assertEqual(got, {"ok": False, "errors": ["bad_evidence", "path:absolute", "path:backslash", "path:parent", "path:dot_segment"]})
    def test_path_variants(self):
        cases = [("~/x", ["bad_evidence", "path:home"]), ("C:\\x", ["bad_evidence", "path:backslash", "path:drive"]), ("a\x00b", ["bad_evidence", "path:nul"]), ("a//b", ["bad_evidence", "path:dot_segment"]), ("", ["bad_evidence", "path:empty", "path:dot_segment"])]
        for ev, exp in cases:
            self.assertEqual(receipt_verdict(_doc(evidence=ev), "t1", "s1"), {"ok": False, "errors": exp}, ev)
    def test_non_str_evidence_and_only_receipt_error(self):
        self.assertEqual(receipt_verdict(_doc(evidence=123), "t1", "s1"), {"ok": False, "errors": ["bad_evidence"]})
        self.assertEqual(receipt_verdict(_doc(seat="s2"), "t1", "s1"), {"ok": False, "errors": ["seat_mismatch"]})


class QueuePlanTest(unittest.TestCase):
    def test_ranked_desc_and_reserve(self):
        got = queue_plan(1, 2, 1, [_item("阻塞"), _item("待审", id=1), _item("封驳返工", id=2), _item("完成", id=3)], 1000)
        self.assertEqual([(r["score"], r["reasons"]) for r in got["ranked"]], [(40, ["status_rework"]), (30, ["status_pending_review"]), (10, ["status_blocked"]), (0, ["done"])])
        self.assertEqual((got["need"], got["reserve"]["reserve_needed"], got["reserve"]["reserve_blocked"]), (2, True, True))
    def test_stable_equal_scores(self):
        got = queue_plan(4, 4, 0, [_item("待审", id=i) for i in range(5)], 1000)
        self.assertEqual([r["item"]["id"] for r in got["ranked"]], [0, 1, 2, 3, 4])
    def test_patrol_and_blocked_bonus(self):
        items = [_item("待审", patrol_ts=999), _item("待审", patrol_ts=1000), _item("待审", patrol_ts=87400), _item("待审", patrol_ts=87401), _item("阻塞", blocked=True)]
        got = queue_plan(4, 4, 0, items, 1000)
        rows = {r["item"].get("patrol_ts"): (r["score"], r["reasons"]) for r in got["ranked"]}
        self.assertEqual(rows[999], (55, ["status_pending_review", "patrol_overdue"]))
        self.assertEqual(rows[1000], (40, ["status_pending_review", "patrol_soon"]))
        self.assertEqual(rows[87400], (40, ["status_pending_review", "patrol_soon"]))
        self.assertEqual(rows[87401], (30, ["status_pending_review"]))
        self.assertEqual(rows[None], (15, ["status_blocked", "blocked"]))
        self.assertEqual((got["need"], got["reserve"]["reserve_blocked"]), (0, False))
    def test_target_and_empty_items(self):
        got = queue_plan(2, 3, 1, [], 1000, target=6)
        self.assertEqual((got["ranked"], got["need"], got["reserve"]["reserve_blocked"]), ([], 3, True))
        got = queue_plan(0, 5, 4, [], 1000)
        self.assertEqual((got["need"], got["reserve"]["reserve_needed"], got["reserve"]["reserve_blocked"]), (0, False, False))
    def test_items_must_be_list(self):
        for bad in (None, (), {}, "abc", 3):
            with self.assertRaises(ValueError, msg=repr(bad)): queue_plan(1, 1, 1, bad, 1000)
    def test_bad_item_fields_raise(self):
        for items in ([["x"]], [_item("bad")], [_item(blocked=1)], [_item(patrol_ts="x")]):
            with self.assertRaises(ValueError, msg=repr(items)): queue_plan(1, 1, 1, items, 1000)
    def test_bad_now_and_counts_raise(self):
        for now in (True, float("inf"), float("nan"), "1000", None):
            with self.assertRaises(ValueError, msg=repr(now)): queue_plan(1, 1, 1, [_item("完成")], now)
        for args in ((-1, 1, 1), (1, True, 1), (1, 1, 1.5), (1, 1, -2)):
            with self.assertRaises(ValueError, msg=repr(args)): queue_plan(*args, [], 1000)
        with self.assertRaises(ValueError): queue_plan(1, 1, 1, [], 1000, target=-1)
