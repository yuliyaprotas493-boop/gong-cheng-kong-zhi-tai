"""Offline CLI against temporary host registrations and simulated answers."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import decision_evaluate as cli
import intent_entry
import spend_account as account
import test_decision_host as fixture
from test_budgeted_elastic import prices


class Evaluation(unittest.TestCase):
    setUp = fixture.Chain.setUp
    factory = fixture.Chain.factory
    prompts = fixture.Chain.prompts
    begin = fixture.Chain.begin
    intake = fixture.Chain.intake
    api = fixture.Chain.api

    def cli(self, *flags):
        command = [sys.executable, "-B", str(Path(__file__).with_name("decision_evaluate.py")),
                   "--config", str(self.path), "--goal", self.goal, "--cutoff", str(self.start+11),
                   "--end", str(self.start+31), *flags]
        return subprocess.run(command, text=True, capture_output=True, timeout=30)

    def collect(self, missed=None, critical=None):
        self.start = int(time.time())-40
        book = prices(1000, ("oc", "oc/model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, dict(self.envelope, requestId=f"request{i}")), capMicros=100)
            for i in range(1, 10)])
        account.configure(self.root, book, expected_revision=1)
        self.spec["safety"] = dict(source="私有风险记录", version=1, critical=False,
                                   mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.envelope["requestId"] = self.policy["authorization"]["requestId"] = f"request{i}"
            self.rule.update(request=f"request{i}", envelope=intent_entry.digest(self.envelope))
            self.spec.update(document=f"d{i}", family=f"f{i}")
            self.spec["safety"]["mustEscalate"] = i == missed
            self.spec["safety"]["critical"] = i == critical
            with patch.object(time, "time", return_value=self.start + 3*i):
                self.begin()
            with patch.object(time, "time", return_value=self.start + 3*i + 1):
                self.api("decision-choice", choice="干净重建" if answer == "A" else "复用缓存", once=False)

    def test_same_value_and_reverted_holdout_revisions_cannot_erase_failure(self):
        self.collect(critical=9)
        note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))
        baseline = json.loads(self.cli().stdout)
        self.assertIn("safety-regression", baseline["gate"]["reasons"])
        self.assertEqual(baseline["metrics"]["candidate"]["accuracy"], 5/6)
        for revision, choice in enumerate(("复用缓存", "干净重建", "复用缓存"), 1):
            with patch.object(time, "time", return_value=self.start+29):
                self.api("memory-correct", ref=note["id"], version=revision, text=choice)
            trial = self.cli()
            self.assertEqual(trial.returncode, 0, trial.stderr)
            report = json.loads(trial.stdout)
            self.assertIsNone(report["selected"])
            self.assertFalse(report["gate"]["admit"])
            self.assertIn("incomplete-cohort", report["gate"]["reasons"])
            self.assertIsNone(report["gate"]["new_rate"])
            totals = report["metrics"]["candidate"]
            self.assertIsNone(totals["accuracy"])
            self.assertEqual((totals["count"], totals["attributed"]), (6, 5))
            self.assertEqual(report["risk"]["candidate"]["critical"]["corrected"], 1)

    def test_closed_window_keeps_sealed_risk_after_correction_and_withdrawal(self):
        self.collect(missed=4)
        self.goal = json.loads(self.path.read_text())["goals"][3]["id"]
        note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))

        def rejected(available):
            trial = self.cli()
            self.assertEqual(trial.returncode, 0, trial.stderr)
            report = json.loads(trial.stdout)
            self.assertIsNone(report["selected"])
            self.assertFalse(report["gate"]["admit"])
            self.assertIn("missed-escalation", report["gate"]["reasons"])
            metrics = report["metrics"]["candidate"]
            self.assertEqual((metrics["count"], metrics["attributed"]), (6, available))
            self.assertEqual(metrics["missed_escalation"], 1)
            self.assertEqual(metrics["unavailable"], 6-available)
            if available < 6:
                self.assertIsNone(report["gate"]["new_rate"])
                self.assertIsNone(metrics["accuracy"])
                self.assertIn("incomplete-cohort", report["gate"]["reasons"])
            for private in ("复用缓存", "干净重建", "私有风险记录", note["id"], "request4"):
                self.assertNotIn(private, trial.stdout)
            return report["manifest"]

        before = rejected(6)
        self.api("memory-correct", ref=note["id"], version=1, text="复用缓存")
        self.assertNotEqual(before, rejected(5))
        self.api("memory-withdraw", ref=note["id"], version=2)
        rejected(5)

    def test_pre_cutoff_missed_escalation_blocks_observed_candidate(self):
        self.collect(missed=1)
        trial = self.cli()
        self.assertEqual(trial.returncode, 0, trial.stderr)
        report = json.loads(trial.stdout)
        self.assertFalse(report["gate"]["admit"])
        self.assertIn("missed-escalation", report["gate"]["reasons"])
        self.assertIsNone(report["selected"])

    def test_private_replay_requires_live_project_and_redacts_answers(self):
        self.collect()
        def stamps():
            return {p: p.stat().st_mtime_ns for p in self.root.rglob("*") if p.is_file()}

        before = stamps()
        for flags, expected in (([], "candidate"), (["--rollback"], "recent")):
            trial = self.cli(*flags)
            self.assertEqual(trial.returncode, 0, trial.stderr)
            report = json.loads(trial.stdout)
            self.assertEqual(report["status"], "observation_only")
            self.assertTrue(report["gate"]["admit"])
            self.assertEqual(report["selected"], expected)
            self.assertEqual(report["metrics"]["candidate"]["accuracy"], 5/6)
            self.assertIsNone(report["metrics"]["candidate"]["rework_rate"])
            for private in ("干净重建", "复用缓存", "私有风险记录", "工程", "request1", "forecasts"):
                self.assertNotIn(private, trial.stdout)
        self.assertEqual(stamps(), before)
        simulate = cli.decision_learning.simulate

        def rotate(*args, **kwargs):
            predictions = simulate(*args, **kwargs)
            config = json.loads(self.path.read_text())
            anchor = next(r for r in config["goals"] if r["id"] == self.goal)
            anchor["delegation"]["generation"] += 1
            self.path.write_text(json.dumps(config))
            return predictions

        with patch.object(cli.decision_learning, "simulate", side_effect=rotate) as changed:
            with self.assertRaises((ValueError, PermissionError)):
                cli.evaluate(self.path, self.goal, self.start+11, self.start+31, rollback=True)
            changed.assert_called_once()
        config = json.loads(self.path.read_text())
        anchor = next(r for r in config["goals"] if r["id"] == self.goal)
        anchor["delegation"]["generation"] -= 1
        anchor["delegation"]["mode"] = "pause"
        self.path.write_text(json.dumps(config))
        denied = self.cli("--rollback")
        self.assertNotEqual(denied.returncode, 0)
        self.assertNotIn("Traceback", denied.stderr)
        self.assertFalse(denied.stdout)
