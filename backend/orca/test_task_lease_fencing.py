import unittest

from task_state_machine import ConflictError, TaskStateMachine


class TaskLeaseFencingTests(unittest.TestCase):
    def recover_and_reclaim(self):
        now = [100.0]
        machine = TaskStateMachine(now_fn=lambda: now[0], lease_sec=2)
        machine.add_task("fenced task", task_id="task", max_attempts=3)
        old = machine.claim_next("worker-a")
        now[0] += 3
        self.assertEqual(machine.recover(), ["task"])
        current = machine.claim_next("worker-b")
        self.assertEqual(current["worker"], "worker-b")
        self.assertNotEqual(current["lease_token"], old["lease_token"])
        return machine, old, current

    def test_reclaimed_worker_mutations_reject_stale_and_missing_tokens(self):
        for operation in ("complete", "fail", "wait_external", "record_step"):
            with self.subTest(operation=operation):
                machine, old, current = self.recover_and_reclaim()
                before = machine.get("task")
                for token in (old["lease_token"], None, ""):
                    with self.subTest(token="missing" if not token else "stale"):
                        with self.assertRaises(ConflictError):
                            self.apply(machine, operation, token)
                        self.assertEqual(machine.get("task"), before)

                result = self.apply(machine, operation, current["lease_token"])
                if operation == "complete":
                    self.assertEqual((result["state"], result["result"]),
                                     ("completed", "worker-b"))
                elif operation == "fail":
                    self.assertEqual((result["state"], result["error"]),
                                     ("failed", "worker-b failed"))
                elif operation == "wait_external":
                    self.assertEqual((result["state"], result["waiting_reason"]),
                                     ("waiting", "external"))
                else:
                    self.assertEqual(result["result"], {"worker": "worker-b"})
                    self.assertEqual(machine.get("task")["state"], "active")

    @staticmethod
    def apply(machine, operation, token):
        if operation == "complete":
            return machine.complete("task", result="worker-b", lease_token=token)
        if operation == "fail":
            return machine.fail("task", "worker-b failed", lease_token=token)
        if operation == "wait_external":
            return machine.wait_external("task", lease_token=token)
        return machine.record_step("task", "checkpoint", {"worker": "worker-b"},
                                   lease_token=token)


if __name__ == "__main__":
    unittest.main()
