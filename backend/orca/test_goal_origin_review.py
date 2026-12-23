"""Isolated files, fake credentials, no runtime or model dependencies for inspection."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import goal_origin_review as review


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "private-ledger.json"
        self.wake = self.root / "private-config.json"
        self.rows = []
        self.data = dict(schema_version=1, counters={}, channels={}, attention={}, tasks={}, goalPlanning={})
        self.cfg = dict(version=1, goals=self.rows, db=str(self.db), dataDir=str(self.root))
        self.private = "PRIVATE_甲_研究"
        self.now = 1000

    def add(self, name, **attrs):
        key = self.private + name
        envelope = dict(requestId=key, originalInput=self.private, expiresAt=self.now+200)
        contract = dict(envelope, steps=[dict(key="a")])
        goal = dict(version=1, contract=contract, digest=review._digest(contract),
                    stepIds={"a":key+"_child"}, **attrs)
        self.data["tasks"][key] = dict(id=key, goalContract=goal, channel_id=self.private, state="waiting")
        self.data["tasks"][key+"_child"] = dict(root=key)
        return key, goal

    def bound(self):
        key, goal = self.add("bound")
        envelope = dict(goal["contract"])
        del envelope["steps"]
        rule = dict(subject=self.private, project=self.private, channel=self.private, generation=1, mode="execute",
                    ledger=str(self.db), root=str(self.root), request=key, expires=self.now+200,
                    envelope=review._digest(envelope, ascii_only=True))
        binding = dict(subject=rule["subject"], project=rule["project"], generation=1,
                       config=str(self.wake), digest=review._digest(rule, ascii_only=True))
        goal["delegationBinding"] = binding
        goal["planningReceiptDigest"] = "2" * 64
        self.data["goalPlanning"][key] = dict(delegationBinding=binding, planningReceiptDigest="2"*64)
        row = dict(id=key, delegation=rule, approvedPlan=goal["digest"], autoReview=True,
                   authorizationDigest=review._digest([str(self.db), key, self.private, 1, envelope]))
        self.rows.append(row)
        return key, goal, row

    def save(self):
        self.db.write_text(json.dumps(self.data))
        self.wake.write_text(json.dumps(self.cfg))

    def contents(self):
        return {f.name: (f.stat().st_mtime_ns, f.stat().st_ino, f.read_bytes())
                for f in self.root.iterdir()}

    def inspect(self, wake=True):
        self.save()
        before = self.contents()
        result = review.inventory(self.db, self.wake if wake else None, now=self.now)
        self.assertEqual(before, self.contents())
        self.assertTrue(result["staticOnly"])
        for secret in (self.private, str(self.root)):
            self.assertNotIn(secret, json.dumps(result, ensure_ascii=False))
        return result

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(Path(review.__file__).resolve()), *args],
                              cwd=self.root, capture_output=True, text=True, timeout=5)

    def test_cli_is_read_only_with_redacted_output(self):
        key, _, _ = self.bound()
        self.save()
        before = self.contents()
        stamp = self.root.stat().st_mtime_ns
        proc = self.cli("--db", str(self.db), "--wake", str(self.wake))
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(proc.stderr)
        self.assertEqual(before, self.contents())
        self.assertEqual(stamp, self.root.stat().st_mtime_ns)
        row, = json.loads(proc.stdout)["items"]
        self.assertEqual(row["fingerprint"], review.fingerprint(self.db, key))
        for token in (self.private, str(self.root), self.wake.name, self.db.name):
            self.assertNotIn(token, proc.stdout)
        self.assertEqual(len(row["actions"]), len(row["reasons"]))

    def test_ambiguous_ordinary_and_fixed_controls(self):
        self.add("unplanned")
        self.add("fixed", intentOwner="a"*64)
        _, goal = self.add("fixed-current", intentOwner="b"*64, originKind="fixed", intentChannel=self.private,
                           intentGeneration=1)
        goal["intentBinding"] = review._digest([str(self.db), self.private, goal["digest"], "b"*64, 1, None])
        self.add("materials", intentOwner="c"*64, intentMaterials=dict(token="f"*64))
        key, _ = self.add("old")
        self.data["goalPlanning"][key] = {}
        self.data["goalPlanning"]["not_started"] = {}
        key, _ = self.add("current", originKind="manual")
        self.data["goalPlanning"][key] = dict(originKind="manual")
        self.rows.append(dict(id=self.private+"retired"))
        result = self.inspect()
        self.assertEqual(result["summary"], dict(total=8, needsReview=5, byReason=dict(
            manual=2, fixed=1, legacy_fixed_unproven=1, fixed_materials=1,
            legacy_plan_ambiguous=2, orphan_enrollment=1, planning_only=1)))

    def test_bound_status_without_loading_credentials(self):
        _, _, row = self.bound()
        self.assertEqual(self.inspect(False)["items"][0]["reasons"], ["delegated_unchecked"])
        self.assertEqual(self.inspect()["items"][0]["reasons"], ["delegated_bound"])
        row["delegation"]["project"] = "another"
        self.assertIn("delegated_changed", self.inspect()["items"][0]["reasons"])
        row["delegation"]["mode"] = "pause"
        self.assertIn("delegated_paused", self.inspect()["items"][0]["reasons"])
        self.rows.clear()
        self.assertEqual(self.inspect()["items"][0]["reasons"], ["delegated_unenrolled"])

    def test_missing_or_mismatched_planning_receipt_is_a_separate_hold(self):
        key, goal, _ = self.bound()
        goal["planningReceiptDigest"] = "3"*64
        self.assertIn("planning_receipt_unproven", self.inspect()["items"][0]["reasons"])
        del goal["planningReceiptDigest"], self.data["goalPlanning"][key]["planningReceiptDigest"]
        self.assertIn("planning_receipt_unproven", self.inspect()["items"][0]["reasons"])

    def test_unproven_materials_and_old_acceptance(self):
        key, goal, row = self.bound()
        self.data["tasks"][key]["state"] = "completed"
        goal["acceptanceEvidence"] = self.private
        goal["acceptanceSnapshot"] = "3"*64
        goal["contract"]["contextFiles"] = {"shared/a.md": self.private}
        goal["digest"] = review._digest(goal["contract"])
        result = self.inspect()
        self.assertIn("delegated_materials_unproven", result["items"][0]["reasons"])
        self.assertIn("acceptance_unproven", result["items"][0]["reasons"])
        goal["acceptancePlanSnapshot"] = "a"*64
        self.assertIn("acceptance_recorded", self.inspect()["items"][0]["reasons"])

    def test_old_ranking_generation_and_uncertain_call(self):
        key, goal = self.add("cost")
        self.rows.append(dict(id=key, acceptedCostMicros=20))
        child = self.data["tasks"][goal["stepIds"]["a"]]
        child["textExecution"] = dict(status="review_recorded", autoReview=dict(dispatchGeneration="a"*64))
        self.assertIn("ranking_receipt_review", self.inspect()["items"][0]["reasons"])
        goal["originKind"] = "manual"
        self.assertNotIn("ranking_receipt_review", self.inspect()["items"][0]["reasons"])
        child["textExecution"]["status"] = "claimed"
        self.assertIn("unfinished_receipt", self.inspect()["items"][0]["reasons"])

    def test_invalid_inputs_do_not_create_or_repair_ledgers(self):
        self.cfg["db"] = self.private
        self.save()
        broken = self.root / self.private
        broken.write_text('{"tasks": {}, "tasks": {}}')
        missing = self.root / (self.private + "-missing")
        link = self.root / "link"
        link.symlink_to(self.db)
        before = self.contents()
        for args in [("--db", str(missing)), ("--db", str(broken)), ("--db", str(link)),
                     ("--db", str(self.db), "--wake", str(self.wake)), ("--unknown", self.private)]:
            with self.subTest(args):
                proc = self.cli(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(proc.stdout)
                self.assertNotIn(self.private, proc.stderr)
                self.assertNotIn(str(self.root), proc.stderr)
                self.assertEqual(self.contents(), before)
        self.assertFalse(missing.exists())

    def test_concurrent_change_rejected(self):
        self.add("state")
        self.save()
        read = review._read
        def changed(path, stamps):
            result = read(path, stamps)
            self.db.write_text(self.db.read_text() + " ")
            return result
        with patch.object(review, "_read", side_effect=changed), self.assertRaises(ValueError):
            review.inventory(self.db)
