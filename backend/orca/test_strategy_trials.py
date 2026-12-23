"""Fixed synthetic work, production local solver, no provider or account."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import strategy_trials as trial


class StrategyTrials(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = trial.mr.org._console_core_bin()

    def test_batch_route_and_width_change_execution(self):
        flat = trial._HOLD[1]
        plain, paired, routed, parallel = [trial._play(self.binary, flat, p) for p in
            (trial._BASE, (2, 1, "first"), (1, 1, "match"), (1, 3, "match"))]
        self.assertEqual(len({r["output"] for r in (plain, paired, routed, parallel)}), 1)
        self.assertEqual(paired["waves"] * 2, plain["waves"])
        self.assertEqual(len(paired["trace"][0][0][0]), 2)
        self.assertNotEqual(plain["trace"][0][0][1], routed["trace"][0][0][1])
        self.assertEqual((routed["peak"], parallel["peak"]), (1, 3))
        self.assertLess(parallel["simulatedMs"], routed["simulatedMs"])

    def test_actual_waves_respect_dependencies_processors_and_independence(self):
        for case in trial._HOLD:
            result = trial._play(self.binary, case, (2, 3, "match"))
            verified, authors = set(), {}
            spent = 0
            for wave in result["trace"]:
                self.assertLessEqual(len(wave), min(3, (case.memory - 512)//512))
                self.assertEqual(len(wave), len({pool for _, pool, _ in wave}))
                for group, pool, _ in wave:
                    spent += trial._QUOTES[pool] + sum(case.sizes[i] for i in group)
                    if pool < 3:
                        for i in group:
                            self.assertTrue(set(case.deps[i]) <= verified)
                        self.assertNotIn(group, authors)
                        authors[group] = pool
                    else:
                        self.assertNotEqual(authors[group] % 3, pool % 3)
                        self.assertTrue(verified.isdisjoint(group))
                        verified.update(group)
            self.assertEqual(verified, set(range(len(case.deps))))
            self.assertEqual(spent, result["spent"])
            self.assertLessEqual(spent, case.budget)

    def test_preflight_blocks_insufficient_budget_memory_cycles_and_same_family(self):
        one = trial.Scenario("one", ((),), (1,), 1024, 10)
        for case in (one, replace(one, budget=100, memory=512), replace(one, deps=((0,),))):
            result = trial._play(self.binary, case, trial._BASE)
            self.assertEqual((result["accepted"], result["spent"]), (0, 0))
        with patch.dict(trial._FAMILIES, {k:"same" for k in trial._FAMILIES}):
            result = trial._play(self.binary, replace(one, budget=100), (1, 3, "match"))
        self.assertEqual((result["state"], result["spent"]), ("no-independent-route", 0))

    def test_mixed_families_exclude_only_unreviewable_authors(self):
        one = trial.Scenario("one", ((),), (1,), 1024, 100)
        families = {k: "common" for k in trial._FAMILIES if k[0] in ("0", "3", "4", "5")}
        with patch.dict(trial._FAMILIES, families):
            for route in ("first", "match"):
                result = trial._play(self.binary, one, (1, 3, route))
                self.assertEqual(result["state"], "verified")
                self.assertIn(result["trace"][0][0][1], (1, 2))

    def test_tight_budget_finishes_review_before_more_authors(self):
        pair = trial.Scenario("pair", ((), ()), (1, 1), 2048, 19)
        result = trial._play(self.binary, pair, (1, 3, "match"))
        self.assertEqual((result["state"], result["accepted"], result["spent"]), ("budget", 1, 10))
        self.assertEqual([w[0][1] for w in result["trace"]], [1, 5])
        exact = trial._play(self.binary, replace(pair, budget=20), (1, 3, "match"))
        self.assertEqual((exact["state"], exact["accepted"], exact["spent"]), ("verified", 2, 20))

    def test_baseline_replay_independent_of_failed_candidate_selection(self):
        with patch.object(trial, "_select", side_effect=ValueError("candidate failed")) as select:
            with self.assertRaisesRegex(ValueError, "candidate failed"):
                trial.run()
            select.reset_mock()
            report = trial.run(rollback=True)
            select.assert_not_called()
        self.assertEqual(report["selected"], trial._BASE)
        self.assertEqual(report["old"]["verified"], len(trial._HOLD))
        self.assertIsNone(report["candidate"])
        self.assertFalse(report["active"])

    def test_invalid_output_stops_before_dependent_work(self):
        with patch.object(trial, "_produce", return_value={}):
            result = trial._play(self.binary, trial._HOLD[3], trial._BASE)
        self.assertEqual((result["state"], result["accepted"], result["waves"]), ("review-rejected", 0, 2))
        self.assertGreater(result["spent"], 0)

    def test_overlap_rejected_before_solving(self):
        with patch.object(trial, "_HOLD", (replace(trial._DEV[0], name="copy"),)), self.assertRaises(ValueError):
            trial.run()

    def test_aggregate_speed_does_not_override_serial_regression_and_rollback(self):
        result = trial.run()
        self.assertFalse(result["active"])
        self.assertEqual(len(result["development"]), 12)
        self.assertEqual(result["old"]["verified"], result["new"]["verified"])
        self.assertLess(result["new"]["simulatedMs"], result["old"]["simulatedMs"])
        self.assertIn("case-regression", result["gate"]["reasons"])
        self.assertIsNone(result["selected"])
        restored = trial.run(rollback=True)
        self.assertEqual(restored["selected"], trial._BASE)
        self.assertEqual(restored["manifest"], result["manifest"])
        self.assertEqual(restored["selectedDigest"], result["old"]["traceDigest"])
        self.assertFalse(restored["active"])
