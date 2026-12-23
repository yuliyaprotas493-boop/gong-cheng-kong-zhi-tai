"""A recorded signature survives loss of current ordinary or fixed evidence."""
import json
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import goal_planner
import goal_wakeup as wake
import goal_web
import mobile_goal
import owner_brief
import test_goal_review as ordinary
import test_intent_acceptance_matrix as fixed


class SignedViews(unittest.TestCase):
    def setup_case(self, fixture):
        case = fixture()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def enroll(self, case, gid):
        self.path, self.gid = case.root / "wake.json", gid
        root = ChannelTasks(case.db).get_task(gid)
        self.digest = wake.authorization_digest(case.db, root)
        row = dict(id=gid, authorizationDigest=self.digest, autoReview=True, repairLimit=0)
        self.path.write_text(json.dumps(dict(version=1, db=str(case.db), dataDir=str(case.root), goals=[row])))

    def command(self, command):
        return goal_web.dispatch(self.path, None, dict(action="command", id=self.gid, command=command))

    def detail(self):
        return goal_web.dispatch(self.path, None, dict(action="detail", id=self.gid))

    def check_signed(self, count):
        status = self.command("status")
        detail = self.detail()
        self.assertEqual(status, detail["status"])
        self.assertEqual(status, self.command("sync")["status"])
        self.assertEqual(status["phase"], "user_accepted")
        self.assertEqual("重新核对" in detail["brain"]["waiting"], count == 0)
        restricted = mobile_goal.execute(self.path, self.gid, self.digest, "status")
        self.assertNotIn("verified", restricted)
        self.assertNotIn("canAccept", restricted)
        view = self.command("results")
        for item in (status, view):
            self.assertIs(item["verified"], bool(count))
            self.assertIs(item["canAccept"], False)
            self.assertNotIn("acceptanceSnapshot", item)
        self.assertEqual(len(view["results"]), count)
        with self.assertRaises(ValueError):
            self.command("accept " + view["token"] + " replay")
        if not count:
            with self.assertRaises(ValueError):
                self.command("files")

    def signed(self, case, run, count):
        self.command("accept " + self.command("results")["token"] + " local")
        before = case.db.read_bytes()
        self.check_signed(count)
        for marker in (run, run["autoReview"]):
            path = goal_planner.receipt_path(case.root, marker)
            saved = path.read_bytes()
            original = owner_brief.project

            def change(*args):
                result = original(*args)
                path.write_text(json.dumps(dict(json.loads(saved), output="changed")))
                return result

            with patch.object(owner_brief, "project", side_effect=change), self.assertRaisesRegex(ValueError, "evidence changed"):
                self.detail()
            self.check_signed(0)
            path.write_bytes(saved)
            self.check_signed(count)
        self.assertEqual(before, case.db.read_bytes())

    def test_fixed(self):
        case = self.setup_case(fixed.FixedAcceptance)
        gid, _, run = case._ready()
        self.enroll(case, gid)
        self.assertFalse(self.detail()["brain"]["canReplan"])
        self.signed(case, run, 1)

    def test_ordinary_partial_then_signed(self):
        case = self.setup_case(ordinary.GoalReviewTests)
        self.enroll(case, case.id)
        for _ in range(3):
            case.tick()
        partial = self.command("results")
        self.assertEqual(len(partial["results"]), 1)
        self.assertNotIn("verified", partial)
        with self.assertRaises(ValueError):
            self.command("accept " + partial["token"] + " incomplete")
        for _ in range(3):
            case.tick()
        self.signed(case, case.task("b")["textExecution"], 2)
