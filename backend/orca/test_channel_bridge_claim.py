import multiprocessing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channel_tasks import ChannelTasks
from task_state_machine import ChannelTaskBridge, TaskStateMachine, ConflictError
import task_text as tt
import model_resources as mr


def claim_worker(db, sidecar, barrier, results, worker):
    bridge = ChannelTaskBridge(ChannelTasks(db), TaskStateMachine(sidecar))
    barrier.wait(timeout=10)
    task = bridge.claim_next(worker)
    results.put((task["id"], task["lease_token"]) if task else None)


class BridgeClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "channel-tasks.json"
        self.sidecar = self.root / "task-state.json"
        self.channel = ChannelTasks(self.db)
        self.channel.create_channel("team", "bing.1", members=["gong.1"], channel_id="team")
        self.task = self.channel.post_message("team", "original")
        self.id = self.task["id"]
        self.now = 100
        self.machine = TaskStateMachine(self.sidecar, now_fn=lambda: self.now, lease_sec=10)
        self.bridge = ChannelTaskBridge(self.channel, self.machine)

    def new_task(self, text="another"):
        return ChannelTasks(self.db).post_message("team", text)["id"]

    def claim(self):
        return self.bridge.claim_next("worker")

    def test_managed_task_is_not_legacy_dispatchable(self):
        self.bridge.import_channel_tasks()
        row = tt.run_task(self.db, self.root, self.id, seat="bing.1", action="research", expected_revision=self.task["revision"],
                          factory=lambda *_: self.fail("no configured model"))
        self.assertEqual(row["textExecution"]["status"], "resource_waiting")
        ChannelTasks(self.db).resume(self.id)
        other = self.new_task()
        claimed = self.claim()
        self.assertEqual(claimed["id"], other)
        node = self.machine.get(self.id)
        self.assertEqual((node["state"], node["waiting_reason"]), ("waiting", "external"))
        self.assertEqual(node["payload"]["managedTextStatus"], "resource_waiting")
        self.assertIsNone(node["lease_token"])

    def test_first_text_claim_generates_invocation_uuid(self):
        # 回归：channel_tasks 拆分后 goal 切片漏 import uuid，首次领单 NameError（2026-12-21 CI 实证）
        row = tt.run_task(self.db, self.root, self.id, seat="bing.1", action="research", expected_revision=self.task["revision"],
                          factory=lambda *_: self.fail("no configured model"))
        invocation = row["textExecution"]["invocation"]
        self.assertTrue(invocation.startswith("task-"))
        self.assertEqual(len(invocation), len("task-") + 32)
        int(invocation[len("task-"):], 16)  # uuid hex 可解析
        self.assertEqual(row["textExecution"]["status"], "resource_waiting")

    def test_approval_blocked_head_does_not_block_other_task(self):
        self.channel.add_attention("approval", "approve", task_id=self.id)
        other = self.new_task()
        self.bridge.set_priority(self.id, 99)
        self.assertEqual(self.claim()["id"], other)
        self.assertEqual(self.machine.get(self.id)["payload"]["channelBlockedReason"], "approval_or_ancestor")

    def test_approval_resolution_releases_original_queue(self):
        item = self.channel.add_attention("approval", "approve", task_id=self.id)
        self.assertIsNone(self.claim())
        ChannelTasks(self.db).decide_approval(item["id"], True)
        self.assertEqual(self.claim()["id"], self.id)

    def test_paused_ancestor_blocks_child_claim(self):
        self.channel.start(self.id)
        child = self.channel.delegate(self.id, "gong.1", "child")["id"]
        self.channel.pause(self.id)
        self.assertIsNone(self.claim())
        self.assertEqual(self.machine.get(child)["payload"]["channelBlockedReason"], "approval_or_ancestor")

    def test_paused_ancestor_fences_previously_claimed_child(self):
        self.channel.start(self.id)
        child = self.channel.delegate(self.id, "gong.1", "child")["id"]
        claim = self.claim()
        self.assertEqual(claim["id"], child)
        ChannelTasks(self.db).pause(self.id)
        for command in (lambda: self.bridge.heartbeat(child, claim["lease_token"]),
                        lambda: self.bridge.complete(child, "late", claim["lease_token"])):
            with self.assertRaises(ConflictError):
                command()
        self.assertEqual(self.machine.get(child)["payload"]["channelBlockedReason"], "approval_or_ancestor")
        self.assertEqual(ChannelTasks(self.db).get_task(child)["state"], "running")

    def test_standalone_claim_cannot_take_channel_mirror(self):
        self.bridge.import_channel_tasks()
        self.assertIsNone(self.machine.claim_next("worker"))
        standalone = self.machine.add_task("standalone", priority=100)
        self.assertEqual(self.claim()["id"], self.id)
        self.assertEqual(self.machine.claim_next("other")["id"], standalone["id"])

    def test_claim_revision_and_lease_are_required_for_completion(self):
        claimed = self.claim()
        token = claimed["lease_token"]
        self.assertEqual(claimed["payload"]["channelClaimRevision"], ChannelTasks(self.db).get_task(self.id)["revision"])
        for wrong in (None, "wrong"):
            with self.assertRaises(ConflictError):
                self.bridge.complete(self.id, "late", wrong)
        self.assertEqual(self.bridge.complete(self.id, "ok", token)["state"], "completed")
        with self.assertRaises(ConflictError):
            self.bridge.complete(self.id, "late", token)
        self.assertEqual(ChannelTasks(self.db).get_task(self.id)["result"], "ok")

    def test_reassigned_task_cannot_accept_previous_lease(self):
        old = self.claim()
        ChannelTasks(self.db).reassign(self.id, "gong.1")
        with self.assertRaises(ConflictError):
            self.bridge.complete(self.id, "late", old["lease_token"])
        new = self.claim()
        self.assertEqual(new["owner"], "gong.1")
        self.assertNotEqual(new["lease_token"], old["lease_token"])
        with self.assertRaises(ConflictError):
            self.bridge.fail(self.id, "late", old["lease_token"])
        self.assertEqual(self.bridge.complete(self.id, "new", new["lease_token"])["result"], "new")

    def test_partial_claim_is_not_replayed(self):
        with patch.object(self.machine, "claim_next", return_value=None):
            with self.assertRaisesRegex(ConflictError, "needs reconciliation"):
                self.claim()
        self.assertEqual(ChannelTasks(self.db).get_task(self.id)["state"], "running")
        self.assertEqual(self.machine.get(self.id)["waiting_reason"], "external")
        other = self.new_task()
        self.assertEqual(self.claim()["id"], other)

    def test_expired_mirror_is_not_automatically_requeued(self):
        old = self.claim()
        self.now += 11
        self.assertEqual(self.machine.recover(), [self.id])
        self.assertEqual(self.machine.get(self.id)["waiting_reason"], "external")
        self.assertIsNone(self.claim())
        with self.assertRaises(ConflictError):
            self.bridge.complete(self.id, "late", old["lease_token"])
        self.assertEqual(ChannelTasks(self.db).get_task(self.id)["state"], "running")

    def test_projection_updates_owner_revision_and_is_idempotent(self):
        self.bridge.import_channel_tasks()
        self.bridge.set_priority(self.id, 8)
        claimed = self.claim()
        self.machine.record_step(self.id, "keep", {"value": 1}, lease_token=claimed["lease_token"])
        ChannelTasks(self.db).reassign(self.id, "gong.1")
        self.assertEqual(self.bridge.import_channel_tasks()["synced"], [self.id])
        node = self.machine.get(self.id)
        self.assertEqual((node["owner"], node["priority"], node["steps"]["keep"]["result"]), ("gong.1", 8, {"value": 1}))
        before = self.sidecar.read_bytes()
        self.assertEqual(self.bridge.import_channel_tasks()["synced"], [])
        self.assertEqual(self.sidecar.read_bytes(), before)

    def test_missing_channel_task_is_not_dispatched(self):
        self.bridge.import_channel_tasks()
        # Simulate host ledger loss, not deletion by the bridge.
        self.db.unlink()
        self.assertIsNone(self.claim())
        node = self.machine.get(self.id)
        self.assertEqual(node["payload"]["channelBlockedReason"], "channel_task_missing")
        self.assertEqual(node["waiting_reason"], "external")

    def test_two_process_bridge_claims_are_serialized(self):
        other = self.new_task()
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        ps = [ctx.Process(target=claim_worker, args=(self.db, self.sidecar, barrier, results, w)) for w in ("a", "b")]
        try:
            for p in ps:
                p.start()
            for p in ps:
                p.join(15)
                self.assertEqual(p.exitcode, 0)
            claims = [results.get(timeout=2), results.get(timeout=2)]
            self.assertCountEqual([r[0] for r in claims], [self.id, other])
            self.assertNotEqual(claims[0][1], claims[1][1])
            self.assertTrue(all(t["state"] == "running" for t in ChannelTasks(self.db).list_tasks()))
        finally:
            for p in ps:
                if p.is_alive():
                    p.terminate()
                    p.join()
            results.close()


if __name__ == "__main__":
    unittest.main()
