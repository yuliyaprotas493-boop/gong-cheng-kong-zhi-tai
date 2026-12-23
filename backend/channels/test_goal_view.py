"""A status projection may share work within one read, never authorization."""
import fcntl
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
from channels import goal_contract
import channel_tasks_projection as projection


class GoalViewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "tasks.json"
        self.store = ChannelTasks(self.path)
        self.store.create_channel("group", "muse.1", members=["bing.1"], channel_id="work")
        goal = self.store.create_goal("work", dict(
            requestId="read", authorizationRef="offline", originalInput="research",
            objective="check", boundaries="text", acceptance="inspect", expiresAt=time.time()+600,
            maxDispatches=2, retryDelaySec=30, allowSubscription=True,
            steps=[dict(key=k, seat="bing.1", action="research", effort="min",
                        instruction=k, dependsOn=[]) for k in ("a", "b")]))
        self.root = goal["id"]
        self.tasks = list(goal["goalContract"]["stepIds"].values())

    def view(self):
        return ChannelTasks.goal_view(self.path, self.root)

    def test_digest_reuse_is_private_and_detached(self):
        view = self.view()
        self.assertFalse(hasattr(self.store, "_snapshot_digest"))
        reference = [self.store.text_input(t) for t in self.tasks]
        with patch.object(goal_contract, "digest", wraps=goal_contract.digest) as mocked:
            self.assertEqual([view.text_input(t) for t in self.tasks], reference)
            self.assertEqual(sum(isinstance(c.args[0], dict) for c in mocked.call_args_list), 1)
        view.get_task(self.root)["goalContract"]["contract"]["steps"].clear()
        view.children_of(self.root)[0]["goalStep"].clear()
        self.assertEqual(view.text_input(self.tasks[0]), reference[0])
        # Python compares 1 == True even though JSON encodes them differently.
        view._task_ref(self.root)["goalContract"]["contract"]["allowSubscription"] = 1
        with self.assertRaisesRegex(ValueError, "goal contract mismatch"):
            view.text_input(self.tasks[0])
        self.assertEqual(self.view().text_input(self.tasks[0]), reference[0])

    def test_same_size_replacement_invalidates_contract(self):
        task = self.tasks[0]
        self.view().text_input(task)
        old = self.path.stat()
        tmp = self.path.with_suffix(".new")
        tmp.write_bytes(self.path.read_bytes().replace(b'"offline"', b'"revoked"', 1))
        os.utime(tmp, ns=(old.st_atime_ns, old.st_mtime_ns))
        tmp.replace(self.path)
        with self.assertRaisesRegex(ValueError, "goal contract mismatch"):
            self.view().text_input(task)

    def test_changed_brief_after_first_step_is_rechecked(self):
        view = self.view()
        view.text_input(self.tasks[0])
        view._channel_ref("work")["instructions"] = "changed"
        with self.assertRaisesRegex(ValueError, "goal contract mismatch"):
            view.text_input(self.tasks[1])

    def test_retry_excludes_next_writer_and_observes_real_cancellation(self):
        probe = self.store.cancellation_check(self.tasks[0])
        self.assertFalse(probe())
        stable = projection._stable
        with self.store._store.lock_path.open("rb") as competing:
            for task in reversed(self.tasks):
                attempts = []

                def collide(*args):
                    attempts.append(task)
                    if len(attempts) == 1:
                        self.store.cancel(task)
                    else:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    stable(*args)

                with patch.object(projection, "_stable", collide):
                    self.assertEqual(probe(), task == self.tasks[0])
                self.assertEqual(len(attempts), 2)
                fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(competing, fcntl.LOCK_UN)

    def test_retry_lock_busy_fails_closed_without_blocking(self):
        probe = self.store.cancellation_check(self.tasks[0])
        with self.store._store.lock_path.open("rb") as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            self.assertFalse(probe())  # normal reads do not touch the writer lock
            with patch.object(projection, "_stable", side_effect=projection._Replaced), \
                    patch.object(projection, "_RETRY_LOCK_SECONDS", 0):
                with self.assertRaisesRegex(ValueError, "check unavailable"):
                    probe()
        self.assertFalse(probe())
