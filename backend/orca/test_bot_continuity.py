import unittest
import test_engineering_artifact as artifacts
from pathlib import Path
import bot_continuity as bc
import model_resources as mr
import resource_config as cfg
import test_goal_planner as fixture
from channel_tasks import ChannelTasks
from test_model_resources import policy, binding, Fake


class Continuity(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp
    factory = fixture.GoalPlannerTests.factory
    plan = fixture.GoalPlannerTests.plan
    apply = fixture.GoalPlannerTests.apply

    def invoke(self, seat):
        _, registry, index, _ = cfg.snapshot(self.root, mr)
        def launch(source, cwd):
            self.assertEqual(Path(cwd).parent, self.root / "bot-workspaces" / seat)
            return Fake(source)
        rec = mr.run_bound(self.root, index, registry["seats"][seat]["bindings"],
                           "work-" + seat.replace(".", "-"), "test", seat=seat,
                           action="research", factory=launch)
        self.assertEqual(rec["state"], "completed")

    def test_last_route_and_revoke(self):
        rev = cfg.snapshot(self.root, mr)[3]
        with self.assertRaisesRegex(ValueError, "last_department_route"):
            cfg.change(self.root, mr, rev, seat="bing.1", bindings=[])
        self.invoke("bing.1")
        routes = cfg.snapshot(self.root,mr)[1]["seats"]["bing.1"]["bindings"]
        rev = cfg.change(self.root,mr,rev,seat="bing.2",bindings=routes)
        with self.assertRaisesRegex(ValueError, "recent"):
            cfg.change(self.root,mr,rev,seat="bing.1",bindings=[])
        self.invoke("bing.2")
        rev = cfg.change(self.root,mr,rev,seat="bing.1",bindings=[])
        cfg.change(self.root,mr,rev,seat="bing.2",bindings=[],emergency_revoke=True)
        status = cfg.status(self.root,mr)
        self.assertEqual(len(status["coverage"]), 11)
        self.assertEqual(next(r for r in status["coverage"] if r["department"]=="兵部")["state"],"unbound")

    def test_consultation_and_replay(self):
        sources, _, _, rev = cfg.snapshot(self.root,mr)
        sources["sources"].append(policy("alt","gemini","separate","other"))
        rev = cfg.change(self.root,mr,rev,sources=sources)
        cfg.change(self.root,mr,rev,seat="bing.2",bindings=[binding("alt","gemini","other")])
        ChannelTasks(self.db).update_channel("work",add_members=["bing.2"])
        for seat in ("bing.1","bing.2"):
            self.invoke(seat)
        proposal = self.plan()
        self.assertEqual(self.plan(),proposal)
        a,b,lead,final = proposal["contract"]["steps"]
        self.assertNotEqual(a["seat"], b["seat"])
        self.assertEqual(lead["dependsOn"],[a["key"],b["key"]])
        self.assertEqual(final["dependsOn"],[lead["key"]])
        self.apply(proposal["proposalDigest"])
        self.assertEqual(len(ChannelTasks(self.db).list_tasks()),5)

    def test_workspace_symlink_rejected(self):
        parent = self.root / "bot-workspaces"
        parent.symlink_to(self.root)
        with self.assertRaises(ValueError):
            bc.workspace(self.root,"bing.1")

    def test_revoked_goal_does_not_spend_dispatch(self):
        goal = self.apply(self.plan()["proposalDigest"])
        rev = cfg.snapshot(self.root, mr)[3]
        cfg.change(self.root,mr,rev,seat="bing.1",bindings=[],emergency_revoke=True)
        import goal_runner as gr
        report = gr.tick(self.db,self.root,goal["goalId"],factory=self.factory)
        self.assertEqual(report["dispatchCount"],0)
        self.assertFalse(report["actions"][0]["claimIssued"])




class PrivateTrees(unittest.TestCase):
    setUp = artifacts.ArtifactTests.setUp
    git = artifacts.ArtifactTests.git

    def test_parallel_same_path(self):
        from concurrent.futures import ThreadPoolExecutor
        def run(seat):
            tree = bc.checkout(self.home, mr, seat, self.repo, self.base)
            path = tree / "src/a.py"
            path.write_text(seat)
            return path
        with ThreadPoolExecutor(2) as pool:
            paths = list(pool.map(run, ["bing.1", "bing.2"]))
        with self.assertRaisesRegex(ValueError,"workspace exists"):
            run("bing.1")
        self.assertEqual([p.read_text() for p in paths],["bing.1","bing.2"])
        self.assertEqual((self.repo / "src/a.py").read_text(),"old\n")
        self.assertFalse(self.git("status","--porcelain"))


class DutyReceipts(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp

    def test_actual_role_action_and_tamper(self):
        rev = cfg.snapshot(self.root, mr)[3]
        route = binding("oc","opencode","oc/model")
        cfg.change(self.root,mr,rev,seat="prince.1",bindings=[route])
        _, registry, index, _ = cfg.snapshot(self.root,mr)
        def report():
            return next(row for row in cfg.status(self.root,mr)["duties"] if row["seat"]=="prince.1")
        self.assertEqual([d["state"] for d in report()["duties"]],["unverified","unverified"])
        mr.run_bound(self.root,index,[route],"duty-test","test",seat="prince.1",action="triage",factory=lambda s,c:Fake(s))
        row=report()
        self.assertEqual(row["duties"][0]["state"],"unverified")
        self.assertEqual(row["duties"][1]["state"],"recent_receipt")
        self.assertEqual(row["duties"][1]["model"],"oc/model")
        receipt=self.root/"resource-receipts"/"duty-test.json"
        data=__import__("json").loads(receipt.read_text())
        data["departmentWorker"]="temporary"
        receipt.write_text(__import__("json").dumps(data))
        self.assertEqual(report()["duties"][1]["state"],"unverified")
