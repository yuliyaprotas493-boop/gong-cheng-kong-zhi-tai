"""Offline positive and negative acceptance checks for the company scenario gate."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_company_scenarios as company


class Scenarios(unittest.TestCase):
    def test_end_to_end(self):
        report = company.run()
        self.assertTrue(report["ok"], json.dumps(report, ensure_ascii=False))
        scenarios = report["scenarios"]
        self.assertEqual(set(scenarios), {"create_app", "refactor", "business", "isolation", "recovery"})
        for name, base in (("create_app", 0), ("refactor", 4)):
            row = scenarios[name]
            self.assertEqual((row["baseCases"], row["candidateCases"]), (base, 4))
            self.assertEqual(row["outputs"], ["0", "15", "0", "-7"])
            self.assertEqual(row["phase"], "waiting_user_acceptance")
            self.assertFalse(row["published"])
            self.assertIn("model output", row["simulated"])
            self.assertRegex(row["patchSha256"], r"^[a-f0-9]{64}$")
        self.assertEqual(scenarios["business"]["excluded"], ["超预算投放"])
        self.assertEqual(scenarios["business"]["crossover"], "1/2")
        self.assertEqual(scenarios["isolation"]["deniedCrossReads"], 2)
        self.assertTrue(scenarios["isolation"]["revocationIsolated"])
        self.assertEqual(scenarios["recovery"]["uncertain"], "dead")
        self.assertFalse(scenarios["recovery"]["replayed"])

    def test_partial_or_failed_cannot_pass(self):
        fake = {key: lambda: dict(measured=["test"], simulated=["test"]) for key in company.SCENARIOS}
        with patch.dict(company.SCENARIOS, fake):
            del company.SCENARIOS["recovery"]
            self.assertFalse(company.run()["ok"])
            company.SCENARIOS["other"] = fake["recovery"]
            self.assertFalse(company.run()["ok"])
            del company.SCENARIOS["other"]
            company.SCENARIOS["recovery"] = lambda: {}
            self.assertFalse(company.run()["ok"])
            company.SCENARIOS["recovery"] = lambda: company.require(False, "test failure")
            report = company.run()
            self.assertFalse(report["ok"])
            self.assertEqual(report["scenarios"]["recovery"]["detail"], "test failure")

    def test_changed_candidate_never_executes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"total.py"
            path.write_text(company.NEW + "# unexpected\n")
            with patch.object(company.subprocess, "run") as run:
                with self.assertRaisesRegex(AssertionError, "unexpected executable"):
                    company.exercise(path, company.NEW)
                run.assert_not_called()

    def test_replay_regression_is_detected(self):
        with patch.object(company.Outbox, "requeue_dead", return_value=1):
            with self.assertRaisesRegex(AssertionError, "uncertain delivery became retryable"):
                company.recovery()


if __name__ == "__main__":
    unittest.main()
