import unittest
import goal_wakeup
import test_goal_wakeup as fixture


class ProjectTurn(unittest.TestCase):
    setUp = fixture.WakeupTests.setUp
    advance = fixture.WakeupTests.advance
    write = fixture.WakeupTests.write

    def test_projects_rotate_even_with_multiple_goals(self):
        self.config["goals"].append(dict(self.config["goals"][0], id="c"))
        self.write()
        hints = {"a": ("one", 100), "b": ("two", 200), "c": ("one", 50)}
        for _ in range(6):
            goal_wakeup.cycle(self.path, inspect=lambda *_: "ready", advance=self.advance,
                              clock=lambda: self.now, projects=hints)
        self.assertEqual(self.calls, ["c", "b", "a", "b", "c", "b"])

    def test_paused_project_does_not_hold_slot(self):
        goal_wakeup.cycle(self.path, inspect=lambda _, r: "paused" if r["id"] == "a" else "ready",
                          advance=self.advance, projects={"a": ("one", 0), "b": ("two", 1)})
        self.assertEqual(self.calls, ["b"])
