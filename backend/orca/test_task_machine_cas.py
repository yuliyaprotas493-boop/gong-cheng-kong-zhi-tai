import multiprocessing
import tempfile
import unittest
from pathlib import Path

from task_state_machine import TaskStateMachine, ConflictError, StoreCorruptError


def claim(path, barrier, results, worker):
    machine = TaskStateMachine(path)
    barrier.wait(timeout=5)
    try:
        task = machine.claim_next(worker)
        results.put(("claimed", task["worker"], task["lease_token"]))
    except ConflictError:
        results.put(("conflict", machine.get("task")["worker"], None))


class TaskMachineCASTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "tasks.json"
        self.machine = TaskStateMachine(self.path)
        self.machine.add_task("original", task_id="task")

    def test_real_task_claim_across_processes(self):
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=claim, args=(self.path, barrier, results, name)) for name in ("a", "b")]
        try:
            for p in processes:
                p.start()
            for p in processes:
                p.join(10)
                self.assertEqual(p.exitcode, 0)
            outcomes = [results.get(timeout=2), results.get(timeout=2)]
            self.assertCountEqual([r[0] for r in outcomes], ["claimed", "conflict"])
            winner = next(r for r in outcomes if r[0] == "claimed")
            task = TaskStateMachine(self.path).get("task")
            self.assertEqual((task["worker"], task["lease_token"], task["attempts"]), (winner[1], winner[2], 1))
        finally:
            for p in processes:
                if p.is_alive():
                    p.terminate()
                    p.join()
            results.close()

    def test_conflict_discards_uncommitted_task(self):
        old = TaskStateMachine(self.path)
        self.machine.add_task("another", task_id="new")
        with self.assertRaises(ConflictError):
            old.add_task("stale", task_id="stale")
        self.assertEqual([t["id"] for t in old.list_tasks()], ["task", "new"])
        old.add_task("explicit retry", task_id="stale")
        self.assertEqual(len(TaskStateMachine(self.path).list_tasks()), 3)

    def test_stale_heartbeat_does_not_overwrite_priority_change(self):
        claimed = self.machine.claim_next("a")
        old = TaskStateMachine(self.path)
        self.machine.set_priority("task", 8)
        with self.assertRaises(ConflictError):
            old.heartbeat("task", claimed["lease_token"])
        self.assertEqual(old.get("task")["priority"], 8)

    def test_corruption_prevents_save_and_requires_reload(self):
        self.path.write_text("bad json")
        with self.assertRaises(StoreCorruptError):
            self.machine.set_priority("task", 8)
        self.assertEqual(self.path.read_text(), "bad json")
        with self.assertRaises(StoreCorruptError):
            self.machine.save()


if __name__ == "__main__":
    unittest.main()
