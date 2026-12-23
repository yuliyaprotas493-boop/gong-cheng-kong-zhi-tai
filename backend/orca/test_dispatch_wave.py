"""Exercise committed state, retries, revocations and recovery without a provider."""
from concurrent.futures import ThreadPoolExecutor
import gc
import json
import os
import sys
import threading
import unittest
from unittest.mock import patch
import weakref

import dispatch_wave as dw
import test_elastic_schedule as suite
from channel_tasks import BlockedError, ChannelTasks, RevisionConflictError

tt = dw.tt
mr = dw.mr
POLICY = dict(suite.LIMITS, poolSlots={"pool": 4})


class WaveTests(unittest.TestCase):
    setup_pool = suite.Elastic.setup_pool
    create = suite.Elastic.create
    factory = suite.Elastic.factory
    task = suite.Elastic.task
    prompts = suite.Elastic.prompts
    tick = suite.Elastic.tick

    def setUp(self):
        suite.Elastic.setUp(self)
        self.setup_pool(4, shared=True)
        self.store = ChannelTasks(self.db)
        self.wave = dw.DispatchWave(self.db, self.root, self.store, None, self.ids.values())
        self.generation = dw.fence.snapshot(self.root, mr, dw.cfg)[3]

    def claim(self, key, *, block=False):
        task_id = self.ids[key]
        revision = self.store.get_task(task_id)["revision"]

        def begin(store, valid):
            self.assertTrue(valid)
            result = store.begin_text(task_id, seat="bing.1", action="research", effort="min",
                scope=tt.scope_of(self.root), expected_revision=revision, allow_subscription=False,
                dispatch_generation=self.generation)
            if block:
                raise BlockedError("reject after mutation")
            return result

        return dw._Request("claim", self.generation, task_id, begin)

    def run_group(self, *requests):
        self.wave._perform(requests, "claim", self.generation)

    def test_one_publication_rollback_sibling_and_individual_events(self):
        a, b, c = self.claim("s0"), self.claim("s1", block=True), self.claim("s2")
        baseline = self.store._data["mobile_events"][self.id]["seq"]
        with patch.object(self.store, "save", wraps=self.store.save) as save:
            self.run_group(a, b, c)
            self.assertEqual(save.call_count, 1)
        self.assertIsInstance(b.error, BlockedError)
        self.assertIsNone(a.error)
        self.assertIsNone(c.error)
        fresh = ChannelTasks(self.db)
        self.assertEqual(fresh.get_task(self.id)["goalContract"]["dispatchCount"], 2)
        self.assertNotIn("textExecution", fresh.get_task(b.task_id))
        events = fresh._data["mobile_events"][self.id]["events"]
        self.assertEqual({e["taskId"] for e in events if e["seq"] > baseline},
                         {self.id, a.task_id, c.task_id})
        self.assertNotEqual(a.result[0]["textExecution"]["invocation"],
                            c.result[0]["textExecution"]["invocation"])

    def test_cas_retries_only_still_authorized_children(self):
        a, b = self.claim("s0"), self.claim("s1")
        publish = self.store.save
        calls = []

        def conflict():
            if not calls:
                ChannelTasks(self.db).pause(a.task_id)
            calls.append(True)
            publish()

        with patch.object(self.store, "save", conflict):
            self.run_group(a, b)
        self.assertEqual(len(calls), 2)
        self.assertIsInstance(a.error, RevisionConflictError)
        self.assertIsNone(b.error)
        self.assertEqual(self.task("s0")["state"], "paused")
        self.assertEqual(self.task("s1")["state"], "running")
        self.assertEqual(self.store.get_task(self.id)["goalContract"]["dispatchCount"], 1)

    def test_approval_raised_while_waiting_for_configuration_fence(self):
        a = self.claim("s0")
        self.run_group(a)
        task, prompt = a.result
        started = threading.Event()
        original = mr.lock

        def announce(path):
            if path == self.root / ".organization.lock":
                started.set()
            return original(path)

        def authorize(store):
            return store.text_authorized(a.task_id, "bing.1", task["textExecution"]["invocation"],
                                         task["revision"], prompt)

        with ThreadPoolExecutor(max_workers=1) as executor, patch.object(mr, "lock", announce):
            with original(self.root / ".organization.lock"):
                result = executor.submit(self.wave.call, "authorize", a.task_id, authorize, self.generation)
                self.assertTrue(started.wait(3))
                ChannelTasks(self.db).add_attention("approval", "owner review", task_id=a.task_id)
            with self.assertRaises(RevisionConflictError):
                result.result(timeout=3)

    def test_resource_replaced_during_check_even_with_identical_bytes(self):
        original = ChannelTasks.text_authorized
        config = self.root / "organization.json"
        fired = threading.Event()

        def check(store, *args):
            valid = original(store, *args)
            replacement = self.root / (args[0] + ".new")
            replacement.write_bytes(config.read_bytes())
            replacement.replace(config)
            fired.set()
            return valid

        with patch.object(ChannelTasks, "text_authorized", check):
            self.tick(elastic=POLICY)
        self.assertTrue(fired.is_set())
        self.assertEqual(self.prompts(), [])

    def test_owner_cancels_while_check_is_in_progress_no_prompt(self):
        original = ChannelTasks.text_authorized
        fired = threading.Event()

        def grant_then_revoke(store, *args):
            valid = original(store, *args)
            if valid and not fired.is_set():
                fired.set()
                ChannelTasks(self.db).cancel(self.id)
            return valid

        with patch.object(ChannelTasks, "text_authorized", grant_then_revoke):
            self.tick(elastic=POLICY)
        self.assertTrue(fired.is_set())
        self.assertEqual(len(self.prompts()), 0)
        self.assertEqual(ChannelTasks(self.db).get_task(self.id)["state"], "cancelled")

    def test_cancel_does_not_wait_behind_a_dispatch_or_keep_the_ledger_alive(self):
        task_id = self.ids["s0"]
        probe = self.wave.cancellations.probe(task_id)
        self.assertFalse(probe())
        started = threading.Event()
        released = threading.Event()

        def inspect(store):
            started.set()
            self.assertTrue(released.wait(4))
        with ThreadPoolExecutor(max_workers=2) as executor:
            other = executor.submit(self.wave.call, "inspect", self.ids["s1"], inspect)
            try:
                self.assertTrue(started.wait(3))
                ChannelTasks(self.db).cancel(task_id)
                self.assertTrue(executor.submit(probe).result(timeout=2))
            finally:
                released.set()
            other.result(timeout=2)
        ref = weakref.ref(self.store)
        del self.wave, self.store
        gc.collect()
        self.assertIsNone(ref())
        self.assertTrue(probe())

    def test_cancel_checks_content_not_live_objects_or_mtime(self):
        task_id = self.ids["s0"]
        probe = self.wave.cancellations.probe(task_id)
        self.store._data["tasks"][task_id]["state"] = "cancelled"
        self.assertFalse(probe())
        original = self.db.read_bytes()
        stamp = self.db.stat()
        data = json.loads(original)
        data["tasks"][task_id]["state"] = "broken"
        invalid = (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()
        self.assertEqual(len(original), len(invalid))
        self.db.write_bytes(invalid)
        os.utime(self.db, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "cancellation"):
            probe()
        self.db.write_bytes(original)
        self.assertFalse(probe())

    def test_configuration_rewritten_same_bytes_must_fence_receipt(self):
        a = self.claim("s0")
        self.run_group(a)
        task = a.result[0]
        config = self.root / "organization.json"
        temp = self.root / "new"
        temp.write_bytes(config.read_bytes())
        temp.replace(config)
        updated = self.wave.receive(task, {"seat": "bing.1", "output": "private",
            "state": "completed", "invocation": task["textExecution"]["invocation"],
            "dispatchGeneration": self.generation})
        self.assertEqual(updated["textExecution"]["reconciliationReason"], "authority_changed")
        self.assertNotIn("outputDigest", self.task("s0")["textExecution"])

    def test_storage_failure_no_send_and_releases_capacity(self):
        with patch.object(type(self.store._store), "commit", side_effect=OSError("not persisted")):
            self.tick(elastic=POLICY)
        self.assertEqual(self.prompts(), [])
        self.assertEqual(ChannelTasks(self.db).get_task(self.id)["goalContract"]["dispatchCount"], 0)
        self.assertEqual(self.tick(elastic=POLICY)["dispatchCount"], 4)
        self.assertEqual(len(self.prompts()), 4)

    def test_uncertain_directory_sync_does_not_permit_submission(self):
        module = sys.modules[type(self.store._store).__module__]
        with patch.object(module, "sync_directory", side_effect=OSError("sync interrupted")):
            self.tick(elastic=POLICY)
        self.assertEqual(self.prompts(), [])
        self.assertTrue(all(self.task(key)["textExecution"]["status"] == "claimed" for key in self.ids))
        self.tick(elastic=POLICY)
        self.assertEqual(self.prompts(), [])
        for key in self.ids:
            self.assertEqual(self.task(key)["textExecution"]["reconciliationReason"], "receipt_missing")

    def test_recover_completed_receipts_after_interrupted_batch(self):
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError("process loss")):
            with self.assertRaisesRegex(RuntimeError, "process loss"):
                self.tick(elastic=POLICY)
        self.assertEqual(len(self.prompts()), 4)
        self.assertTrue(all(self.task(key)["textExecution"]["status"] == "claimed" for key in self.ids))
        self.tick(elastic=POLICY)
        recovered = self.tick(elastic=POLICY)
        self.assertEqual(recovered["dispatchCount"], 4)
        self.assertEqual([s["state"] for s in recovered["steps"]], ["review_required"]*4)
        self.assertEqual(len(self.prompts()), 4)

    def test_rollback_and_custom_guard_keep_legacy_behavior(self):
        args = self.db, self.root, self.store
        self.assertIsNone(dw.for_batch(*args, lambda: True, list(self.ids.values())))
        self.assertIsNone(dw.for_batch(*args, None, [self.ids["s0"]]))
        with patch.dict(os.environ, CONSOLE_WAVE_LEDGER="0"):
            self.assertIsNone(dw.for_batch(*args, None, list(self.ids.values())))
            self.assertEqual(self.tick(elastic=POLICY)["dispatchCount"], 4)
        self.assertEqual(len(self.prompts()), 4)


if __name__ == "__main__":
    unittest.main()
