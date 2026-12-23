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
        for key in ("expiredApprovalRejected", "staleArtifactRejected", "missingDependencyBlocked",
                    "acceptedStepReused", "unstartedStepRetired"):
            self.assertIs(scenarios["refactor"][key], True)
        business = scenarios["business"]
        self.assertEqual((business["blindChoice"], business["choice"]), ("短期促销", "客户留存"))
        for key in ("counterargument", "cultureAdvisoryOnly", "cultureWithdrawn"):
            self.assertIs(business[key], True)
        projects = scenarios["isolation"]
        self.assertEqual(projects["projectTurns"], ["a", "b"])
        self.assertEqual(projects["heldMicros"], [10, 10])
        self.assertEqual(sum(projects["heldMicros"]), projects["poolCapMicros"])
        self.assertIs(projects["thirdBlocked"], True)
        recovery = scenarios["recovery"]
        self.assertEqual(recovery["modelRoute"], ["cx", "cx", "oc"])
        self.assertEqual(recovery["unknownPromptCount"], 1)
        self.assertEqual((recovery["budgetStop"], recovery["noProgressCycles"]), ("budget_exhausted", 2))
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

    def test_project_monopoly_is_detected(self):
        # Simulate a broken ranking that always lets both siblings take the pool first.
        with patch.object(company.goal_wakeup.queue, "ranked", side_effect=lambda rows, *_: rows):
            with self.assertRaisesRegex(AssertionError, "Lists differ"):
                company.extra.competition()

    def test_replay_regression_is_detected(self):
        with patch.object(company.Outbox, "requeue_dead", return_value=1):
            with self.assertRaisesRegex(AssertionError, "uncertain delivery became retryable"):
                company.recovery()


if __name__ == "__main__":
    unittest.main()
