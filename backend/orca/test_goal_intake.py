import hashlib
import json
import unittest
import goal_intake as intake
import test_goal_planner as fixture


class Intake(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp
    factory = fixture.GoalPlannerTests.factory

    def test_mobile_to_enrollment_and_scoped_files(self):
        config = self.root/"enroll.json"
        config.write_text(json.dumps(dict(version=1,db=str(self.db),dataDir=str(self.root),goals=[])))
        memory = self.root/"MEMORY.md"
        memory.write_text("private brief")
        original = self.envelope.pop("originalInput")
        policy = dict(source="mobile", config=str(config), channel="work", authorization=self.envelope,
                      context={"bing/MEMORY.md":dict(path=str(memory),
                      sha256=hashlib.sha256(memory.read_bytes()).hexdigest())})
        path = self.root/"policy.json"
        path.write_text(json.dumps(policy))
        def call(cmd):
            return intake.process(path,cmd,original,factory=self.factory)
        plan = call("plan")
        self.assertEqual(call("plan"),plan)
        self.assertEqual(len(self.clients),1)
        self.assertNotIn("private brief",json.dumps([plan,self.clients[0].calls]))
        result = call("activate "+plan["proposalDigest"])
        self.assertEqual(result["state"],"enrolled")
        store = intake.ChannelTasks(self.db)
        task = store.get_task(result["goalId"])["goalContract"]["stepIds"]["a"]
        context = json.loads(store.text_input(task))["goal"]
        self.assertEqual(context["originalInput"],original)
        self.assertEqual(context["contextFiles"]["bing/MEMORY.md"],"private brief")
        self.assertNotIn("private brief",json.dumps(store.export_console()))
        memory.write_text("changed")
        with self.assertRaises(ValueError):
            call("plan")

    def test_schedule_is_bounded(self):
        self.envelope.pop("originalInput")
        policy = dict(source="schedule",authorization=self.envelope,start=100,intervalSeconds=60,count=2,prompt="job")
        ids = [intake.request(policy,"schedule","job",t)["requestId"] for t in (100,159,160)]
        self.assertEqual(ids,["request1-0","request1-0","request1-1"])
        for t in (99,220):
            with self.assertRaises(ValueError):
                intake.request(policy,"schedule","job",t)
