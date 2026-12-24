"""Check that partial runs and mislabelled load tests cannot pass acceptance."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify_foundation as verify


class Acceptance(unittest.TestCase):
    def test_field_checks_reject_partial_runs(self):
        commands = dict(verify.commands(False))
        for name, output in (("field-cases", "Ran 6 tests in 0.1s\nOK\n"),
                             ("field-handoff", "Ran 11 tests in 0.1s\nOK\n"),
                             ("field-ui", "ℹ pass 31\n"),
                             ("field-copy", "02 structure only: 46 checks; 09 current copy: 40 source matches")):
            self.assertIn(name, commands)
            with self.assertRaisesRegex(ValueError, "incomplete field"):
                verify.verify(name, output)

    def test_upgrade_and_owner_checks_are_not_implicit_or_skippable(self):
        self.assertNotIn("origin-upgrade", dict(verify.commands(False)))
        self.assertIn("origin-upgrade", dict(verify.commands(False, upgrade=True)))
        with self.assertRaises(ValueError):
            verify.verify("origin-upgrade", "Ran 9 tests in 0.1s\nOK\n")
        with self.assertRaises(ValueError):
            verify.verify("goal-brief", "Authenticated loopback owner changes persisted\n"
                          "Hidden source withdrawn, stale recovery rejected\n"
                          "Owner feedback recovered, expired memory withdrawn, signed evidence rechecked\n"
                          "390×844: all five goal views\n1440×900: all five goal views")

    def test_delivery_requires_both_clean_signoff_loops(self):
        name = "field-delivery"
        self.assertEqual(list(verify.commands(True, upgrade=True))[-1][0], name)
        marks = [f"{w} real loopback reject/repair/review/replan/sign-off passed (synthetic provider)"
                 for w in (390, 1440)]
        self.assertEqual(verify.verify(name, "\n".join(marks))["syntheticSignoffs"], 2)
        for rows in ([], marks[:1], marks[1:], marks + marks[:1], [marks[0],marks[0]]):
            with self.assertRaisesRegex(ValueError, "delivery loop"):
                verify.verify(name, "\n".join(rows))

    def test_real_restart_needs_both_sessions(self):
        name = "field-restart"
        self.assertIn(name, dict(verify.commands(False)))
        lines = [f"{w} {case}" for w in (390, 1440) for case in
                 ("reply draft recovered and isolated", "restart 412, cleared, reconnected")]
        self.assertEqual(verify.verify(name, "\n".join(lines))["restarts"], 2)
        for rows in (lines[:2], lines[::2], lines[1::2], [lines[0], lines[1], lines[0], lines[3]],
                     [line.replace("412","200") for line in lines]):
            with self.assertRaises(ValueError):
                verify.verify(name, "\n".join(rows))

    def test_company_gate_requires_both_viewports_and_evidence(self):
        checks = dict(verify.commands(False))
        self.assertTrue({"company-desk","company-tests","company-scenarios"} <= checks.keys())
        with self.assertRaisesRegex(ValueError, "incomplete company suite"):
            verify.verify("company-tests", "test_end_to_end (__main__.Scenarios.test_end_to_end) ... ok\n" * 5
                          + "Ran 5 tests in 1s\nOK\n")
        marks = [f"{w} 目标工作台及五入口 passed" for w in (390,1440)]
        self.assertEqual(verify.verify("company-desk", "\n".join(marks))["viewports"], 2)
        for rows in (marks[:1], marks + marks[:1]):
            with self.assertRaises(ValueError):
                verify.verify("company-desk", "\n".join(rows))
        with self.assertRaises(ValueError):
            verify.verify("company-scenarios", json.dumps(dict(ok=True, offline=True, scenarios={})))

    def test_company_report_tampering(self):
        result = subprocess.run([sys.executable, "-B", "scripts/check_company_scenarios.py"],
                                cwd=verify.ROOT, capture_output=True, text=True, check=True, timeout=180)
        name = "company-scenarios"
        original = verify.verify(name, result.stdout)
        for key, field, value in (
                ("create_app", "published", 0), ("create_app", "outputs", ["bad"]),
                ("refactor", "deliveryId", original["scenarios"]["create_app"]["deliveryId"]),
                ("refactor", "patchSha256", "x"), ("refactor", "baseCases", 0),
                ("isolation", "simulated", ["personal preferences"]), ("recovery", "measured", ["local ACK"]),
                ("business", "choice", "超预算投放"), ("business", "measured", ["stub"]),
                ("isolation", "projects", 1), ("isolation", "revocationIsolated", 1),
                ("business", "cultureAdvisoryOnly", False), ("refactor", "acceptedStepReused", False),
                ("refactor", "missingDependencyBlocked", False), ("refactor", "staleArtifactRejected", False),
                ("refactor", "expiredApprovalRejected", False), ("business", "cultureWithdrawn", False),
                ("recovery", "unknownPromptCount", 2), ("recovery", "modelRoute", ["cx", "cx"]),
                ("isolation", "thirdBlocked", False), ("isolation", "projectTurns", ["a", "a"]),
                ("recovery", "reclaimed", {}), ("recovery", "replayed", True)):
            with self.subTest(key=key, field=field), self.assertRaises(ValueError):
                copy = json.loads(result.stdout)
                copy["scenarios"][key][field] = value
                verify.verify(name, json.dumps(copy))
        with self.assertRaisesRegex(ValueError, "duplicated"):
            verify.verify(name, '{"ok":false,' + result.stdout.strip()[1:])

    def test_root_workspace_checks_all_paths_without_duplicate_markers(self):
        name = "owner-workspace"
        self.assertIn(name, dict(verify.commands(False)))
        marks = [f"{width} {mode} passed" for width in (390, 1440)
                 for mode in ("总览", "沟通", "任务", "动态", "更多", "同一连接切换与项目失效")]
        self.assertEqual(verify.verify(name, "\n".join(marks))["paths"], 12)
        for marks2 in (marks[1:], marks[:-1], marks + [marks[0]]):
            with self.assertRaisesRegex(ValueError, "root workspace path"):
                verify.verify(name, "\n".join(marks2))

    def test_extra_decision_suites_and_each_legacy_account_stage_are_required(self):
        self.assertIn("decision-evidence", dict(verify.commands(False)))
        self.assertNotIn("spend-upgrade", dict(verify.commands(False)))
        self.assertIn("spend-upgrade", dict(verify.commands(False, upgrade=True)))
        log = "test_only (decision_learning_test.Learning.test_only) ... ok\n"*29 + "Ran 29 tests in 1s\nOK\n"
        with self.assertRaisesRegex(ValueError, "decision or delivery"):
            verify.verify("decision-evidence", log)
        stages = ["seed", "migrate", "reject_old", "resume"]
        proof = dict(baseline="d6f9120", offline=True, versions=[1, 2, 3], stages=stages)
        self.assertEqual(verify.verify("spend-upgrade", json.dumps(proof)), proof)
        for change in (dict(stages=stages[:2] + ["resume"]), dict(versions=[1, 2]), dict(versions=[True, 2, 3])):
            with self.assertRaisesRegex(ValueError, "account upgrade"):
                verify.verify("spend-upgrade", json.dumps(dict(proof, **change)))

    def test_reject_incomplete_journey_and_missing_legacy_checks(self):
        self.assertIn("owner-journey", dict(verify.commands(False)))
        self.assertIn("decision-upgrade", dict(verify.commands(False, upgrade=True)))
        with self.assertRaisesRegex(ValueError, "private data"):
            verify.verify("decision-upgrade", "Ran 2 tests in 0.1s\nOK\n")
        for data in ({"ok": True}, {"ok": True, "tasks": 4, "reviews": 4,
                                     "handoff": {"httpRequests": 1, "replayRequests": 1}}):
            with self.assertRaisesRegex(ValueError, "incomplete owner"):
                verify.verify("owner-journey", json.dumps(data))

    def test_exchange_requires_every_check_and_only_redacted_states(self):
        transfer = dict(httpRequests=1, replayRequests=0, deniedChanges=2, directWriteback=False,
                        transferredDependencies=1, targetSettledMicros=1, independentApprovals=True,
                        withheldBeforeRelease=True, separateRecords=True, blockedStalePermit=True,
                        explicitAcceptance=True, states=["target_review_required", "source_review_required",
                                                        "advice_accepted"])
        proof = dict(ok=True, simulated=True, mobileConfirmation=True, privacyChecks=True, tasks=4,
                     reviews=4, organizationGroups=4, reviewPromptsChecked=4, acceptanceChecks=2,
                     restrictedWorkerPrompts=2, verifiedSignoffs=1, blindSamples=1, corrections=1,
                     withdrawals=2, sourcePerAcceptedMicros=None, sourceSettledPart="11",
                     unknownCharges=2, unknownInvocations=2, completeAccounting=False, sourceSettledMicros="11",
                     sourceStageCalls=dict(plan=1, consult=2, construction=4, review=4),
                     includedRouteWarmups=2, tokens=None, handoff=transfer)
        self.assertEqual(verify.verify("owner-journey", json.dumps(proof)), proof)
        for change in (dict(sourcePerAcceptedMicros="11"), dict(unknownCharges=0), dict(unknownInvocations=0),
                       dict(completeAccounting=True), dict(sourceSettledPart="9")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "incomplete owner"):
                verify.verify("owner-journey", json.dumps(dict(proof, **change)))
        failures = [{k: v for k, v in transfer.items() if k != missing} for missing in transfer]
        failures.extend(dict(transfer, **change) for change in (
            dict(advice="private"), dict(httpRequests=True), dict(httpRequests=2), dict(replayRequests=1),
            dict(states=transfer["states"][::-1]), dict(blockedStalePermit=False), dict(explicitAcceptance=1)))
        for bad in failures:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "incomplete owner"):
                verify.verify("owner-journey", json.dumps(dict(proof, handoff=bad)))

    def test_only_heavy_profile_includes_large_payloads_and_long_recovery(self):
        default = dict(verify.commands(False))
        stress = dict(verify.commands(True))
        self.assertEqual(len(stress), len(list(verify.commands(True))))
        self.assertTrue(default.keys() < stress.keys())
        self.assertEqual({p.stem for p in (verify.ROOT/"scripts").glob("matrix-*.py")},
                         {name for name in stress if name.startswith("matrix-")})
        self.assertNotIn("acp-50-64", default)
        self.assertNotIn("history-32768-reviews", default)
        self.assertIn("--interrupt-after-reviews", stress["history-32768-reviews"])
        self.assertIn("--interrupt-after-receipts", default["history-8192-receipts"])
        self.assertEqual([k for k in stress if k.startswith("acp-")], [
            "acp-16-8", "acp-16-256", "acp-20-192", "acp-24-160", "acp-32-112", "acp-50-64"])
        for name, args in stress.items():
            if name.startswith("acp-"):
                self.assertIn("--bounded-8g", args)
                self.assertIn("--shared-pool", args)

    def test_module_entry_point_works_from_project_root(self):
        subprocess.run([sys.executable, "-B", "-m", "scripts.verify_foundation", "--help"],
                       cwd=verify.ROOT, stdout=subprocess.DEVNULL, check=True, timeout=15)

    def test_runner_isolates_data_and_parses_unittest_stderr(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "OPENAI_API_KEY": "offline", "CONSOLE_DATA_DIR": "/not-used",
                "CONSOLE_GOAL_AUTORUN_CONFIG": "/not-used", "CONSOLE_CORE_BIN": "/not-used"}):
            root = Path(tmp)
            env = verify.isolated(root)
            for name in ("OPENAI_API_KEY", "CONSOLE_GOAL_AUTORUN_CONFIG", "CONSOLE_CORE_BIN"):
                self.assertNotIn(name, env)
            self.assertEqual(Path(env["CONSOLE_DATA_DIR"]), root / "data")
            stub = 'import sys; print("Ran 2 tests in 0s\\nOK\\n"*3, file=sys.stderr)'
            report = verify.run("goal-chain", [sys.executable, "-c", stub], env, root)
            self.assertEqual(report["result"]["pythonTests"], 6)
            with self.assertRaisesRegex(ValueError, "exited 1"):
                verify.run("failed", [sys.executable, "-c", "raise SystemExit(1)"], env, root)

    def test_dedicated_supervisor_reaps_children_after_abrupt_exit(self):
        source = """
import os
from offline_processes import adopt_orphans, collect_orphans
adopt_orphans()
pid = os.fork()
if pid == 0:
    os.fork()
    os._exit(71)
assert os.waitpid(pid, 0)[1] == 71 << 8
assert collect_orphans() == 1
assert collect_orphans() == 0
"""
        subprocess.run([sys.executable, "-c", source], cwd=verify.ROOT/"scripts", check=True, timeout=15)

    def test_suite_omissions_fail(self):
        for name in ("ui", "goal-chain", "rust-test"):
            with self.assertRaises(ValueError):
                verify.verify(name, "0 skipped")
        with self.assertRaises(ValueError):
            verify.verify("context", "Ran 4 tests in 0.1s\nOK (skipped=1)\n")
        self.assertEqual(verify.verify("ui", "# pass 15"), {"passed": 15})
        self.assertEqual(verify.verify("ui", "ℹ pass 14"), {"passed": 14})
        self.assertEqual(verify.verify("rust-test", "test result: ok. 4 passed"), {"rustTests": 4})

    def test_partial_results_never_pass_because_a_process_exited_zero(self):
        for name, output in (
                ("ui", "# pass 1\n# skipped 2"),
                ("test-institution-check", "ℹ pass 7\nℹ todo 1"),
                ("rust-test", "test result: ok. 1 passed; 4 ignored"),
                ("context", "Ran 2 tests in 1s\n"),
                ("matrix-org", "SKIP: binary missing\npool=42 mismatches=0"),
                ("matrix-org", "pool=0 mismatches=0"),
                ("matrix-org", "pool=42 mismatches=1\nthin-shell: 0 mismatches"),
                ("matrix-org", "312 cases, 10 mismatches")):
            with self.subTest(name=name, log=output), self.assertRaises(ValueError):
                verify.verify(name, output)
        self.assertEqual(verify.verify("matrix-org", "pool=42 mismatches=0"), dict(cases=42))
        self.assertEqual(verify.verify("matrix-goal-contract", "40 cases, 0 mismatches"), dict(cases=40))
        self.assertEqual(verify.verify("matrix-artifact-policy", "sum= 40 mismatches= 0"), dict(cases=40))

    def test_memory_gate_rejects_same_counts_with_modified_outputs(self):
        data = dict(asLimitMiB=96, context=dict(files=4096, selected=2, mapSha256="changed"),
                    accounting=dict(statistics=dict(imported=1000), rowsSha256="changed"),
                    verifier=dict(outputPayloadMiB=128, tests=1))
        with self.assertRaisesRegex(ValueError, "output changed"):
            verify.verify("support-memory", json.dumps(data))

    def test_recovery_verifies_interruption_and_no_replay(self):
        data = dict(history=8192, processLimitMiB=128, parallelReviews=True, simulatedACP=True,
                    passed=True, verifiedReceipts=32, foreignDataIntact=True, noReplay=True,
                    dispatchCount=16, promptCounts={"construction": 16, "review": 16},
                    cycles=[{"outcome": "idle"}], recoveryProviderOpens=0,
                    priorProcess={"exitCode": 71, "completedReceipts": 16})
        name = "history-8192-receipts"
        self.assertEqual(verify.verify(name, json.dumps(data)), data)
        with self.assertRaises(ValueError):
            verify.verify("history-8192-reviews", json.dumps(data))
        for field in ({"noReplay": False}, {"recoveryProviderOpens": 1}, {"history": 512},
                      {"foreignDataIntact": False}, {"verifiedReceipts": 31}, {"processLimitMiB": 512}):
            with self.assertRaises(ValueError):
                verify.verify(name, json.dumps({**data, **field}))

    def test_lanes_require_payload_and_no_overcommit(self):
        bounds = dict(checkedHostAndPeers=17, processTreeAddressCeilingMiB=6144,
                      registeredStarts=16, maxConcurrentIncludingStarts=17, processCap=20,
                      peerAnonymousRssKiB=16*8*1024)
        data = dict(lanes=16, simultaneousPrompts=16, receipts=16, waitingReview=16, statusReads=5,
                    touchedMiBPerPeer=8, sharedPool=True, memoryMode="injected", logicalAvailableMiB=7168,
                    cooldownProbe=dict(sent=0, claimIssued=False), spawns=dict(localACP=16), envelope=bounds)
        self.assertEqual(verify.verify("acp-16-8", json.dumps(data)), data)
        for name in ("acp-16-256", "acp-50-64"):
            with self.assertRaises(ValueError):
                verify.verify(name, json.dumps(data))
        for field in ({"peerAnonymousRssKiB": 1}, {"processTreeAddressCeilingMiB": 6145},
                      {"checkedHostAndPeers": 16}, {"registeredStarts": 17}, {"maxConcurrentIncludingStarts": 21}):
            with self.assertRaises(ValueError):
                verify.verify("acp-16-8", json.dumps(dict(data, envelope={**bounds, **field})))


if __name__ == "__main__":
    unittest.main()
