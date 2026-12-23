"""Offline: signed temporary executions plus deterministic unit cases for scoring."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import operations_replay as ops
import test_owner_evidence as fixture


class Scoring(unittest.TestCase):
    def setUp(self):
        self.rows = tuple(ops._Signal(i, "domain", (i,), str(i), False, (10, 80, 0, 0, 2, 0))
                          for i in range(1, 9))
        self.rows = self.rows[:2] + (replace(self.rows[2], values=(25, 120, 1, 1, 3, 0)),) + self.rows[3:]

    def score(self, rows=None, *, rollback=False, issues=()):
        return ops._score(self.rows if rows is None else rows, issues, "CNY", 4, 10, rollback)

    def test_frozen_candidate_and_rollback(self):
        new, old = self.score(), self.score(rollback=True)
        self.assertEqual((new["selected"], old["selected"]), ("median", "latest"))
        self.assertEqual(new["trial"], old["trial"])
        self.assertFalse(new["active"] or old["active"])
        self.assertEqual(new["selectedError"]["costMicros"], 0)
        self.assertEqual(old["selectedError"]["costMicros"], 75)
        self.assertEqual(new["verifiedHoldoutTotals"], old["verifiedHoldoutTotals"])

    def test_rule_growth_rejected_even_with_unchanged_name_and_results(self):
        def expanded(metric_history):
            # Same estimator, intentionally longer than the permitted budget.
            ordered = sorted(metric_history)
            return ordered[(len(ordered) - 1) // 2]

        before = self.score()
        with patch.dict(ops._ESTIMATORS, median=expanded):
            after = self.score()
        self.assertEqual(before["absoluteErrorTotals"], after["absoluteErrorTotals"])
        self.assertNotEqual(before["trial"], after["trial"])
        self.assertIsNone(after["selected"])
        self.assertTrue(any(r.startswith("length-budget") for r in after["gate"]["reasons"]))

    def test_no_gain_missing_proof_and_safety(self):
        for result in (self.score(self.rows[:-1]), self.score(issues=("missed-escalation",)),
                       self.score(issues=("incomplete-metering",)),
                       self.score(self.rows[:-1] + (replace(self.rows[-1], critical=True,
                                                            values=(11, 80, 0, 0, 2, 0)),)),
                       self.score(tuple(replace(x, values=self.rows[0].values) for x in self.rows))):
            self.assertFalse(result["gate"]["admit"])
            self.assertIsNone(result["selected"])

    def test_incomplete_metering_hides_partial_rates_in_reasons(self):
        rows = tuple(replace(row, values=self.rows[2].values) if row.at >= 4 else row for row in self.rows)
        report = self.score(rows, issues=("incomplete-metering",))
        self.assertIsNone(report["verifiedHoldoutTotals"])
        gate = report["gate"]
        self.assertIn("holdout-regression", gate["reasons"])
        self.assertIsNone(gate["old_rate"])
        self.assertIsNone(gate["new_rate"])

    def test_quality_cannot_mask_cost_regression(self):
        rows = self.rows[:-1] + (replace(self.rows[-1], values=(25, 80, 0, 0, 2, 0)),)
        rows = tuple(replace(row, values=(25, 80, 0, 0, 2, 0)) if row.at >= 4 else row for row in rows)
        self.assertIn("metric-regression", self.score(rows)["gate"]["reasons"])


class Execution(unittest.TestCase):
    setUp = fixture.OwnerEvidence.setUp
    begin = fixture.OwnerEvidence.begin
    intake = fixture.OwnerEvidence.intake
    api = fixture.OwnerEvidence.api
    factory = fixture.OwnerEvidence.factory
    finish = fixture.OwnerEvidence.finish
    command = fixture.OwnerEvidence.command

    def delivered(self):
        self.spec["safety"] = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        self.hook = lambda *args: time.sleep(.005) if args[-1] == "session/prompt" else None
        self.finish()
        self.command("accept " + self.command("results")["token"] + " simulated")
        self.receipts = list((self.root / "resource-receipts").glob("*.json"))
        self.assertEqual(len(self.receipts), 5)
        self.end = int(time.time()) + 2

    def settle(self):
        for path in self.receipts:
            ops.spend.settle(self.root, path.stem, 6, ops._hash(path.stem))

    def report(self):
        with patch.object(time, "time", return_value=self.end+10):
            return ops.evaluate(self.path, self.goal, self.end-100, self.end)

    def test_private_signed_metrics_unsettled_and_tampering(self):
        self.delivered()
        self.assertIn("incomplete-metering", self.report()["gate"]["reasons"])
        self.settle()
        self.end = int(time.time()) + 2
        result = self.report()
        self.assertIsNone(result["selected"])
        actual = result["verifiedHoldoutTotals"]
        self.assertEqual(actual["costMicros"], 30)
        self.assertEqual(actual["reviews"], 2)
        self.assertGreater(actual["modelMs"], 0)
        self.assertEqual((actual["interruptions"], actual["repairs"]), (0, 0))
        for private in ("simulated", "private", "干净重建", "工程", self.goal, str(self.db)):
            self.assertNotIn(private, str(result))
        self.receipts[0].write_text("{}")
        self.assertIn("incomplete-delivery", self.report()["gate"]["reasons"])

    def test_duplicate_groups_and_changed_delivery_never_admit(self):
        self.delivered()
        self.settle()
        self.end = int(time.time()) + 2
        original = ops.samples._unlabelled
        def duplicate(*args):
            case, = original(*args)
            yield case
            yield case
        with patch.object(ops.samples, "_unlabelled", side_effect=duplicate):
            result = self.report()
        self.assertIn("missing-or-repeated-group", result["gate"]["reasons"])
        self.assertIsNone(result["verifiedHoldoutTotals"])
        score = ops._score
        def alter(*args):
            result = score(*args)
            self.receipts[0].write_text("{}")
            return result
        with patch.object(ops, "_score", new=alter), self.assertRaisesRegex(PermissionError, "evidence changed"):
            self.report()

    def test_late_settlement_cannot_supply_training_or_holdout(self):
        self.delivered()
        with patch.object(time, "time", return_value=self.end):
            self.settle()
        self.assertIsNone(self.report()["verifiedHoldoutTotals"])

    def test_cli_readonly_without_answers(self):
        self.delivered()
        self.settle()
        end = int(time.time())
        # A closed window can deliberately precede the latest signature.
        args = [sys.executable, "-B", str(Path(__file__).with_name("decision_evaluate.py")),
                "--operations", "--config", str(self.path), "--goal", self.goal,
                "--cutoff", str(end-100), "--end", str(end)]
        def stamps():
            return {p:p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}
        before = stamps()
        run = subprocess.run(args, timeout=30, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertFalse(result["active"])
        self.assertIsNone(result["selected"])
        self.assertEqual(before, stamps())
