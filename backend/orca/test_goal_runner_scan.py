"""Run real goal_runner against isolated ledger and execution boundaries."""
import copy
import hashlib
import importlib.util
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


class ChannelError(Exception):
    pass


class RunnerScanTests(unittest.TestCase):
    def setUp(self):
        self.reads = 0
        self.calls = []
        self.root = {"id": "g", "state": "waiting", "revision": 1,
                     "goalContract": {"version": 1, "originKind": "manual", "digest": "digest", "dispatchCount": 0,
                                      "contract": {"expiresAt": time.time()+3600, "maxDispatches": 100}, "stepIds": {}}}
        self.tasks = {}
        self.on_read = lambda: None
        outer = self

        class Store:
            @classmethod
            def goal_view(cls, db, goal_id):
                return cls(db)

            def __init__(self, db):
                outer.reads += 1
                outer.on_read()
                self.root = copy.deepcopy(outer.root)
                self.tasks = copy.deepcopy(outer.tasks)

            def get_task(self, key):
                return self.root if key == "g" else self.tasks[key]

            def _require_unblocked_ancestry(self, task):
                if self.root["state"] == "paused":
                    raise ChannelError("paused")

            def text_input(self, key):
                return "original"

        gc = SimpleNamespace(digest=lambda _: "digest", validate=lambda *_: None,
            allows_subscription=lambda contract: contract.get("allowSubscription") is True,
            active_plan_children=lambda store, root: list(store.tasks.values()),
            plan_snapshot=lambda *_: "snapshot", repair_blocker=lambda *_: "not eligible",
            accepted=lambda task: task["state"] == "completed",
            launch_blocker=lambda store, task: ("goal_or_dependency_unverified" if any(store.tasks[k]["state"] != "completed" for k in task.get("deps", [])) else None))
        channels = ModuleType("channels")
        channels.goal_contract = gc
        self.mr = SimpleNamespace(lock=lambda _: nullcontext(), open_client=lambda *_: None,
                                  org=SimpleNamespace(permits=lambda *_: True))
        self.tt = SimpleNamespace(task_lock=lambda *_: None, run_task=self.run_task, finalize_task=self.finalize)
        self.review = SimpleNamespace(due=lambda *_: True, review_step=lambda *_a, **_k: {"state": "review_unconfigured", "attempted": False})
        mods = {"model_resources": self.mr, "task_text": self.tt, "goal_review": self.review,
                "channel_tasks": SimpleNamespace(ChannelTasks=Store, ChannelTaskError=ChannelError, BlockedError=ChannelError), "channels": channels}
        spec = importlib.util.spec_from_file_location("isolated_goal_runner", Path(__file__).with_name("goal_runner.py"))
        self.gr = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", mods):
            spec.loader.exec_module(self.gr)

    def add(self, key, status=None, state="queued", deps=()):
        row = {"id": key, "owner": "bing.1", "revision": 1, "state": state,
               "goalStep": {"key": key, "action": "research", "effort": "min"}, "deps": list(deps)}
        if status:
            row["textExecution"] = {"status": status, "claimRevision": 1,
                                    "inputDigest": hashlib.sha256(b"original").hexdigest()}
        self.tasks[key] = row
        self.root["goalContract"]["stepIds"][key] = key

    def run_task(self, db, data, key, **kw):
        self.calls.append(("run", key))
        row = self.tasks[key]
        row.update(state="waiting", textExecution={"status": "review_required"})
        return copy.deepcopy(row)

    def finalize(self, db, data, key, **kw):
        self.calls.append(("finalize", key))
        row = self.tasks[key]
        row.update(state="completed", textExecution={"status": "accepted", "inputDigest": hashlib.sha256(b"original").hexdigest()})
        return copy.deepcopy(row)

    def tick(self, **kw):
        return self.gr.tick("db", "data", "g", **kw)

    def test_hundred_waiting_steps_two_ledger_reads(self):
        for i in range(100):
            self.add(str(i), "review_required", "waiting")
        self.assertEqual(self.tick()["actions"], [])
        self.assertEqual(self.reads, 2)
        self.assertEqual(self.calls, [])

    def test_blocked_head_and_ready_tail_three_reads(self):
        for i in range(99):
            self.add(str(i), "review_required", "waiting")
        self.add("tail")
        self.tick(limit=1)
        self.assertEqual(self.calls, [("run", "tail")])
        self.assertEqual(self.reads, 3)

    def test_fresh_snapshot_prevents_launch_after_pause(self):
        self.add("a")
        def change():
            if self.reads == 2:
                self.root["state"] = "paused"
        self.on_read = change
        self.assertEqual(self.tick()["phase"], "paused")
        self.assertEqual(self.calls, [])

    def test_finalize_releases_dependency_same_sweep(self):
        self.add("a", "review_recorded", "waiting")
        self.add("b", deps=("a",))
        self.tick()
        self.assertEqual(self.calls, [("finalize", "a"), ("run", "b")])

    def test_claimed_receipt_recovery_after_deadline_and_cap(self):
        self.add("a", "claimed", "running")
        self.root["goalContract"]["contract"]["expiresAt"] = 1
        self.root["goalContract"]["dispatchCount"] = 100
        result = self.tick()
        self.assertEqual(result["actions"][0]["action"], "ready_recover")
        self.assertEqual(self.calls, [("run", "a")])
        self.assertEqual(result["dispatchCount"], 100)

    def test_watch_no_sleep_between_proven_progress_and_next_action(self):
        reports = [{"phase": "waiting", "actions": [{"state": "waiting", "receiptStatus": "review_required"}]},
                   {"phase": "ready", "actions": [{"state": "review_recorded"}]},
                   {"phase": "waiting_user_acceptance", "actions": [{"state": "completed"}]}]
        with patch.object(self.gr, "tick", side_effect=reports), patch.object(self.gr.time, "sleep") as sleep, patch("builtins.print"):
            self.assertEqual(self.gr.watch("db", "data", "g")["phase"], "waiting_user_acceptance")
        sleep.assert_not_called()

    def test_watch_preserves_idle_backoff(self):
        reports = [{"phase": "waiting", "actions": [{"state": "waiting", "receiptStatus": "resource_waiting"}]},
                   {"phase": "blocked", "actions": []}]
        with patch.object(self.gr, "tick", side_effect=reports), patch.object(self.gr.time, "sleep") as sleep, patch("builtins.print"):
            self.gr.watch("db", "data", "g", interval=30)
        sleep.assert_called_once_with(30)


if __name__ == "__main__":
    unittest.main()
