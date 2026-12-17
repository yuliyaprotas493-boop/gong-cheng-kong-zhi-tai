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

    def owner(self, command):
        return mobile.execute(self.file, self.id, self.digest, command, owner=True)

    def test_scoped_decisions(self):
        store = mobile.ChannelTasks(self.db)
        item = store.add_attention("approval", "review", task_id=self.ids["a"], items=["one","two"])
        self.call("inbox", False)
        inbox = self.owner("inbox")
        cmd = "approve " + inbox["token"] + " " + item["id"]
        self.call(cmd, False)
        self.assertEqual(self.owner(cmd), {"recorded":"approve"})
        with self.assertRaises(ValueError):
            self.owner(cmd)
        self.assertEqual(mobile.ChannelTasks(self.db).get_attention(item["id"])["resolution"], "approved")

    def test_owner_final_acceptance(self):
        fixture_type = fixture.GoalRunnerTests
        self.factory = fixture_type.factory.__get__(self)
        self.task = fixture_type.task.__get__(self)
        for key in ("a","b"):
            fixture_type.tick(self)
            fixture_type.approve(self,key)
        fixture_type.tick(self)
        results = self.owner("results")
        self.assertEqual(len(results["results"]),2)
        command = "accept " + results["token"] + " reviewed"
        self.call(command, False)
        self.owner(command)
        self.assertEqual(self.call("status")["phase"],"user_accepted")

    def test_pairing_cli_in_isolated_python(self):
        import base64
        import shlex
        import mobile_pair
        key = self.root / "phone.pub"
        blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + os.urandom(32)
        key.write_text("ssh-ed25519 " + base64.b64encode(blob).decode() + " phone")
        args = [sys.executable, "-I", "-B", mobile_pair.__file__, str(self.file), self.id, str(key)]
        for owner in (False, True):
            line = subprocess.check_output(args + (["--owner"] if owner else []), text=True)
            self.assertTrue(line.startswith('restrict,command="'))
            command = shlex.split(line.split('"')[1])
            self.assertEqual("--owner" in command, owner)
            result = subprocess.run(command, env={"SSH_ORIGINAL_COMMAND":"inbox"},
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0 if owner else 1)
        with self.assertRaises(ValueError):
            mobile_pair.entry(str(self.file), self.id, "ssh-ed25519 AAAA")

    def test_owner_answer_and_reject(self):
        store = mobile.ChannelTasks(self.db)
        q = store.add_attention("question", "why", task_id=self.ids["a"])
        a = store.add_attention("approval", "review", task_id=self.ids["b"], items=["x"])
        proof = self.owner("inbox")["token"]
        with self.assertRaises(ValueError):
            self.owner(f'answer {proof} {a["id"]} ok')
        self.owner(f'answer {proof} {q["id"]} checked')
        with self.assertRaises(ValueError):
            self.owner(f'reject {proof} {a["id"]}')
        proof = self.owner("inbox")["token"]
        self.owner(f'reject {proof} {a["id"]}')
        self.assertEqual(mobile.ChannelTasks(self.db).get_attention(a["id"])["resolution"], "rejected")

    def test_owner_reconnect(self):
        self.call("sync", False)
        before = self.owner("sync")
        self.assertEqual(before["status"], self.call("status"))
        item = mobile.ChannelTasks(self.db).add_attention("question", "resume?", task_id=self.ids["a"])
        after = self.owner("sync")
        self.assertNotEqual(after["inbox"]["token"], before["inbox"]["token"])
        self.assertEqual(after["inbox"], self.owner("inbox"))
        self.owner(f'answer {after["inbox"]["token"]} {item["id"]} yes')
        self.assertFalse(self.owner("sync")["inbox"]["items"])
