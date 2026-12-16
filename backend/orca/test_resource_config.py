import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import model_resources as mr
import resource_config as cfg
from test_model_resources import policy, binding, Fake


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sources = {"version": 1, "sources": [policy("oc", "opencode", "pool", "oc/model"), policy("cx", "codex", "pool2", "cx-model")]}
        self.routes = [binding("oc", "opencode", "oc/model"), binding("cx", "codex", "cx-model")]
        self.rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=self.sources)

    def bind(self):
        self.rev = cfg.change(self.root, mr, self.rev, seat="bing.1", bindings=self.routes)
        return self.rev

    def test_transaction_preserves_profiles_and_fixed_roles(self):
        reg = mr.org.load_or_initialize(self.root)
        reg["seats"]["bing.1"].update(profileRef="old-profile", displayName="研究员", notes="keep")
        mr.atomic_json(self.root / "organization.json", reg)
        self.rev = cfg.snapshot(self.root, mr)[3]
        self.bind()
        result = cfg.snapshot(self.root, mr)[1]
        self.assertEqual(len(result["seats"]), 14)
        v = result["seats"]["bing.1"]
        self.assertEqual((v["profileRef"], v["displayName"], v["notes"]), ("old-profile", "研究员", "keep"))
        self.assertEqual(v["bindings"], self.routes)
        self.assertEqual(v["actions"], ["implement", "research"])
        self.assertEqual((self.root / "organization.json").stat().st_mode & 0o777, 0o600)

    def test_stale_edit_conflicts(self):
        rev = self.rev
        self.bind()
        with self.assertRaisesRegex(ValueError, "configuration_conflict"):
            cfg.change(self.root, mr, rev, seat="gong.1", bindings=self.routes)
        self.assertEqual(cfg.snapshot(self.root, mr)[3], self.rev)

    def test_concurrent_edit_single_winner(self):
        def edit(seat):
            try:
                cfg.change(self.root, mr, self.rev, seat=seat, bindings=self.routes)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(edit, ["bing.1", "gong.1"])), 1)

    def test_removed_source_requires_explicit_unbinding(self):
        self.bind()
        original = (self.root / "model-sources.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "source_missing"):
            cfg.change(self.root, mr, self.rev, sources={"version": 1, "sources": []})
        self.assertEqual((self.root / "model-sources.json").read_bytes(), original)

    def test_invalid_model_bounds_and_unknown_seat_rejected(self):
        for routes in [[{**self.routes[0], "model": "not-allowed"}], [{**self.routes[0], "minEffort": "high", "maxEffort": "low"}], [{**self.routes[0], "platform": "Codex"}]]:
            with self.assertRaises(ValueError):
                cfg.change(self.root, mr, self.rev, seat="bing.1", bindings=routes)
        with self.assertRaises(ValueError):
            cfg.change(self.root, mr, self.rev, seat="fake", bindings=self.routes)
        self.assertEqual(cfg.snapshot(self.root, mr)[3], self.rev)

    def test_status_distinguishes_configuration_cooldown_and_unknown(self):
        self.bind()
        now = 1000
        def status():
            s = cfg.status(self.root, mr, now=lambda: now)
            return next(v for v in s["seats"] if v["id"] == "bing.1")["routes"], s
        self.assertEqual(status()[0][0]["status"], "unverified")
        report = mr.discover(cfg.snapshot(self.root, mr)[2], lambda source, cwd: Fake(source))
        report.update(generatedAt=now, sourceRevision=cfg.revision(self.sources, {}))
        mr.atomic_json(self.root / "model-resources-live.json", report)
        self.assertEqual(status()[0][0]["status"], "configuration_read")
        mr.atomic_json(self.root / "resource-pools/pool.json", {"until": now + 1})
        self.assertEqual(status()[0][0]["status"], "cooling")
        self.assertFalse(status()[1]["billingVerified"])
        self.assertFalse(status()[1]["promptVerified"])
        now += 901
        self.assertFalse(status()[1]["catalogFresh"])
        self.assertEqual(status()[0][0]["status"], "unverified")
        (self.root / "resource-pools/pool.json").write_text("broken")
        self.assertEqual(status()[0][0]["status"], "unknown")

    def test_discovery_invalidated_by_source_change_not_seat_edit(self):
        index = cfg.snapshot(self.root, mr)[2]
        report = mr.discover(index, lambda source, cwd: Fake(source))
        report.update(generatedAt=100, sourceRevision=cfg.revision(self.sources, {}))
        mr.atomic_json(self.root / "model-resources-live.json", report)
        self.bind()
        self.assertTrue(cfg.status(self.root, mr, now=lambda: 100)["catalogFresh"])
        self.sources["sources"][0]["funding"] = "subscription"
        cfg.change(self.root, mr, self.rev, sources=self.sources)
        self.assertFalse(cfg.status(self.root, mr, now=lambda: 100)["catalogFresh"])

    def test_cli_roundtrip_no_model_calls(self):
        def cli(*args):
            p = subprocess.run([sys.executable, mr.__file__, "--data-dir", str(self.root), *args], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        r = cli("config-show")
        self.assertEqual(len(r["seats"]), 14)
        file = self.root / "routes.json"
        file.write_text(json.dumps(self.routes))
        self.assertTrue(cli("set-bindings", "--seat", "bing.1", "--expected-revision", r["revision"], "--input", str(file))["saved"])
        self.assertEqual(cli("status")["sourceCount"], 2)
        self.assertTrue((self.root / "resource-status-live.json").exists())
        self.assertFalse((self.root / "resource-receipts").exists())


if __name__ == "__main__":
    unittest.main()
