import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import mobile_goal as mobile
import test_goal_runner as fixture


class MobileTests(unittest.TestCase):
    def setUp(self):
        fixture.GoalRunnerTests.setUp(self)
        root = fixture.GoalRunnerTests.create(self)
        self.digest = mobile.wake.authorization_digest(self.db, root)
        self.file = self.root / "config.json"
        self.file.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.root),
            goals=[dict(id=self.id, authorizationDigest=self.digest, autoReview=False, repairLimit=0)])))

    def call(self, command, success=True):
        p = subprocess.run([sys.executable, "-I", "-B", mobile.__file__, str(self.file), self.id, self.digest],
            env={"SSH_ORIGINAL_COMMAND": command}, text=True, capture_output=True)
        self.assertEqual(p.returncode, 0 if success else 1, p.stderr)
        self.assertNotIn("用户原话", p.stdout)
        self.assertNotIn(str(self.root), p.stdout)
        return json.loads(p.stdout)

    def test_pause_resume_and_replay(self):
        status = self.call("status")
        self.assertEqual(set(status["departments"]), {"兵部", "礼部"})
        cmd = f"pause {status['revision']}"
        paused = self.call(cmd)
        self.assertEqual(paused["phase"], "paused")
        self.call(cmd, False)
        self.assertEqual(self.call(f"resume {paused['revision']}")["phase"], "ready")
        self.assertEqual(self.call("status")["dispatchCount"], 0)

    def test_revoke_and_unknown_action(self):
        before = self.db.read_bytes()
        self.call("status && echo x", False)
        self.call("accept 1", False)
        self.digest = "0" * 64
        self.call("status", False)
        self.assertEqual(self.db.read_bytes(), before)
