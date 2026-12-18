import unittest
from functools import partial
from unittest.mock import Mock

import muse_duties as duties
import test_goal_review as review


class DutiesTests(unittest.TestCase):
    def setUp(self):
        self.env = env = review.GoalReviewTests()
        env.setUp()
        self.addCleanup(env.doCleanups)
        self.store = review.ChannelTasks(env.db)
        self.fetch = Mock(side_effect=lambda root: dict(revision=review.cfg.snapshot(root, review.mr)[3]))
        members = ["menxia.1"]
        for _, seat, _, _ in duties.DUTIES:
            members.append(seat)
            review.cfg.change(env.root, review.mr, review.cfg.snapshot(env.root, review.mr)[3],
                              seat=seat, bindings=[review.binding("gem","gemini","gem-model") if seat == "hu.1" else review.binding("oc","opencode","oc/model")])
        self.store.create_channel("周检", "muse.1", members=members, channel_id="space")
        self.cycle = partial(duties.cycle, env.db, env.root, fetch=self.fetch,
                             tick=partial(review.gr.tick, factory=env.factory))

    def test_missing_members(self):
        self.assertEqual(self.cycle("work")["state"], "space_incomplete")
        self.fetch.assert_not_called()

    def test_repeated_timer(self):
        for _ in range(7):
            self.cycle("space")
        self.fetch.assert_called_once()
        tasks = review.ChannelTasks(self.env.db).list_tasks(channel_id="space")
        self.assertEqual(len(tasks), 4)
        self.assertEqual({t["owner"] for t in tasks if t["state"] == "completed"},
                         {"hu.1", "li_personnel.1", "shangshu.1"})
        self.assertEqual(self.cycle("space", subscription=True)["state"], "authorization_changed")

    def test_full_space(self):
        import muse_space as space
        env = self.env
        self.assertEqual(space.bootstrap(env.db, env.root)["state"], "missing_routes")
        self.assertEqual(space.bootstrap(env.db, env.root, seed=True)["state"], "configured")
        self.assertEqual(len(list((env.root / "bot-workspaces").iterdir())), 14)
        for _ in range(55):
            result = space.advance(env.db, env.root, fetch=self.fetch,
                                   tick=partial(review.gr.tick, factory=env.factory))
            if not result["actions"]:
                break
        self.assertEqual(result["phase"], "waiting_user_acceptance", result["steps"])
        self.assertEqual(len(result["steps"]), 13)
        self.fetch.assert_called_once()

    def test_pre_upgrade_week_is_not_expanded(self):
        import json
        import muse_space as space
        env = self.env
        space.bootstrap(env.db, env.root, seed=True)
        old = self.cycle(space.CHANNEL, tick=lambda db, root, goal, **kw: review.gr.status(db, goal))
        path, = (env.root / "muse-duties").glob("*.json")
        saved = json.loads(path.read_text())
        saved.pop("full")
        path.write_text(json.dumps(saved))
        new = self.cycle(space.CHANNEL, full=True)
        self.assertEqual(old["goalId"], new["goalId"])
        self.assertEqual(len(new["steps"]), 3)
        self.fetch.assert_called_once()
