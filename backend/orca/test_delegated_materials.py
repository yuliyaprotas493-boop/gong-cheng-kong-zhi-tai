"""Offline material leases, real intake, wakeup and revocation across processes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import delegated_goal
import delegated_materials as leases
import goal_intake
import goal_runner
import goal_wakeup as wake
from intent_entry import digest
import seat_files
import test_decision_host as fixture


class Materials(unittest.TestCase):
    factory = fixture.Chain.factory
    prompts = fixture.Chain.prompts

    def setUp(self):
        fixture.Chain.setUp(self)
        self.config = wake.read_config(self.path)
        self.policy_path.touch(mode=0o600)
        self.document = self.root / "secret.txt"
        self.document.touch(mode=0o600)
        self.document.write_text("private material")
        self.policy.update(source="local", context={"shared/a.txt": dict(
            path=str(self.document), sha256=hashlib.sha256(self.document.read_bytes()).hexdigest())})
        self.text = self.envelope["originalInput"]
        self.selection = {}
        self.envelope["contextFiles"] = {"shared/a.txt": self.document.read_text()}

    def write(self):
        self.rule["envelope"] = digest(self.envelope)
        self.policy_path.write_text(json.dumps(self.policy))

    def submit(self, command="commission"):
        return goal_intake.process(self.policy_path, command, self.text,
                                   factory=self.factory, **self.selection)

    def enroll(self):
        self.write()
        result = self.submit()
        self.assertEqual(result["state"], "enrolled")
        self.config = wake.read_config(self.path)
        self.row = self.config["goals"][0]
        self.bound = self.row["delegation"]
        self.assertEqual(wake.inspect_goal(self.config, self.row), "ready")
        self.assertEqual(len(self.prompts()), 1)
        self.assertNotIn("materialLease", str(self.prompts()))
        self.assertNotIn(str(self.document), str(self.prompts()))

    def advance(self):
        original = goal_runner.tick
        with patch.object(goal_runner, "tick", side_effect=lambda *a, **kw:
                          original(*a, **kw, factory=self.factory)):
            return wake.advance_goal(self.config, self.row, config_path=self.path)

    def blocked(self):
        count = len(self.prompts())
        self.assertEqual(wake.inspect_goal(self.config, self.row), "authorization_changed")
        self.assertEqual(self.advance()["actions"][0]["state"], "requires_recheck")
        self.assertEqual(len(self.prompts()), count)

    def test_context_change_and_restore_before_next_wakeup(self):
        self.enroll()
        self.document.write_text("changed")
        self.document.write_text("private material")
        self.blocked()
        with self.assertRaises(ValueError):
            self.submit()

    def test_recheck_before_send(self):
        self.enroll()
        def change(method):
            if method == "session/new":
                self.document.write_text("no longer authorized")
        self.hook = change
        self.advance()
        self.assertEqual(len(self.clients), 2)
        self.assertEqual(len(self.prompts()), 1)
        self.blocked()

    def test_explicit_revocation_from_separate_process(self):
        self.enroll()
        self.assertEqual(self.submit()["state"], "enrolled")
        subprocess.run([sys.executable, "-c",
                        "import sys, goal_wakeup as w; c=w.read_config(sys.argv[1]); "
                        "assert w.inspect_goal(c,c['goals'][0]) == 'ready'", str(self.path)],
                       check=True, cwd=Path(__file__).parent, timeout=8)
        subprocess.run([sys.executable, "delegated_materials.py", "revoke",
                        str(self.path), self.row["id"]], cwd=Path(__file__).parent, check=True, timeout=8)
        self.blocked()
        with self.assertRaises(ValueError):
            self.submit()
        self.assertEqual(len(self.prompts()), 1)

    def test_legacy_unbound_context_freezes(self):
        self.write()
        self.assertFalse(delegated_goal.permitted(self.config, self.rule, "work", self.envelope))
        result = delegated_goal.commission(self.path, "work", self.envelope, current=lambda:self.rule,
                                           factory=self.factory)
        self.assertEqual(result["state"], "needs_decision")
        self.assertFalse(self.clients)

    def test_unsafe_context_and_policy_are_rejected(self):
        self.write()
        for item in (self.document, self.policy_path):
            item.chmod(0o644)
            with self.assertRaises(ValueError):
                self.submit()
            item.chmod(0o600)
        with self.assertRaises(ValueError):
            leases.prepare(self.policy, self.policy, self.config, self.envelope, self.rule)
        self.assertFalse(self.clients)

    def mobile(self):
        key = "bing.1/mobile.txt"
        self.policy.pop("context")
        self.policy.update(source="mobile", mobileFiles=[key])
        attachments = {key:"mobile private text"}
        self.envelope["contextFiles"] = attachments.copy()
        self.text = json.dumps(dict(kind="orca.mobile-intake", version=1,
                                    originalInput=self.text, files=attachments))

    def test_mobile_preview_activation_and_policy_removal(self):
        self.mobile()
        self.write()
        preview = self.submit("plan")
        self.assertEqual(preview["state"], "mandate_ready")
        self.assertFalse(self.clients)
        self.assertEqual(self.submit("activate " + preview["digest"])["state"], "enrolled")
        self.enroll()
        self.assertNotIn("mobile private text", str(self.prompts()))
        self.advance()
        self.assertIn("mobile private text", str(self.prompts()[1]))
        self.policy["mobileFiles"] = []
        self.write()
        self.blocked()
        self.policy["mobileFiles"] = ["bing.1/mobile.txt"]
        self.write()
        self.blocked()

    def test_curated_files_only_to_selected_seat_and_deletion_blocks(self):
        self.mobile()
        for document, category in (("SOUL.md", "souls"), ("MEMORY.md", "memories")):
            content = "private " + document
            sha = seat_files._store_snapshot(self.config, "work", "bing.1", content.encode(), document)
            self.selection[category] = {"bing.1":sha}
            self.envelope["contextFiles"]["bing.1/"+document] = content
        self.enroll()
        self.assertNotIn("private SOUL.md", str(self.prompts()))
        self.advance()
        self.assertIn("private SOUL.md", str(self.prompts()[1]))
        self.assertIn("private MEMORY.md", str(self.prompts()[1]))
        location = seat_files.memory_path(self.config, "work", "bing.1", self.selection["souls"]["bing.1"], "SOUL.md")
        moved = location.rename(self.root/"retired")
        self.blocked()
        moved.rename(location)
        self.blocked()

    def test_local_memory_removed(self):
        value = b"seat notes"
        sha = seat_files._store_snapshot(self.config, "work", "bing.1", value)
        self.policy["memories"] = {"bing.1":sha}
        self.envelope["contextFiles"]["bing.1/MEMORY.md"] = value.decode()
        self.enroll()
        self.policy["memories"] = {}
        self.write()
        self.blocked()

    def test_scope_cannot_move(self):
        self.enroll()
        for move in (dict(subject="乙"), dict(project="其他项目"), dict(generation=3), dict(channel="other"), dict(cap=75)):
            with self.subTest(move), self.assertRaises(ValueError):
                leases.require_current(self.config, dict(self.bound, **move), self.envelope)
        self.assertEqual(wake.inspect_goal(self.config, self.row), "ready")

    def test_withdrawal_before_review_or_finalization_stops_wakeup(self):
        for ticks in (1, 2):
            case = Materials()
            self.addCleanup(case.doCleanups)
            case.setUp()
            with self.subTest(ticks=ticks):
                case.execute(ticks)
                leases.revoke(case.config, case.bound)
                self.assertEqual(wake.cycle(case.path)["state"], "idle")
                case.blocked()
                self.assertEqual(len(case.clients), ticks+1)

    def execute(self, ticks):
        sources, _, _, rev = fixture.cfg.snapshot(self.root, goal_runner.mr)
        sources["sources"].append(fixture.models.policy("cx", "codex", "review", "cx-model"))
        rev = fixture.cfg.change(self.root, goal_runner.mr, rev, sources=sources)
        fixture.cfg.change(self.root, goal_runner.mr, rev, seat="menxia.1",
                           bindings=[fixture.models.binding("cx", "codex", "cx-model")])
        book = fixture.prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=fixture.account.scope(self.db, self.envelope), capMicros=100)])
        fixture.account.configure(self.root, book, expected_revision=1)
        self.enroll()
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        self.behaviors = {}
        original = goal_runner.tick
        def simulate(*args, **kw):
            return original(*args, **kw, factory=lambda *a: fixture.review.GoalReviewTests.factory(self, *a))
        with patch.object(goal_runner, "tick", side_effect=simulate):
            for _ in range(ticks):
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed")

    def test_signoff_rechecks_material_after_owner_view(self):
        from channel_tasks import BlockedError, ChannelTasks
        self.execute(6)
        goal_id = self.row["id"]
        root = ChannelTasks(self.db).get_task(goal_id)
        proof = delegated_goal.evidence(self.config, self.row, root)
        self.assertTrue(proof["ready"])
        self.assertEqual(len(proof["checks"]), 2)
        leases.revoke(self.config, self.bound)
        with self.assertRaises(BlockedError):
            ChannelTasks(self.db).accept_goal(goal_id, expected_revision=root["revision"],
                                               evidence="owner", delegation_snapshot=proof["snapshot"])
        self.assertNotEqual(ChannelTasks(self.db).get_task(goal_id)["state"], "completed")

    def test_prepare_rejects_unproven_context_and_mismatched_request(self):
        self.envelope["contextFiles"]["bing.1/extra.txt"] = "unexpected"
        self.write()
        with self.assertRaises(ValueError):
            leases.prepare(self.policy_path, self.policy, self.config, self.envelope, self.rule)
        del self.envelope["contextFiles"]["bing.1/extra.txt"]
        self.write()
        with self.assertRaises(ValueError):
            leases.prepare(self.policy_path, self.policy, self.config, self.envelope,
                           dict(self.rule, request="wrong-request"))
        self.assertFalse(self.clients)

    def test_change_to_non_material_description_is_independent(self):
        self.enroll()
        self.policy["decision"]["culture"]["enabled"] = False
        self.write()
        self.assertEqual(wake.inspect_goal(self.config, self.row), "ready")
        self.document.chmod(0o644)
        self.blocked()
        self.document.chmod(0o600)
        self.blocked()
