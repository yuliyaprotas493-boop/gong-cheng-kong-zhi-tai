"""Local fault simulation. No remote connection or remote write authority."""
from dataclasses import replace
import json
import time
import unittest
from unittest.mock import patch

import goal_runner as runner
from organization_handoff import Endpoint, Grant, open_session
import test_goal_runner as goals


class Handoff(unittest.TestCase):
    create = goals.GoalRunnerTests.create
    tick = goals.GoalRunnerTests.tick
    factory = goals.GoalRunnerTests.factory
    approve = goals.GoalRunnerTests.approve
    task = goals.GoalRunnerTests.task

    def setUp(self):
        goals.GoalRunnerTests.setUp(self)
        self.contract.update(originalInput="PRIVATE_HISTORY", authorizationRef="PRIVATE_AUTH",
                             contextFiles={"shared/report.txt": "PRIVATE_FILE"})
        self.create()
        self.source = Endpoint("a", "source", str(self.db.resolve()), "machine", "old-model")
        self.target = Endpoint("b", "target", str((self.root / "b.json").resolve()), "new", "new-model")
        self.now = int(time.time())
        self.grant = Grant(self.source, self.target, self.id, "a", self.snapshot(), 1, self.now + 120)

    def snapshot(self):
        return runner.status(self.db, self.id)["planSnapshot"]

    def session(self, **changes):
        context = dict(source=self.source, target=self.target, grant=self.grant,
                       current=lambda: self.grant, peer_time=self.now)
        return open_session(self.db, **{**context, **changes})

    def test_fresh_session_no_private_history_or_billing(self):
        before = self.db.read_bytes()
        first, second = self.session(), self.session()
        self.assertNotEqual(first.pop("session"), second.pop("session"))
        self.assertEqual(first, second)
        self.assertNotIn("PRIVATE", json.dumps(first))
        self.assertEqual(set(first), {"version", "action", "instruction", "boundaries",
                                      "acceptance", "expires", "evidence"})
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.clients)

    def test_restore_partition_and_clock(self):
        for field in ("owner", "project", "ledger", "environment", "model"):
            other = replace(self.target, **{field: getattr(self.target, field) + "2"})
            with self.assertRaises(PermissionError):
                self.session(target=other)
        for current in (None, replace(self.grant, generation=2)):
            with self.assertRaises(PermissionError):
                self.session(current=lambda: current)
        for clock in (self.now - 600, self.now + 600):
            with self.assertRaises(PermissionError):
                self.session(peer_time=clock)
        self.grant = replace(self.grant, expires=self.now)
        with self.assertRaises(PermissionError):
            self.session()

    def test_recover_before_replacing_model_and_ignore_late_receipt(self):
        with patch.object(runner.ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                self.tick(limit=1)
        self.grant = replace(self.grant, snapshot=self.snapshot())
        with self.assertRaisesRegex(ValueError, "recover existing evidence"):
            self.session()
        claim = self.task("a")
        receipt = json.loads(next((self.root / "resource-receipts").glob("*.json")).read_text())
        self.assertEqual(self.tick(limit=1)["actions"][0]["action"], "ready_recover")
        before = self.db.read_bytes()
        for late in (receipt, dict(receipt, dispatchGeneration="obsolete")):
            result = runner.tt.apply_receipt(self.db, claim, late, root=self.root)
            self.assertEqual(result["state"], "stale_receipt")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(self.clients), 1)

    def test_copied_ledger_is_not_the_authority(self):
        from pathlib import Path
        copy = Path(self.target.ledger)
        copy.write_bytes(self.db.read_bytes())
        with self.assertRaises(PermissionError):
            open_session(copy, source=self.source, target=self.target, grant=self.grant,
                         current=lambda: self.grant, peer_time=self.now)

    def test_revocation_during_assembly(self):
        grants = iter((self.grant, None))
        with self.assertRaises(PermissionError):
            self.session(current=lambda: next(grants))

    def test_only_verified_dependencies_no_replay(self):
        self.tick(limit=1)
        with self.assertRaises(PermissionError):
            self.session()
        self.grant = replace(self.grant, snapshot=self.snapshot(), step="b")
        with self.assertRaises(ValueError):
            self.session()
        self.approve("a")
        self.tick(limit=1)
        self.grant = replace(self.grant, snapshot=self.snapshot())
        with self.assertRaises(PermissionError):
            self.session()
        digest = self.task("a")["textExecution"]["outputDigest"]
        self.grant = replace(self.grant, evidence=(("a", digest),))
        self.assertEqual(self.session()["evidence"], [{"digest": digest, "text": "reply"}])
        self.tick(limit=1)
        with self.assertRaises(PermissionError):
            self.session()
        self.assertEqual(len(self.clients), 2)


if __name__ == "__main__":
    unittest.main()
