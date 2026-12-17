import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import model_resources as mr
import resource_config as cfg
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError, RevisionConflictError
from test_model_resources import Fake, policy, binding


class TaskTextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "channel-tasks.json"
        store = ChannelTasks(self.db)
        store.create_channel("research", "bing.1", instructions="保留原目标", members=["gong.1"], channel_id="work")
        self.id = store.post_message("work", "研究原始需求")["id"]
        sources = {"version": 1, "sources": [policy("oc", "opencode", "pool-a", "oc/model"), policy("cx", "codex", "pool-b", "cx-model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        self.routes = [binding("oc", "opencode", "oc/model"), binding("cx", "codex", "cx-model")]
        cfg.change(self.root, mr, rev, seat="bing.1", bindings=self.routes)
        self.clients = []
        self.behaviors = {}
        self.hook = None

    def current(self):
        return ChannelTasks(self.db).get_task(self.id)

    def factory(self, source, cwd):
        client = Fake(source, self.behaviors.get(source["id"]))
        self.clients.append(client)
        original = client.call
        def call(method, params, timeout):
            if self.hook:
                self.hook(method, params)
            return original(method, params, timeout)
        client.call = call
        return client

    def prompts(self):
        return [p for c in self.clients for m, p in c.calls if m == "session/prompt"]

    def run_task(self, **kw):
        args = {"seat": "bing.1", "action": "research", "expected_revision": self.current()["revision"], "factory": self.factory, **kw}
        return tt.run_task(self.db, self.root, self.id, **args)

    def review(self, **kw):
        task = self.current()
        args = {"reviewer": "menxia.1", "output_digest": task["textExecution"]["outputDigest"], "approved": True,
                "evidence": "local test attestation", "expected_revision": task["revision"], **kw}
        return tt.review_task(self.db, self.root, self.id, **args)

    def finalize(self, revision=None):
        return tt.finalize_task(self.db, self.root, self.id, expected_revision=revision or self.current()["revision"])

    def test_model_output_requires_review_and_explicit_finalization(self):
        row = self.run_task()
        self.assertEqual(row["state"], "waiting")
        self.assertEqual(row["textExecution"]["status"], "review_required")
        self.assertIsNone(row["result"])
        prompt = json.loads(self.prompts()[0]["prompt"][0]["text"])
        self.assertEqual(prompt, {"channelBrief": "保留原目标", "instruction": "研究原始需求"})
        for f in (lambda: ChannelTasks(self.db).start(self.id), lambda: ChannelTasks(self.db).complete(self.id), self.finalize, self.run_task):
            with self.assertRaises(BlockedError):
                f()
        self.assertEqual(self.review()["textExecution"]["status"], "review_recorded")
        self.assertEqual(self.current()["state"], "waiting")
        final = self.finalize()
        self.assertEqual((final["state"], final["result"]), ("completed", "reply"))
        with self.assertRaises(BlockedError):
            self.finalize()
        self.assertEqual(len(self.prompts()), 1)

    def test_wrong_seat_action_and_stale_revision_no_call(self):
        for kw in ({"seat": "gong.1", "action": "implement"}, {"action": "deploy"}, {"expected_revision": None}, {"expected_revision": 999}):
            with self.assertRaises((BlockedError, RevisionConflictError)):
                self.run_task(**kw)
        self.assertEqual(self.clients, [])
        self.assertNotIn("textExecution", self.current())

    def test_approval_blocks_task_before_launch(self):
        store = ChannelTasks(self.db)
        item = store.add_attention("approval", "approval", task_id=self.id)
        with self.assertRaises(BlockedError):
            self.run_task()
        self.assertEqual(self.clients, [])
        store.decide_approval(item["id"], True)
        self.assertEqual(self.run_task()["textExecution"]["status"], "review_required")

    def test_resource_wait_reuses_invocation(self):
        for source in ("oc", "cx"):
            self.behaviors[source] = {"preflight": {"code": 429}}
        row = self.run_task()
        inv = row["textExecution"]["invocation"]
        self.assertEqual(row["textExecution"]["status"], "resource_waiting")
        self.assertEqual(self.prompts(), [])
        for path in (self.root / "resource-pools").glob("*.json"):
            path.unlink()
        self.behaviors = {}
        row = self.run_task()
        self.assertEqual(row["textExecution"]["invocation"], inv)
        self.assertEqual(row["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_preflight_fallback_one_prompt(self):
        self.behaviors["oc"] = {"preflight": {"code": 429}}
        row = self.run_task()
        self.assertEqual(row["textExecution"]["status"], "review_required")
        self.assertEqual([c.source["id"] for c in self.clients], ["oc", "cx"])
        self.assertEqual(len(self.prompts()), 1)

    def test_prompt_outcome_unknown_never_retries(self):
        self.behaviors["oc"] = {"raise_after_prompt": True}
        row = self.run_task()
        self.assertEqual(row["textExecution"]["status"], "reconciliation_required")
        with self.assertRaises(BlockedError):
            self.run_task()
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(len(self.clients), 1)

    def test_reuses_completed_receipt_after_task_update_crash(self):
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.run_task()
        old = self.current()
        self.assertEqual(old["state"], "running")
        self.assertEqual(self.run_task()["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(self.current()["textExecution"]["invocation"], old["textExecution"]["invocation"])

    def test_missing_prior_receipt_is_not_permission_to_replay(self):
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.run_task()
        inv = self.current()["textExecution"]["invocation"]
        (self.root / "resource-receipts" / (inv + ".json")).unlink()
        row = self.run_task()
        self.assertEqual(row["textExecution"]["status"], "reconciliation_required")
        self.assertEqual(row["textExecution"]["reconciliationReason"], "receipt_missing")
        self.assertEqual(len(self.prompts()), 1)

    def test_pause_before_prompt_refuses_transmission(self):
        def hook(method, params):
            if method == "session/new":
                ChannelTasks(self.db).pause(self.id)
        self.hook = hook
        result = self.run_task()
        self.assertEqual(result["state"], "stale_receipt")
        self.assertEqual(self.prompts(), [])
        self.assertEqual(self.current()["state"], "paused")
        ChannelTasks(self.db).resume(self.id)
        with self.assertRaises(BlockedError):
            self.run_task()

    def test_pause_during_prompt_retains_receipt_but_not_task_success(self):
        def hook(method, params):
            if method == "session/prompt":
                ChannelTasks(self.db).pause(self.id)
        self.hook = hook
        result = self.run_task()
        self.assertEqual(result["state"], "stale_receipt")
        self.assertEqual(result["receiptState"], "completed")
        self.assertEqual(self.current()["state"], "paused")
        self.assertIsNone(self.current()["result"])
        ChannelTasks(self.db).resume(self.id)
        with self.assertRaises(BlockedError):
            self.run_task()
        self.assertEqual(len(self.prompts()), 1)

    def test_configuration_change_before_prompt_fails_closed(self):
        def hook(method, params):
            if method == "session/new":
                rev = cfg.snapshot(self.root, mr)[3]
                cfg.change(self.root, mr, rev, seat="bing.1", bindings=[], emergency_revoke=True)
        self.hook = hook
        row = self.run_task()
        self.assertEqual(row["textExecution"]["status"], "resource_waiting")
        self.assertEqual(self.prompts(), [])
        self.assertEqual(len(self.clients), 1)

    def test_review_rejects_self_wrong_digest_and_unqualified_reviewer(self):
        self.run_task()
        for kw in ({"reviewer": "bing.1"}, {"reviewer": "gong.1"}, {"output_digest": "wrong"}, {"evidence": ""}, {"approved": "true"}):
            with self.assertRaises(BlockedError):
                self.review(**kw)
        self.assertEqual(self.current()["textExecution"]["status"], "review_required")
        self.assertEqual(self.review(approved=False)["state"], "paused")
        with self.assertRaises(BlockedError):
            self.finalize()

    def test_modified_receipt_and_changed_brief_block_acceptance(self):
        row = self.run_task()
        self.review()
        p = self.root / "resource-receipts" / (row["textExecution"]["invocation"] + ".json")
        original = p.read_text()
        receipt = json.loads(original)
        receipt["output"] = "tampered"
        mr.atomic_json(p, receipt)
        with self.assertRaises(BlockedError):
            self.finalize()
        p.write_text(original)
        ChannelTasks(self.db).update_channel("work", instructions="changed brief")
        with self.assertRaises(BlockedError):
            self.finalize()

    def test_wrong_resource_directory_cannot_replay(self):
        self.behaviors = {"oc": {"preflight": {"code": 429}}, "cx": {"preflight": {"code": 429}}}
        self.run_task()
        with self.assertRaises(BlockedError):
            tt.run_task(self.db, self.root / "other", self.id, seat="bing.1", action="research", expected_revision=self.current()["revision"], factory=self.factory)
        self.assertEqual(self.prompts(), [])

    def test_cli_unbound_task_uses_existing_ledger(self):
        rev = cfg.snapshot(self.root, mr)[3]
        cfg.change(self.root, mr, rev, seat="bing.1", bindings=[], emergency_revoke=True)
        p = subprocess.run([sys.executable, tt.__file__, "--db", str(self.db), "--data-dir", str(self.root), "run", self.id,
                            "--seat", "bing.1", "--action", "research", "--expected-revision", str(self.current()["revision"])], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["textExecution"]["status"], "resource_waiting")
        self.assertEqual(self.current()["state"], "waiting")


if __name__ == "__main__":
    unittest.main()
