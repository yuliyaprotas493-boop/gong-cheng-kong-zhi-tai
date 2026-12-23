"""Negative end-to-end checks for proof changes and alternate owner entry points."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from channel_tasks import ChannelTasks
import delegated_materials
import engineering_artifact
import goal_runner
import goal_web
import goal_wakeup
import task_text
import test_delegated_materials as materials
import test_goal_material_lifecycle as fixed
import test_owner_evidence as proof


class Authority(unittest.TestCase):
    def prepare(self, fixture):
        case = fixture()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def test_expired_receipt_cannot_prompt_signature(self):
        c = self.prepare(proof.OwnerEvidence)
        c.finish(mismatch=True)
        self.assertEqual(goal_runner.status(c.db, c.goal)["phase"], "blocked")
        c.check_views("blocked", False)

    def test_changed_reservation_cannot_be_signed_on_restart(self):
        c = self.prepare(proof.OwnerEvidence)
        c.finish()
        snapshot = c.check_views("waiting_user_acceptance", True)
        self.assertEqual(goal_runner.status(c.db, c.goal)["phase"], "waiting_user_acceptance")
        path = next((c.root / "resource-receipts").glob("task-*.json"))
        before = path.read_bytes()
        item = json.loads(before)
        item["budget"]["reservedMicros"] += 1
        path.write_text(json.dumps(item))
        self.assertEqual(goal_runner.status(c.db, c.goal)["phase"], "blocked")
        c.check_views("blocked", False)
        command = "accept " + snapshot["token"] + " temporary-test"
        result = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("mobile_goal.py")),
                                 str(c.path), c.goal, c.row["authorizationDigest"], "--owner"],
                                env=dict(os.environ, SSH_ORIGINAL_COMMAND=command),
                                capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("acceptanceEvidence", ChannelTasks(c.db).get_task(c.goal)["goalContract"])
        path.write_bytes(before)
        cfg = goal_wakeup.read_config(c.path)
        cfg["goals"][0]["acceptedCostMicros"] = 10
        c.path.write_text(json.dumps(cfg))
        self.assertEqual(snapshot, c.command("results"))
        c.command(command)
        c.check_views("user_accepted", True, snapshot["evidenceSnapshot"])

    def request(self, root, task):
        return dict(action="review_artifact", id=root["id"], step=task["goalStep"]["key"],
                    revision=task["revision"], digest=task["textExecution"]["outputDigest"])

    def test_revoked_fixed_review_artifact_and_during_read(self):
        c = self.prepare(fixed.MaterialLifecycle)
        root = ChannelTasks(c.db).get_task(c.id)
        row = dict(id=c.id, authorizationDigest=goal_wakeup.authorization_digest(c.db, root),
                   autoReview=False, repairLimit=0)
        path = c.root / "wake.json"
        path.write_text(json.dumps(dict(version=1, db=str(c.db), dataDir=str(c.root), goals=[row])))
        body = self.request(root, c.task("a"))
        self.assertEqual(goal_web.dispatch(path, None, body)["output"], "reply")
        read = task_text.read_output
        def revoke(*args):
            output = read(*args)
            c.memory.withdraw(c.scope, "task")
            return output
        with patch.object(task_text, "read_output", side_effect=revoke):
            with self.assertRaisesRegex(ValueError, "material grant"):
                goal_web.dispatch(path, None, body)
        with self.assertRaisesRegex(ValueError, "material grant"):
            goal_web.dispatch(path, None, body)

    def test_no_downgrade_to_manual_review(self):
        c = self.prepare(materials.Materials)
        c.execute(1)
        store = ChannelTasks(c.db)
        root = store.get_task(c.row["id"])
        task = store.get_task(root["goalContract"]["stepIds"]["a"])
        delegated_materials.revoke(c.config, c.bound)
        for key in ("delegation", "approvedPlan"):
            c.row.pop(key)
        c.path.write_text(json.dumps(c.config))
        with self.assertRaisesRegex(ValueError, "delegation changed"):
            goal_web.dispatch(c.path, c.policy_path, self.request(root, task))

    def test_text_only_delegation_never_materializes_code(self):
        c = self.prepare(materials.Materials)
        c.execute(3)
        store = ChannelTasks(c.db)
        root = store.get_task(c.row["id"])
        task = store.get_task(root["goalContract"]["stepIds"]["a"])
        materializer = Mock(side_effect=AssertionError("unapproved engineering materialization"))
        for revoke in (False, True):
            if revoke:
                delegated_materials.revoke(c.config, c.bound)
            with self.assertRaisesRegex(ValueError, "text-only"):
                engineering_artifact.from_task(c.db, c.root, task["id"], task["revision"],
                    task["textExecution"]["outputDigest"], None, None, None, None, materializer=materializer)
        materializer.assert_not_called()
