import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import channel_tasks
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

    def test_owner_cancel_is_revision_bound_branch_wide_and_audited(self):
        store = mobile.ChannelTasks(self.db)
        item = store.add_attention("question", "why", task_id=self.ids["a"])
        cursor = self.owner("sync")["events"]["cursor"]
        revision = self.call("status")["revision"]
        self.call(f"cancel {revision}", False)
        self.assertEqual(mobile.ChannelTasks(self.db).get_task(self.id)["state"], "waiting")

        result = self.owner(f"cancel {revision}")
        self.assertEqual(result["phase"], "cancelled")
        self.assertFalse(result["remoteStopVerified"])
        self.assertEqual(result["dispatchCount"], 0)
        store = mobile.ChannelTasks(self.db)
        self.assertEqual({task["state"] for task in store.branch_of(self.id)}, {"cancelled"})
        self.assertEqual(store.get_attention(item["id"])["state"], "cancelled")
        replay = self.owner(f"events {cursor}")
        self.assertTrue(any(event.get("kind") == "task_state" and event.get("stateTo") == "cancelled"
                            for event in replay["items"]))
        self.assertTrue(any(event.get("kind") == "attention_closed"
                            and event.get("attentionState") == "cancelled" for event in replay["items"]))
        self.assertEqual(self.call("status")["phase"], "cancelled")

    def test_owner_cancel_rejects_stale_revision(self):
        revision = self.call("status")["revision"]
        paused = self.call(f"pause {revision}")
        with self.assertRaises(ValueError):
            self.owner(f"cancel {revision}")
        self.assertEqual(self.call("status")["phase"], "paused")
        self.assertEqual(mobile.ChannelTasks(self.db).get_task(self.id)["revision"], paused["revision"])

    def test_owner_cancel_rejects_revoked_enrollment_without_mutation(self):
        revision = self.call("status")["revision"]
        config = json.loads(self.file.read_text())
        config["goals"] = []
        self.file.write_text(json.dumps(config))
        before = self.db.read_bytes()
        self.call(f"cancel {revision}", False)
        self.assertEqual(self.db.read_bytes(), before)

    def test_revoke_and_unknown_action(self):
        before = self.db.read_bytes()
        self.call("status && echo x", False)
        self.call("accept 1", False)
        self.digest = "0" * 64
        self.call("status", False)
        with self.assertRaises(ValueError):
            self.owner("events 0")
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
        accepted = self.call("status")
        self.assertEqual(accepted["phase"],"user_accepted")
        with self.assertRaises(channel_tasks.InvalidTransitionError):
            self.owner(f"cancel {accepted['revision']}")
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

    def test_owner_event_replay_is_durable_private_and_goal_scoped(self):
        import copy
        store = mobile.ChannelTasks(self.db)
        baseline = self.owner("sync")["events"]["cursor"]
        other_contract = copy.deepcopy(self.contract)
        other_contract["requestId"] = "root-2"
        other = store.create_goal("work", other_contract)
        other_step = other["goalContract"]["stepIds"]["a"]
        store.add_attention("question", "OTHER_PRIVATE_TITLE",
                            task_id=other_step, body="OTHER_PRIVATE_BODY")
        question = store.add_attention(
            "question", "PRIVATE_TITLE", task_id=self.ids["a"], body="PRIVATE_BODY")
        mobile.ChannelTasks(self.db).answer_question(
            question["id"], "PRIVATE_ANSWER")

        replay = self.owner(f"events {baseline}")
        payload = json.dumps(replay, ensure_ascii=False)
        self.assertFalse(replay["resetRequired"])
        self.assertGreaterEqual(len(replay["items"]), 3)
        self.assertEqual([event["seq"] for event in replay["items"]],
                         sorted(event["seq"] for event in replay["items"]))
        self.assertTrue(any(event["kind"] == "attention_opened"
                            for event in replay["items"]))
        self.assertTrue(any(event["kind"] == "attention_closed"
                            for event in replay["items"]))
        self.assertNotIn(other_step, payload)
        for secret in ("PRIVATE_TITLE", "PRIVATE_BODY", "PRIVATE_ANSWER",
                       "OTHER_PRIVATE_TITLE", "OTHER_PRIVATE_BODY"):
            self.assertNotIn(secret, payload)
        forbidden = {"title", "body", "items", "resolution", "error",
                     "instruction", "result"}
        self.assertTrue(all(not (forbidden & set(event)) for event in replay["items"]))
        self.assertEqual(self.owner(f"events {replay['cursor']}")["items"], [])
        self.call(f"events {baseline}", False)
        self.call(f"events {baseline} {other['id']}", False)

    def test_invalid_event_kind_is_rejected_without_type_error(self):
        import copy
        store = mobile.ChannelTasks(self.db)
        store.add_attention("question", "private", task_id=self.ids["a"])
        for field in ("kind", "state", "attentionType"):
            with self.subTest(field=field):
                corrupted = copy.deepcopy(store._data)
                event = next(item for item in corrupted["mobile_events"][self.id]["events"]
                             if field in item)
                event[field] = []
                with self.assertRaises(channel_tasks.StoreCorruptError):
                    mobile.ChannelTasks._validate_data(self.db, corrupted)

    def test_legacy_ledger_without_event_streams_is_compatible(self):
        import copy
        store = mobile.ChannelTasks(self.db)
        legacy = copy.deepcopy(store._data)
        legacy.pop("mobile_events")
        migrated = mobile.ChannelTasks._validate_data(self.db, legacy)
        self.assertEqual(migrated["mobile_events"], {})

    def test_missing_retained_events_force_cursor_reset(self):
        store = mobile.ChannelTasks(self.db)
        stream = store._data["mobile_events"][self.id]
        self.assertGreater(stream["seq"], 0)
        stream["events"] = []
        replay = store.mobile_events_since(self.id, 0)
        self.assertTrue(replay["resetRequired"])
        self.assertEqual(replay["cursor"], replay["latest"])

    def test_event_journal_obeys_snapshot_compare_and_swap(self):
        writer = mobile.ChannelTasks(self.db)
        stale = mobile.ChannelTasks(self.db)
        writer.add_attention("question", "winner", task_id=self.ids["a"])
        with self.assertRaises(channel_tasks.RevisionConflictError):
            stale.add_attention("question", "stale", task_id=self.ids["a"])
        committed = mobile.ChannelTasks(self.db).mobile_events_since(self.id, 0)
        opened = [event for event in committed["items"]
                  if event["kind"] == "attention_opened"]
        self.assertEqual(len(opened), 1)

    def test_event_replay_paginates_and_resets_expired_cursors(self):
        baseline = self.owner("sync")["events"]["cursor"]
        for index in range(101):
            mobile.ChannelTasks(self.db).add_attention(
                "reply", f"reply-{index}", task_id=self.ids["a"])
        first = self.owner(f"events {baseline}")
        self.assertEqual(len(first["items"]), 100)
        self.assertTrue(first["more"])
        second = self.owner(f"events {first['cursor']}")
        self.assertEqual(len(second["items"]), 1)
        self.assertFalse(second["more"])

        for index in range(100):
            mobile.ChannelTasks(self.db).add_attention(
                "reply", f"later-{index}", task_id=self.ids["a"])
        expired = self.owner(f"events {baseline}")
        self.assertTrue(expired["resetRequired"])
        self.assertEqual(expired["items"], [])
        self.assertEqual(expired["cursor"], expired["latest"])
        refreshed = self.owner(f"events {expired['cursor']}")
        self.assertFalse(refreshed["resetRequired"])
        self.assertEqual(refreshed["items"], [])
        self.assertTrue(self.owner(f"events {expired['latest'] + 1}")["resetRequired"])

    def test_scoped_memory_and_resumable_download(self):
        import base64
        import hashlib
        import seat_files
        import mobile_download
        cfg = json.loads(self.file.read_text())
        artifact_root = seat_files.artifact_root(cfg["dataDir"])
        artifact_root.mkdir(mode=0o700)
        source = artifact_root / "report.pdf"
        source.write_bytes(b"%PDF-" + os.urandom(70000))
        source.chmod(0o600)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        text_source = artifact_root / "summary.json"
        text_content = b'{"ok":true}\n'
        text_source.write_bytes(text_content)
        text_source.chmod(0o600)
        text_digest = hashlib.sha256(text_content).hexdigest()
        cfg["goals"][0]["attachments"] = {
            "report.pdf": dict(step="a", path=str(source), sha256=digest, outputDigest=hashlib.sha256(b"reply").hexdigest()),
            "summary.json": dict(step="a", path=str(text_source), sha256=text_digest, outputDigest=hashlib.sha256(b"reply").hexdigest()),
        }
        self.file.write_text(json.dumps(cfg))
        self.call("files", False)
        self.assertFalse(self.owner("files")["files"])
        f = fixture.GoalRunnerTests
        self.factory = f.factory.__get__(self)
        self.task = f.task.__get__(self)
        for key in ("a","b"):
            f.tick(self)
            f.approve(self, key)
        f.tick(self)
        result = self.owner("results")
        sha = result["results"][0]["sha256"]
        cmd = "remember a " + sha
        with self.assertRaises(ValueError):
            self.owner(cmd)
        self.owner("accept " + result["token"] + " approved")
        self.call(cmd,False)
        self.assertEqual(self.owner(cmd), self.owner(cmd))
        visible = self.owner("files")["files"]
        self.assertEqual({row["name"] for row in visible}, {"report.pdf", "summary.json"})
        chunk = self.owner("file summary.json " + text_digest + " 0")
        self.assertEqual(base64.b64decode(chunk["base64"], validate=True), text_content)
        phone_json = self.root / "phone-summary.json"
        mobile_download.fetch(lambda request: self.owner(request), "summary.json", text_digest, phone_json)
        self.assertEqual(phone_json.read_bytes(), text_content)
        policy = dict(channel="work",memories={"bing.1":sha})
        recalled = seat_files.recall(cfg,policy)
        self.assertEqual(recalled,{"bing.1/MEMORY.md":"reply"})
        listed = seat_files.list_memories(cfg,"work",policy["memories"])
        self.assertEqual(len(listed["items"]),1)
        self.assertEqual(listed["items"][0]["seat"],"bing.1")
        self.assertEqual(listed["items"][0]["sha256"],sha)
        self.assertEqual(listed["items"][0]["preview"],"reply")
        self.assertFalse(seat_files.list_memories(cfg,"elsewhere")["items"])
        for index in range(13):
            content = f"memory {index}".encode()
            memory_digest = hashlib.sha256(content).hexdigest()
            path = seat_files.memory_path(cfg,"work","bing.1",memory_digest)
            path.write_bytes(content)
            path.chmod(0o600)
        unsafe_content = b"insecure permissions"
        unsafe_digest = hashlib.sha256(unsafe_content).hexdigest()
        unsafe_path = seat_files.memory_path(cfg,"work","bing.2",unsafe_digest)
        unsafe_path.write_bytes(unsafe_content)
        unsafe_path.chmod(0o644)
        limited = seat_files.list_memories(cfg,"work")
        self.assertEqual(len(limited["items"]),12)
        self.assertTrue(limited["truncated"])
        self.assertNotIn(unsafe_digest,{item["sha256"] for item in limited["items"]})
        with self.assertRaises(ValueError):
            seat_files.list_memories(cfg,"work",{"bing.2":unsafe_digest})
        for change in (dict(channel="elsewhere"),dict(memories={"bing.2":sha})):
            with self.assertRaises(FileNotFoundError):
                seat_files.recall(cfg,dict(policy,**change))
        self.assertNotIn(str(self.root),json.dumps(self.owner("files")))
        target = self.root/"phone.pdf"
        def interrupt(cmd):
            if not cmd.endswith(" 0"):
                raise ConnectionError
            return self.owner(cmd)
        with self.assertRaises(ConnectionError):
            mobile_download.fetch(interrupt,"report.pdf",digest,target)
        self.assertFalse(target.exists())
        def resume(cmd):
            self.assertTrue(cmd.endswith(" 49152"))
            return self.owner(cmd)
        mobile_download.fetch(resume,"report.pdf",digest,target)
        self.assertEqual(target.read_bytes(),source.read_bytes())
        source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.owner("file report.pdf " + digest + " 0")

    def test_private_notification_dedup_and_recovery(self):
        import mobile_notify
        sent = []
        previous = mobile_notify.update(self.owner("sync"), "", sent.append)
        self.assertEqual(sent, [])
        store = mobile.ChannelTasks(self.db)
        store.add_attention("question", "sensitive", task_id=self.ids["a"])
        snap = self.owner(f"sync {previous['cursor']}")
        previous = mobile_notify.update(snap, previous, sent.append)
        mobile_notify.update(self.owner(f"sync {previous['cursor']}"), previous, sent.append)
        self.assertEqual(len(sent), 1)
        self.assertIn("项新变化", sent[0])
        self.assertIn("1 项待处理", sent[0])
        self.assertNotIn("sensitive", json.dumps(previous))
        state_file = self.root / "notification-state"
        stale_tmp = state_file.with_suffix(".tmp")
        stale_tmp.write_text("stale")
        stale_tmp.chmod(0o644)
        mobile_notify.write_state(state_file, previous)
        self.assertEqual(mobile_notify.read_state(state_file), previous)
        self.assertNotIn("sensitive", state_file.read_text())
        self.assertEqual(state_file.stat().st_mode & 0o777, 0o600)
        legacy_file = self.root / "legacy-notification-state"
        legacy_file.write_text("opaque-old-hash")
        self.assertEqual(mobile_notify.read_state(legacy_file),
                         {"mark": "opaque-old-hash", "cursor": None})
        reset_sent = []
        reset_snapshot = {"status": {"phase": "ready"}, "inbox": {"items": []},
                          "events": {"items": [], "cursor": 500, "resetRequired": True}}
        mobile_notify.update(reset_snapshot, {"mark": previous["mark"], "cursor": 10},
                             reset_sent.append)
        self.assertEqual(len(reset_sent), 1)
        self.assertIn("过保留期", reset_sent[0])

    def test_watch_sync_replays_after_reconnect(self):
        baseline = self.owner("sync")["events"]["cursor"]
        mobile.ChannelTasks(self.db).add_attention(
            "question", "not-in-notification", task_id=self.ids["a"])
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", mobile.__file__, str(self.file),
             self.id, self.digest, "--owner"],
            env={"SSH_ORIGINAL_COMMAND": f"watch-sync {baseline}"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            line = process.stdout.readline()
            self.assertTrue(line)
            snapshot = json.loads(line)
            self.assertFalse(snapshot["events"]["resetRequired"])
            self.assertGreater(len(snapshot["events"]["items"]), 0)
            self.assertEqual(snapshot["events"]["cursor"],
                             snapshot["events"]["latest"])
        finally:
            process.terminate()
            process.wait(timeout=3)
            process.stdout.close()
