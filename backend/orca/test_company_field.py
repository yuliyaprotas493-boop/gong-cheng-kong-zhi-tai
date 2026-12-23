"""Separate host processes, ephemeral ledgers, no live calls."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_owner_evidence as fixture


class Field(unittest.TestCase):
    setUp = fixture.OwnerEvidence.setUp
    intake = fixture.OwnerEvidence.intake
    factory = fixture.OwnerEvidence.factory
    prompts = fixture.OwnerEvidence.prompts
    api = fixture.OwnerEvidence.api
    command = fixture.OwnerEvidence.command
    finish = fixture.OwnerEvidence.finish

    def cli(self, *args, fails=False):
        run = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("company_field.py")), *args],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 2 if fails else 0, run.stderr)
        self.assertNotIn(str(self.root), run.stdout + run.stderr)
        self.assertNotIn(self.goal, run.stdout + run.stderr)
        if fails:
            self.assertFalse(run.stdout)
        else:
            return json.loads(run.stdout)

    def begin(self):
        fixture.OwnerEvidence.begin(self)
        self.file = self.root / "cohort.json"
        args = ("freeze", self.path, self.file, "--minimum-answers", "20")
        self.cli(*args, "--a", fails=True)
        self.assertFalse(self.file.exists())
        info = self.cli(*args)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.pin = ("--manifest", info["manifest"])
        self.cli(*args, fails=True)
        self.assertFalse(info["live"])

    def test_cross_process_acceptance_and_audit(self):
        self.finish()
        args = ("evaluate", self.file, *self.pin)
        self.assertEqual(self.cli(*args)["completion"]["accepted"], 0)
        self.command("accept " + self.command("results")["token"] + " 仅本机模拟")
        audit = self.root / "audit.json"
        self.cli("template", self.file, audit, *self.pin)
        self.cli(*args, "--audit", audit, fails=True)
        data = json.loads(audit.read_text())
        row, = data["reviews"]
        row.update(source="fixture", baseline=["a"], incidents=dict.fromkeys(row["incidents"], 0))
        audit.write_text(json.dumps(data))
        report = self.cli(*args, "--audit", audit)
        self.assertEqual(report["completion"]["accepted"], 1)
        self.assertTrue(report["risk"]["clear"])
        self.assertFalse(report["passed"])
        data["manifest"] = "foreign"
        audit.write_text(json.dumps(data))
        self.cli(*args, "--audit", audit, fails=True)

    def test_pre_execution_audit_cannot_cover_later_signoff(self):
        original = self.begin
        audit = self.root / "early.json"
        def early():
            original()
            self.cli("template", self.file, audit, *self.pin)
            data = json.loads(audit.read_text())
            row, = data["reviews"]
            row.update(source="early", baseline=["a"], incidents=dict.fromkeys(row["incidents"], 0))
            audit.write_text(json.dumps(data))
        self.begin = early
        self.finish()
        self.command("accept " + self.command("results")["token"] + " 仅本机模拟")
        self.cli("evaluate", self.file, *self.pin, "--audit", audit, fails=True)
        self.cli("evaluate", self.file, *self.pin, "--auditx", audit, fails=True)

    def test_modified_snapshot_and_public_files_rejected(self):
        self.begin()
        args = ("evaluate", self.file, *self.pin)
        self.cli("evaluate", self.file, "--manifest", "foreign", fails=True)
        self.file.chmod(0o644)
        self.cli(*args, fails=True)
        self.file.chmod(0o600)
        raw = json.loads(self.file.read_text())
        raw["live"] = True
        self.file.write_text(json.dumps(raw))
        self.cli(*args, fails=True)
