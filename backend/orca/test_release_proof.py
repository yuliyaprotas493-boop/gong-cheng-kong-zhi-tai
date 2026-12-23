"""Read-time withdrawal and retirement, changed receipts and interrupted enrollment."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks, BlockedError
import delegated_materials
import goal_planner
import goal_web
import goal_wakeup as wake
import mobile_goal
import owner_brief
import plan_proof
import seat_files
import task_text
import test_delegated_materials as materials
import test_goal_material_lifecycle as fixed
import test_owner_evidence as proof


class ReleaseProof(unittest.TestCase):
    def prepare(self, fixture):
        case = fixture()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def ready(self):
        c = self.prepare(fixed.MaterialLifecycle)
        for key in ("a", "b"):
            c.approve(key)
            c.tick()
        root = ChannelTasks(c.db).get_task(c.id)
        row = dict(id=c.id, authorizationDigest=wake.authorization_digest(c.db, root), autoReview=False, repairLimit=0)
        path = c.root / "wake.json"
        path.write_text(json.dumps(dict(version=1, db=str(c.db), dataDir=str(c.root), goals=[row])))
        return c, path, lambda cmd: goal_web.dispatch(path, None, dict(action="command", id=c.id, command=cmd))

    def test_fixed_inspection_rechecks_live_materials(self):
        c = self.prepare(fixed.MaterialLifecycle)
        root = ChannelTasks(c.db).get_task(c.id)
        row = dict(id=c.id, authorizationDigest=wake.authorization_digest(c.db, root), autoReview=True, repairLimit=0)
        path = c.root / "wake.json"
        cfg = dict(version=1, db=str(c.db), dataDir=str(c.root), goals=[row])
        path.write_text(json.dumps(cfg))
        self.assertEqual(wake.inspect_goal(cfg, row), "ready")
        c.memory.withdraw(c.scope, "task")
        before = c.db.read_bytes()
        self.assertEqual(wake.inspect_goal(cfg, row), "authorization_changed")
        with patch.object(wake, "advance_goal") as advance:
            self.assertEqual(wake.cycle(path, advance=advance)["state"], "idle")
            advance.assert_not_called()
        self.assertEqual(c.db.read_bytes(), before)

    def test_receipt_changed_while_projecting_owner_views(self):
        c = self.prepare(proof.OwnerEvidence)
        c.finish()
        store = ChannelTasks(c.db)
        step = store.get_task(c.goal)["goalContract"]["stepIds"]["a"]
        run = store.get_task(step)["textExecution"]
        for marker in (run, run["autoReview"]):
            path = goal_planner.receipt_path(c.root, marker)
            saved = path.read_bytes()
            for action in ("detail", "status", "sync"):
                with self.subTest(action=action, receipt=marker["invocation"]):
                    target, attr = (owner_brief, "project") if action == "detail" else (mobile_goal, "_status")
                    original = getattr(target, attr)
                    def change(*args, **kwargs):
                        result = original(*args, **kwargs)
                        path.write_text(json.dumps(dict(json.loads(saved), output="changed")))
                        return result
                    try:
                        with patch.object(target, attr, side_effect=change), self.assertRaisesRegex(ValueError, "evidence changed"):
                            if action == "detail":
                                c.api(action)
                            else:
                                c.command(action)
                        c.check_views("blocked", False)
                    finally:
                        path.write_bytes(saved)
                    self.assertTrue(c.api("detail")["status"]["canAccept"])

    def test_revoke_before_return_or_curated_snapshot_publication(self):
        for command in ("results", "files", "remember"):
            with self.subTest(command=command):
                c, path, run = self.ready()
                view = run("results")
                self.assertEqual(len(view["results"]), 2)
                target, attr = (seat_files, "download") if command == "files" else (task_text, "read_output")
                original = getattr(target, attr)
                task = c.task("a")
                sha = task["textExecution"]["outputDigest"]
                if command == "remember":
                    run("accept " + view["token"] + " owner confirmation in local test")
                    command += " a " + sha
                def revoke(*args):
                    result = original(*args)
                    if target is seat_files or args[1]["id"] == c.ids["a"]:
                        c.memory.withdraw(c.scope, "task")
                    return result
                with patch.object(target, attr, side_effect=revoke), self.assertRaisesRegex(ValueError, "material grant"):
                    run(command)
                with self.assertRaises(FileNotFoundError):
                    seat_files.read_memory(wake.read_config(path), "work", task["owner"], sha)

    def test_hidden_delegated_draft_never_appears_in_manual_queue(self):
        c = self.prepare(materials.Materials)
        c.write()
        with patch.object(wake, "activate_plan", side_effect=RuntimeError("lost enrollment")), self.assertRaises(RuntimeError):
            c.submit()
        rid = c.envelope["requestId"]
        record = goal_planner.read_record(ChannelTasks(c.db), rid)
        digest = goal_planner.proposal(c.root, record)["proposalDigest"]
        c.document.write_text("withdrawn")
        before = c.db.read_bytes()
        def dispatch(action, **kw):
            return goal_web.dispatch(c.path, c.policy_path, dict(action=action, **kw))
        self.assertEqual(dispatch("proposals"), {"items": [], "dismissed": []})
        with self.assertRaises(ValueError):
            dispatch("proposal_source", request=rid)
        for action in ("proposal_dismiss", "proposal_restore", "enroll"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                dispatch(action, request=rid, digest=digest)
        self.assertEqual(before, c.db.read_bytes())

    def test_lease_can_be_withdrawn_during_pause_without_regrant(self):
        c = self.prepare(materials.Materials)
        c.enroll()
        c.bound["mode"] = "pause"
        c.path.write_text(json.dumps(c.config))
        with self.assertRaises(ValueError):
            delegated_materials.revoke(c.config, dict(c.bound, subject="another user"))
        subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("delegated_materials.py")),
                        "revoke", str(c.path), c.row["id"]], timeout=12, check=True)
        c.bound["mode"] = "execute"
        c.path.write_text(json.dumps(c.config))
        c.blocked()
        self.assertEqual(len(c.prompts()), 1)

    def test_ordinary_goal_status_does_not_invite_signature_for_changed_review(self):
        import goal_runner
        import test_goal_review
        c = self.prepare(test_goal_review.GoalReviewTests)
        for _ in range(6):
            c.tick()
        root = ChannelTasks(c.db).get_task(c.id)
        row = dict(id=c.id, authorizationDigest=wake.authorization_digest(c.db, root), autoReview=True, repairLimit=0)
        config = c.root / "wake.json"
        config.write_text(json.dumps(dict(version=1, db=str(c.db), dataDir=str(c.root), goals=[row])))
        path = goal_planner.receipt_path(c.root, c.task("b")["textExecution"]["autoReview"])
        receipt = json.loads(path.read_bytes())
        def run(command):
            return goal_web.dispatch(config, None, dict(action="command", id=c.id, command=command))
        for changed in (False, True, False):
            path.write_text(json.dumps(dict(receipt, output=receipt["output"] + (" " if changed else ""))))
            phase = "blocked" if changed else "waiting_user_acceptance"
            self.assertEqual(goal_runner.status(c.db, c.id)["phase"], phase)
            self.assertEqual(run("status")["phase"], phase)
            self.assertEqual(run("sync")["status"]["phase"], phase)
            self.assertEqual(goal_web.dispatch(config, None, dict(action="detail", id=c.id))["status"]["phase"], phase)
            self.assertEqual(len(run("results")["results"]), 0 if changed else 2)

        original = owner_brief.project
        def change(*args):
            result = original(*args)
            path.write_text(json.dumps(dict(receipt, output="changed")))
            return result
        with patch.object(owner_brief, "project", side_effect=change), self.assertRaisesRegex(ValueError, "evidence changed"):
            goal_web.dispatch(config, None, dict(action="detail", id=c.id))
        self.assertEqual(run("status")["phase"], "blocked")

    def test_account_totals_must_reconcile_before_signoff(self):
        import spend_account
        c = self.prepare(proof.OwnerEvidence)
        c.finish()
        ready = c.command("results")
        self.assertTrue(ready["verified"])
        for field in ("held", "spent"):
            with self.subTest(field=field):
                with spend_account._connection(c.root, write=True) as db:
                    db.execute(f"UPDATE balance SET {field}={field}+1")
                c.check_views("blocked", False)
                with self.assertRaises(ValueError):
                    c.command("accept " + ready["token"] + " test only")
                with spend_account._connection(c.root, write=True) as db:
                    db.execute(f"UPDATE balance SET {field}={field}-1")
                self.assertEqual(ready, c.command("results"))

    def test_unsealed_planning_response_is_not_recertified_after_crash(self):
        c = self.prepare(materials.Materials)
        c.write()
        with patch.object(plan_proof, "publish", side_effect=OSError("after response")), self.assertRaises(OSError):
            c.submit()
        with self.assertRaisesRegex(BlockedError, "planning receipt"):
            c.submit()
        self.assertEqual(len(c.prompts()), 1)
        self.assertFalse(wake.read_config(c.path)["goals"])

    def test_unproven_planning_receipt_cannot_start_work(self):
        c = self.prepare(materials.Materials)
        c.enroll()
        record = goal_planner.read_record(ChannelTasks(c.db), c.envelope["requestId"])
        path = goal_planner.receipt_path(c.root, record)
        original = path.read_bytes()
        before = c.db.read_bytes()
        altered = dict(json.loads(original), dispatchGeneration="unexpected-planning-generation")
        path.write_text(json.dumps(altered))
        c.blocked()
        self.assertEqual(c.db.read_bytes(), before)
        self.assertEqual(len(c.prompts()), 1)
        path.write_bytes(original)
        self.assertEqual(wake.inspect_goal(c.config, c.row), "ready")
        self.assertEqual(c.advance()["actions"][0]["receiptStatus"], "review_required")
        self.assertEqual(len(c.prompts()), 2)

    def test_signed_lease_binds_entire_planning_worker_and_review_receipts(self):
        c = self.prepare(proof.OwnerEvidence)
        c.finish()
        ready = c.command("results")
        self.assertTrue(ready["canAccept"])
        accept = "accept " + ready["token"] + " local-test"
        store = ChannelTasks(c.db)
        root = store.get_task(c.goal)
        record = goal_planner.read_record(store, c.envelope["requestId"])
        run = store.get_task(root["goalContract"]["stepIds"]["a"])["textExecution"]
        for marker in (record, run, run["autoReview"]):
            path = goal_planner.receipt_path(c.root, marker)
            original = path.read_bytes()
            receipt = json.loads(original)
            changes = (dict(action="unknown"), dict(dispatchGeneration="0" * 64),
                       dict(attempts=[dict(a, platform="other") for a in receipt["attempts"]]),
                       dict(attempts=[dict(a, sessionId="other") for a in receipt["attempts"]]))
            for change in changes:
                with self.subTest(stage=receipt["action"], field=next(iter(change))):
                    path.write_text(json.dumps(dict(receipt, **change)))
                    result = c.command("results")
                    self.assertFalse(result["verified"] or result["results"] or result["canAccept"])
                    self.assertNotEqual(result["token"], ready["token"])
                    with self.assertRaises((ValueError, BlockedError)):
                        c.command(accept)
            path.write_bytes(original)
            self.assertEqual(ready, c.command("results"))
        c.command(accept)
        plan = goal_planner.receipt_path(c.root, record)
        plan.write_text(json.dumps(dict(json.loads(plan.read_text()), action="unknown")))
        c.check_views("user_accepted", False, ready["evidenceSnapshot"])
