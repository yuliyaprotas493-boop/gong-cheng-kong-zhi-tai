import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import muse_update as updater
import muse_duties as duties


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_old_actions_only(self):
        cfg = duties.resource_config
        mr = duties.runner.mr
        sources, registry, _, _ = cfg.snapshot(self.root, mr)
        for seat in ("gong.1", "gong.2", "xing.1"):
            registry["seats"][seat]["actions"].pop()
        registry["seats"]["hu.1"]["displayName"] = "原有户部"
        before = json.dumps(registry).encode()
        path = self.root / "organization.json"
        path.write_bytes(before)
        old = cfg.revision(sources, registry)
        for _ in range(2):
            new = mr.org.load_or_initialize(self.root)
        self.assertEqual(new["seats"]["hu.1"]["displayName"], "原有户部")
        self.assertEqual(new["seats"]["hu.1"]["bindings"], [])
        self.assertEqual([p.read_bytes() for p in self.root.glob("organization.before-*")], [before])
        self.assertTrue(duties.compatible(self.root, old, False))
        self.assertFalse(duties.compatible(self.root, old, True))
        new["agentPool"]["maxConcurrent"] = 2
        path.write_text(json.dumps(new))
        self.assertFalse(duties.compatible(self.root, old, False))

    def test_fast_forward_and_local_edits(self):
        git = updater.git
        main = self.root / "source"
        main.mkdir()
        git(main, "init", "-b", "main")
        def commit(value):
            (main / "rules").write_text(value)
            git(main, "add", "rules")
            git(main, "-c", "user.name=fixture", "-c", "user.email=test@example.org", "commit", "-m", value)
        commit("old")
        local = self.root / "host"
        git(self.root, "clone", str(main), str(local))
        commit("new")
        with self.assertRaises(ValueError):
            updater.update(local)
        with patch.object(updater, "ORIGINS", {str(main)}):
            self.assertEqual(updater.update(local), git(main, "rev-parse", "HEAD"))
            self.assertEqual((local / "rules").read_text(), "new")
            updater.update(local)
            (local / "rules").write_text("custom")
            commit("future")
            with self.assertRaises(ValueError):
                updater.update(local)
            self.assertEqual((local / "rules").read_text(), "custom")

    def test_offline_reuses_installed_version(self):
        import subprocess
        import sys
        args = ["muse_update.py", "--data-dir", str(self.root)]
        failure = subprocess.CalledProcessError(128, ["git", "fetch"])
        with patch.object(sys, "argv", args), patch.object(updater, "update", side_effect=failure):
            updater.main()
        self.assertTrue((self.root / "organization.json").exists())
