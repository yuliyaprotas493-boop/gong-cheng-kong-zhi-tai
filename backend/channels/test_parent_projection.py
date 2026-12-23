"""A short parent-wakeup case must yield the same decision as the full tree."""
import copy
import unittest

from test_channel_tasks import make_store, running_root
from channel_tasks_branch_cases import _after_child_case


class ParentProjection(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.parent = running_root(self.store)["id"]
        self.child = self.store.delegate(self.parent, "小红", "收集文本")["id"]
        tasks = self.store._data["tasks"]
        unrelated = {f"old-{i}": dict(id=f"old-{i}", parent=None, state="waiting") for i in range(1024)}
        self.store._data["tasks"] = {**unrelated, **tasks}
        self.row = self.store._task_ref(self.child)
        self.row["state"] = "completed"

    def test_parent_projection_remaps_original_reference(self):
        case, category, rows, index = _after_child_case(self.store, self.row)
        self.assertEqual(category, "ok")
        self.assertEqual(len(case["tasks"]), 2)
        self.assertIs(rows[index], self.store._task_ref(self.parent))
        self.store._after_child_terminal(self.row)
        self.assertEqual(self.store._task_ref(self.parent)["state"], "queued")
        self.assertEqual(self.store._task_ref("old-0")["state"], "waiting")

    def test_noop_still_sends_parent_identity_without_history(self):
        self.store._task_ref(self.parent)["state"] = "queued"
        case, category, _, _ = _after_child_case(self.store, self.row)
        self.assertEqual(category, "noop")
        self.assertEqual(case["tasks"], [])
        self.assertEqual(case["items"], [])
        self.assertEqual(case["lookup"]["status"], "ok")
        self.store._after_child_terminal(self.row)
        self.assertEqual(self.store._task_ref(self.parent)["state"], "queued")

    def test_active_failed_and_completed_siblings_match_reference(self):
        for state in ("running", "waiting", "queued", "failed", "completed", "cancelled"):
            with self.subTest(state=state):
                parent = self.store._task_ref(self.parent)
                parent["state"] = "waiting"
                self.store._data["tasks"]["sib"] = dict(id="sib", parent=self.parent, state=state)
                reference = make_store()
                reference._data = copy.deepcopy(self.store._data)
                reference._after_child_terminal_python(reference._task_ref(self.child))
                self.store._after_child_terminal(self.row)
                self.assertEqual(parent["state"], reference._task_ref(self.parent)["state"])

    def test_missing_parent_field_not_lost_by_projection(self):
        del self.store._task_ref("old-99")["parent"]
        case, category, rows, _ = _after_child_case(self.store, self.row)
        self.assertEqual(category, "error")
        self.assertEqual(len(case["tasks"]), len(rows))
        self.assertGreater(len(rows), 1000)
        with self.assertRaises(KeyError):
            self.store._after_child_terminal(self.row)
