"""Check that partial runs and mislabelled load tests cannot pass acceptance."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify_foundation as verify


class Acceptance(unittest.TestCase):
    def test_only_heavy_profile_includes_large_payloads_and_long_recovery(self):
        default = dict(verify.commands(False))
        stress = dict(verify.commands(True))
        self.assertEqual(len(stress), len(list(verify.commands(True))))
        self.assertTrue(default.keys() < stress.keys())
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

    def test_runner_isolates_data_and_parses_unittest_stderr(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "OPENAI_API_KEY": "offline", "CONSOLE_DATA_DIR": "/not-used",
                "CONSOLE_GOAL_AUTORUN_CONFIG": "/not-used", "CONSOLE_CORE_BIN": "/not-used"}):
            root = Path(tmp)
            env = verify.isolated(root)
            for name in ("OPENAI_API_KEY", "CONSOLE_GOAL_AUTORUN_CONFIG", "CONSOLE_CORE_BIN"):
                self.assertNotIn(name, env)
            self.assertEqual(Path(env["CONSOLE_DATA_DIR"]), root / "data")
            stub = 'import sys; print("Ran 2 tests in 0s\\n"*3, file=sys.stderr)'
            report = verify.run("goal-chain", [sys.executable, "-c", stub], env, root)
            self.assertEqual(report["result"]["pythonTests"], 6)
            with self.assertRaisesRegex(ValueError, "exited 1"):
                verify.run("failed", [sys.executable, "-c", "raise SystemExit(1)"], env, root)

    def test_suite_omissions_fail(self):
        for name in ("ui", "goal-chain", "rust-test"):
            with self.assertRaises(ValueError):
                verify.verify(name, "0 skipped")
        self.assertEqual(verify.verify("ui", "# pass 15"), {"passed": 15})
        self.assertEqual(verify.verify("ui", "ℹ pass 14"), {"passed": 14})
        self.assertEqual(verify.verify("rust-test", "test result: ok. 4 passed"), {"rustTests": 4})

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
                      peerAnonymousRssKiB=16*8*1024)
        data = dict(lanes=16, simultaneousPrompts=16, receipts=16, waitingReview=16, statusReads=5,
                    touchedMiBPerPeer=8, sharedPool=True, memoryMode="injected", logicalAvailableMiB=7168,
                    cooldownProbe=dict(sent=0, claimIssued=False), spawns=dict(localACP=16), envelope=bounds)
        self.assertEqual(verify.verify("acp-16-8", json.dumps(data)), data)
        for name in ("acp-16-256", "acp-50-64"):
            with self.assertRaises(ValueError):
                verify.verify(name, json.dumps(data))
        for field in ({"peerAnonymousRssKiB": 1}, {"processTreeAddressCeilingMiB": 6145},
                      {"checkedHostAndPeers": 16}):
            with self.assertRaises(ValueError):
                verify.verify("acp-16-8", json.dumps(dict(data, envelope={**bounds, **field})))


if __name__ == "__main__":
    unittest.main()
