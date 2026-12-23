"""Build d6f9120 receipts in place. Reopen them in a separate current-tree process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_goal_origin_upgrade import BOUND, archive


def prepare():
    import goal_wakeup as wake
    import goal_runner as runner
    import organization_graph as graph
    from test_goal_review import GoalReviewTests
    for name in ("custom", "manual", "auto", "plain", "cost", "resource", "row", "same_deadline", "expired"):
        root = Path.cwd() / name
        root.mkdir()
        case = GoalReviewTests()
        with patch.object(tempfile, "TemporaryDirectory",
                          return_value=SimpleNamespace(name=str(root), cleanup=lambda: None)):
            case.setUp()
        goal = runner.ChannelTasks(case.db).get_task(case.id)
        row = dict(id=case.id, autoReview=True, repairLimit=0,
                   authorizationDigest=wake.authorization_digest(case.db, goal),
                   acceptedCostMicros=123, enrollmentId="a"*32)
        path = root / "wake.json"
        config = dict(version=1, db=str(case.db), dataDir=str(root), goals=[row],
                      organization=name != "plain")
        path.write_text(json.dumps(config))
        if name in ("custom", "same_deadline", "expired"):
            deadline = case.contract["expiresAt"] if name == "same_deadline" else time.time()+60
            group = graph.Group("team", ("a","b"), ("research",), deadline, 1, writes=("private.md",))
            for _ in range(2 if name == "expired" else 1):
                graph.tick(case.db, root, case.id, groups=[group], factory=case.factory, auto_review=True)
        elif name == "manual":
            case.tick()
        else:
            tick = runner.tick
            with patch.object(runner, "tick", side_effect=lambda *a, **kw: tick(*a, **kw, factory=case.factory)):
                for _ in range(2):
                    case.assertEqual(wake.cycle(path)["state"], "action_processed")
        case.assertEqual(len(case.prompts()), 1 if name in ("custom", "manual", "same_deadline") else 2)
        case.doCleanups()


def verify():
    import goal_runner as runner
    import goal_wakeup as wake
    import goal_review
    import organization_handoff as handoff
    from channel_tasks import BlockedError, ChannelTasks
    from test_goal_review import GoalReviewTests

    class Upgrade(unittest.TestCase):
        def load(self, name):
            self.root = Path.cwd()/name
            self.path, self.db = self.root/"wake.json", self.root/"tasks.json"
            self.config = wake.read_config(self.path)
            self.row = self.config["goals"][0]
            self.goal = self.row["id"]
            gc = ChannelTasks(self.db).get_task(self.goal)["goalContract"]
            self.assertNotIn("originKind", gc)
            self.assertNotIn("organizationPolicy", gc)
            self.task = ChannelTasks(self.db).get_task(gc["stepIds"]["a"])
            self.client = GoalReviewTests()
            self.client.clients, self.client.behaviors, self.client.hook = [], {}, None
            self.client.verdict = json.dumps(dict(decision="approve", evidence="ok", conditions=[]))

        def advance(self):
            tick = runner.tick
            with patch.object(runner, "tick", side_effect=lambda *a, **kw: tick(*a, **kw, factory=self.client.factory)):
                return wake.advance_goal(self.config, self.row, config_path=self.path)

        def test_unbound_graph(self):
            for name in ("custom", "same_deadline", "expired"):
                with self.subTest(name=name), patch("time.time", return_value=time.time()+120):
                    self.load(name)
                    before = self.db.read_bytes()
                    report = runner.tick(self.db, self.root, self.goal, auto_review=True, factory=self.client.factory)
                    self.assertEqual(report["actions"][0]["state"], "requires_recheck")
                    self.assertEqual(self.advance()["actions"][0]["state"], "requires_recheck")
                    args = (self.db, self.root, self.task["id"])
                    with self.assertRaises(BlockedError):
                        if name == "expired":
                            runner.tt.finalize_task(*args, expected_revision=self.task["revision"])
                        else:
                            goal_review.review_step(*args, expected_revision=self.task["revision"], factory=self.client.factory)
                    source = handoff.Endpoint("owner", "local", str(self.db), "host", "current")
                    target = handoff.Endpoint("owner", "peer", str(self.root/"other"), "peer", "next")
                    snapshot = runner.status(self.db, self.goal)["planSnapshot"]
                    grant = handoff.Grant(source, target, self.goal, "b", snapshot, 1, int(time.time())+30)
                    with self.assertRaises(PermissionError):
                        handoff.open_session(self.db, source=source, target=target, grant=grant,
                                             current=lambda: grant, peer_time=int(time.time()))
                    self.assertFalse(self.client.clients)
                    self.assertEqual(self.db.read_bytes(), before)

        def test_manual(self):
            self.load("manual")
            result = runner.tick(self.db, self.root, self.goal, auto_review=True, factory=self.client.factory)
            self.assertEqual(result["actions"][0]["state"], "review_recorded")
            self.assertEqual(len(self.client.prompts()), 1)

        def test_finalize(self):
            for name in ("auto", "plain"):
                with self.subTest(name=name):
                    self.load(name)
                    self.assertEqual(self.advance()["actions"][0]["state"], "completed")
                    self.assertFalse(self.client.clients)

        def test_changed(self):
            for name in ("cost", "resource", "row"):
                with self.subTest(name=name):
                    self.load(name)
                    if name == "resource":
                        target = self.root/"model-sources.json"
                        target.write_bytes(target.read_bytes())
                    else:
                        self.row.update({"acceptedCostMicros": 124} if name == "cost" else {"enrollmentId":"b"*32})
                        self.path.write_text(json.dumps(self.config))
                    before = self.db.read_bytes()
                    self.assertEqual(self.advance()["actions"][0]["state"], "requires_recheck")
                    self.assertEqual(self.db.read_bytes(), before)
                    self.assertFalse(self.client.clients)
    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Upgrade)).wasSuccessful()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        archive(BOUND, work / BOUND)
        env = dict(HOME=str(work), TMPDIR=str(work), PATH=os.environ["PATH"])
        command = [sys.executable, "-I", "-B", str(Path(__file__).resolve())]
        subprocess.run([*command, "prepare"], cwd=work, env=env, check=True)
        return subprocess.run([*command, "verify"], cwd=work, env=env).returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        sys.path.insert(0, str(Path.cwd()/BOUND/"backend/orca"))
        prepare()
    elif sys.argv[1:] == ["verify"]:
        sys.path.insert(0, str(ROOT/"backend/orca"))
        sys.exit(not verify())
    else:
        sys.exit(main())
