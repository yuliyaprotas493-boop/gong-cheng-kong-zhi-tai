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

    def _fixed(self):
        import intent_entry
        contract = dict(self.contract, requestId="fixed")
        authorization = intent_entry.Grant(self.source.owner, self.source.project, self.source.ledger,
                                           "work", intent_entry.digest(contract), 1, int(contract["expiresAt"])+1)
        _, root = intent_entry.submit(self.db, "work", contract, subject=self.source.owner,
                                     project=self.source.project, generation=1, mode="execute", grant=authorization)
        self.id = root["id"]
        self.grant = replace(self.grant, goal_id=self.id, snapshot=self.snapshot())
        self.assertEqual(self.session()["instruction"], contract["steps"][0]["instruction"])

    def test_fixed_contract_rejects_relabelled_project(self):
        self._fixed()
        self.source = replace(self.source, project="foreign")
        self.grant = replace(self.grant, source=self.source)
        with self.assertRaises(PermissionError):
            self.session()

    def test_fixed_contract_requires_original_generation(self):
        self._fixed()
        other = replace(self.grant, generation=2)
        with self.assertRaisesRegex(PermissionError, "source changed"):
            self.session(grant=other, current=lambda: other)
        for generation in (True, 1.0, 2, None):
            with self.subTest(generation=generation):
                store = runner.ChannelTasks(self.db)
                goal = store._data["tasks"][self.id]["goalContract"]
                if generation is None:
                    del goal["intentGeneration"], goal["intentBinding"]
                else:
                    goal["intentGeneration"] = generation
                store.save()
                # Even a fresh permit for the altered snapshot cannot replace the source grant.
                permit = replace(self.grant, snapshot=self.snapshot(), generation=2 if generation == 2 else 1)
                with self.assertRaisesRegex(PermissionError, "source changed"):
                    self.session(grant=permit, current=lambda: permit)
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

    def test_pending_review_blocks_otherwise_ready_sibling(self):
        import review_execution
        contract = dict(self.contract, requestId="parallel", steps=[
            dict(step, dependsOn=[]) for step in self.contract["steps"]])
        store = runner.ChannelTasks(self.db)
        root = store.create_goal("work", contract)
        self.id, self.ids = root["id"], root["goalContract"]["stepIds"]
        self.tick(limit=1)
        for state in ("claimed", "reconciliation_required"):
            store = runner.ChannelTasks(self.db)
            review_execution.save_marker(store, self.task("a"), {"status": state})
            self.grant = replace(self.grant, goal_id=self.id, snapshot=self.snapshot(), step="b")
            with self.assertRaisesRegex(ValueError, "recover existing review"):
                self.session()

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
        invocation = self.task("a")["textExecution"]["invocation"]
        path = self.root / "resource-receipts" / (invocation + ".json")
        original = path.read_bytes()
        path.write_text(json.dumps(dict(json.loads(original), output="changed")))
        with self.assertRaisesRegex(PermissionError, "unverified source evidence"):
            self.session()
        self.assertEqual(self.tick(limit=1)["actions"][0]["state"], "requires_recheck")
        self.assertEqual(len(self.clients), 1)
        self.assertFalse(self.task("b").get("textExecution"))
        path.write_bytes(original)
        self.tick(limit=1)
        with self.assertRaises(PermissionError):
            self.session()
        self.assertEqual(len(self.clients), 2)


class DelegatedHandoff(unittest.TestCase):
    session = Handoff.session
    snapshot = Handoff.snapshot

    def setUp(self):
        import test_delegated_goal
        self.host = test_delegated_goal.Mandate()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        self.id = self.host.commission()["goalId"]
        self.db = self.host.db
        self.path = self.host.path
        self.config = json.loads(self.path.read_text())
        self.row = self.config["goals"][0]
        rule = self.row["delegation"]
        self.source = Endpoint(rule["subject"], rule["project"], rule["ledger"], "machine", "old")
        self.target = Endpoint("乙", "独立项目", str(self.host.root / "other.json"), "new", "new")
        self.now = int(time.time())
        self.grant = Grant(self.source, self.target, self.id, "a", self.snapshot(), rule["generation"],
                           self.now + 90, enrollment_id=self.row["enrollmentId"])

    def test_lost_source_balance_blocks_transfer_before_any_dependency(self):
        import spend_account
        self.assertEqual(self.session()["instruction"], "A")
        with spend_account._connection(self.host.root, write=True) as db:
            self.assertGreater(spend_account._balance(db)["held"], 0)
            db.execute("UPDATE balance SET held=0")
        with self.assertRaisesRegex(PermissionError, "unverified source evidence"):
            self.session()

    def test_source_scope_and_read_only_session(self):
        before = self.db.read_bytes()
        result = self.session()
        self.assertEqual(result["instruction"], "A")
        self.assertFalse({"project", "ledger", "subject", "cap", "families", "originalInput"} & result.keys())
        for spoof in (replace(self.source, project="other"), replace(self.source, owner="乙")):
            self.source = spoof
            self.grant = replace(self.grant, source=spoof)
            with self.assertRaises(PermissionError):
                self.session()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(self.host.prompts()), 1)

    def test_delegation_clock_and_stale_enrollment(self):
        for changed in (dict(expires=self.host.rule["expires"] + 1), dict(generation=2),
                        dict(enrollment_id=None), dict(enrollment_id="f"*32)):
            other = replace(self.grant, **changed)
            with self.assertRaises(PermissionError):
                self.session(grant=other, current=lambda: other)
        with patch("time.time", return_value=self.host.rule["expires"]), self.assertRaises(PermissionError):
            self.session(peer_time=self.host.rule["expires"])
        self.row["enrollmentId"] = "a"*32
        self.path.write_text(json.dumps(self.config))
        with self.assertRaises(PermissionError):
            self.session()

    def test_interrupted_or_revoked_during_read(self):
        def disconnected():
            raise ConnectionError("untrusted endpoint")
        with self.assertRaisesRegex(PermissionError, "authorization unavailable"):
            self.session(current=disconnected)
        self.assertEqual(self.session()["instruction"], "A")
        calls = []
        def revoke():
            calls.append(1)
            if len(calls) == 2:
                self.config["goals"] = []
                self.path.write_text(json.dumps(self.config))
            return self.grant
        with self.assertRaisesRegex(PermissionError, "delegation unavailable"):
            self.session(current=revoke)
        self.assertEqual(len(calls), 2)
        self.host.commission()
        with self.assertRaises(PermissionError):
            self.session()
        self.assertEqual(len(self.host.prompts()), 1)


if __name__ == "__main__":
    unittest.main()
