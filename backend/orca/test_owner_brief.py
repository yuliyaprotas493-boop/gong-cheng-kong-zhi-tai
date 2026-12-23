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
