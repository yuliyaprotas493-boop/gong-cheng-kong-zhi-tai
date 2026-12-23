import unittest
import goal_web
import owner_memory
import test_mobile_goal as fixture


class Brief(unittest.TestCase):
    setUp = fixture.MobileTests.setUp

    def call(self, action="detail", **fields):
        return goal_web.dispatch(self.file, None, dict(id=self.id, action=action, **fields))

    def test_goal_private_projection(self):
        brief = self.call()["brain"]
        self.assertEqual(brief["original"], self.contract["originalInput"])
        self.assertEqual(brief["activity"]["seats"], [])
        self.assertFalse(brief["activity"]["remoteStopped"])
        self.assertNotIn("spend", brief)
        owner_memory.import_item(self.db, "another", "pref", source="用户", scope="研究",
                                 text="禁见", authorized=True)
        self.assertEqual(self.call()["brain"]["memories"], [])
        owner_memory.import_item(self.db, self.id, "pref", source="用户", scope="研究",
                                 text="原值", authorized=True)
        with self.assertRaises(ValueError):
            self.call("memory-correct", ref="pref", version=1, text=None)
        self.call("memory-correct", ref="pref", version=1, text="更正")
        self.assertEqual(self.call()["brain"]["memories"][0]["text"], "更正")
        with self.assertRaises(ValueError):
            self.call("memory-withdraw", ref="pref", version=1)
        self.call("memory-withdraw", ref="pref", version=2)
        self.assertEqual(self.call()["brain"]["memories"], [])

    def request_approval(self, target):
        store = goal_web.mobile.ChannelTasks(self.db)
        store.add_attention("approval", "发布排班表", task_id=target, items=["公告栏"])
        inbox = self.call()["inbox"]
        item, = inbox["items"]
        self.assertIn(self.contract["boundaries"], item["reason"])
        self.assertIn("暂缓", item["recommendation"])
        self.assertIn("暂停", item["consequence"])
        return inbox["token"] + " " + item["id"]

    def control(self, action):
        revision = self.call()["status"]["revision"]
        return self.call("command", command=f"{action} {revision}")

    def test_rejected_child_cannot_be_revived_by_parent_resume(self):
        self.assertTrue(self.call()["brain"]["canReplan"])
        self.call("command", command="reject " + self.request_approval(self.ids["a"]))
        detail = self.call()
        self.assertFalse(detail["inbox"]["items"])
        self.assertIn("重新授权", detail["brain"]["waiting"])
        self.control("pause")
        self.assertFalse(self.call()["brain"]["canResume"])
        with self.assertRaisesRegex(ValueError, "审批已拒绝"):
            self.control("resume")

    def test_reject_root_during_pause(self):
        self.control("pause")
        self.assertTrue(self.call()["brain"]["canResume"])
        proof = self.request_approval(self.id)
        self.assertFalse(self.call()["brain"]["canResume"])
        self.call("command", command="reject " + proof)
        self.assertFalse(self.call()["brain"]["canResume"])
        with self.assertRaisesRegex(ValueError, "审批已拒绝"):
            self.control("resume")

    def test_approved_paused_root_needs_explicit_resume(self):
        self.control("pause")
        self.call("command", command="approve " + self.request_approval(self.id))
        self.assertTrue(self.call()["brain"]["canResume"])
        self.assertEqual(self.control("resume")["phase"], "ready")
