import http.client
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import goal_schedule as schedule
import goal_web as web
import goal_intake
import test_goal_planner as fixture


class ScheduleTests(unittest.TestCase):
    setUp = fixture.GoalPlannerTests.setUp
    factory = fixture.GoalPlannerTests.factory

    def setup_policy(self, *, expires=None, private=True):
        config = self.root / "schedule-config.json"
        config.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.root), goals=[])))
        authorization = dict(self.envelope)
        authorization.pop("originalInput")
        if expires is not None:
            authorization["expiresAt"] = expires
        policy = dict(source="mobile", config=str(config.resolve()), channel="work",
                      authorization=authorization)
        policy_path = self.root / "schedule-policy.json"
        policy_path.write_text(json.dumps(policy))
        if private:
            policy_path.chmod(0o600)
        return config, policy_path, policy

    def create(self, path, policy, *, now=None, start=None, interval=60, count=2, prompt="Review the weekly report"):
        current = time.time() if now is None else now
        first = int(current) + 61 if start is None else start
        return schedule.create(path, policy, prompt=prompt, start_at=first,
                               interval_seconds=interval, count=count, now=current)

    def test_create_is_bounded_private_and_idempotent(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=3, now=now)
        duplicate = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                    interval_seconds=60, count=3, now=now + 10)
        self.assertTrue(created["created"])
        self.assertFalse(duplicate["created"])
        self.assertEqual(created["schedule"]["id"], duplicate["schedule"]["id"])
        self.assertEqual(schedule.list_schedules(path)["schedules"], [created["schedule"]])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text())["version"], 2)

    def test_repository_scope_is_validated_deduplicated_and_carried_to_proposal(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, repository="acme/ledger", now=now)
        duplicate = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                    interval_seconds=60, count=2, repository="acme/ledger", now=now + 1)
        other_repo = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                     interval_seconds=60, count=2, repository="acme/console", now=now)
        self.assertTrue(created["created"])
        self.assertFalse(duplicate["created"])
        self.assertTrue(other_repo["created"])
        self.assertNotEqual(created["schedule"]["id"], other_repo["schedule"]["id"])
        self.assertEqual(created["schedule"]["repository"], "acme/ledger")

        calls = []
        self.assertTrue(schedule.process_due(
            path, policy, now=first,
            process=lambda current_policy, command, text, *, now=None:
                calls.append((current_policy, command, text, now)) or {"state": "proposal_ready"}))
        scheduled_policy, command, text, scheduled_at = calls[0]
        self.assertEqual((command, text, scheduled_at), ("plan", "Review the weekly report", first))
        envelope = goal_intake.request(scheduled_policy, "schedule", text, scheduled_at)
        self.assertIn("Repository scope: acme/ledger", envelope["originalInput"])
        self.assertIn("Scheduled task request:\nReview the weekly report", envelope["originalInput"])
        self.assertEqual(envelope["requestId"], "sched_" + created["schedule"]["id"][:50] + "-0")

        for repository in ("", "acme", "../console", "acme/../console", True):
            with self.subTest(repository=repository), self.assertRaises(ValueError):
                schedule.create(path, policy, prompt="another task", start_at=first,
                                interval_seconds=60, count=1, repository=repository, now=now)

    def test_version_one_registry_is_read_and_migrated_on_next_write(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = self.create(path, policy, now=now, start=first, count=1)
        legacy = json.loads(path.read_text())
        legacy["version"] = 1
        for row in legacy["schedules"]:
            row.pop("repository")
        path.write_text(json.dumps(legacy))
        path.chmod(0o600)

        listed = schedule.list_schedules(path)["schedules"]
        self.assertEqual(listed[0]["id"], created["schedule"]["id"])
        self.assertIsNone(listed[0]["repository"])
        self.assertEqual(json.loads(path.read_text())["version"], 1)
        schedule.disable(path, created["schedule"]["id"], now=now)
        migrated = json.loads(path.read_text())
        self.assertEqual(migrated["version"], 2)
        self.assertIsNone(migrated["schedules"][0]["repository"])

    def test_bounds_and_authorization_expiry_are_enforced(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        attempts = [
            dict(prompt=" ", start_at=first, interval_seconds=60, count=1),
            dict(prompt="task", start_at=int(now) + 59, interval_seconds=60, count=1),
            dict(prompt="task", start_at=first, interval_seconds=59, count=1),
            dict(prompt="task", start_at=first, interval_seconds=schedule.MAX_INTERVAL + 1, count=1),
            dict(prompt="task", start_at=first, interval_seconds=60, count=101),
            dict(prompt="task", start_at=first, interval_seconds=60, count=True),
            dict(prompt="task", start_at=first, interval_seconds=60, count=2,
                 expires_at=first + 60),
        ]
        for item in attempts:
            expires = item.pop("expires_at", None)
            authorization = dict(policy["authorization"])
            if expires is not None:
                authorization["expiresAt"] = expires
            current_policy = dict(policy, authorization=authorization)
            with self.subTest(item=item, expires=expires), self.assertRaises(ValueError):
                schedule.create(path, current_policy, **item, now=now)
        self.assertFalse(path.exists())

    def test_worker_skips_missed_slots_and_creates_one_review_only_proposal(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=3, now=now)
        calls = []

        def run(current_policy, command, text, *, now=None):
            calls.append((current_policy, command, text, now))
            return goal_intake.process(current_policy, command, text, factory=self.factory, now=now)

        late = first + 2 * 60
        self.assertTrue(schedule.process_due(path, policy, now=late, process=run))
        self.assertFalse(schedule.process_due(path, policy, now=late, process=run))
        self.assertEqual(len(calls), 1)
        passed_policy, command, prompt, scheduled_at = calls[0]
        self.assertEqual((command, prompt, scheduled_at), ("plan", "Review the weekly report", late))
        self.assertEqual(passed_policy["source"], "schedule")
        self.assertEqual(passed_policy["authorization"]["requestId"], "sched_" + created["schedule"]["id"][:50])
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(fixture.ChannelTasks(self.db).list_tasks(), [])
        plans = web.dispatch(self.root / "schedule-config.json", None, {"action": "proposals"})["items"]
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["source"], "本机周期任务 " + created["schedule"]["id"][:16])
        current = schedule.list_schedules(path)["schedules"][0]
        self.assertEqual((current["state"], current["nextSlot"], current["skippedSlots"]), ("completed", 3, 2))

        missed_path = self.root / "fully-missed-schedule.json"
        missed_start = first + 10
        schedule.create(missed_path, policy, prompt="Review missed work", start_at=missed_start,
                        interval_seconds=60, count=2, now=now)
        self.assertFalse(schedule.process_due(
            missed_path, policy, now=missed_start + 120,
            process=lambda *args, **kwargs: self.fail("fully missed schedule ran")))
        missed = schedule.list_schedules(missed_path)["schedules"][0]
        self.assertEqual((missed["state"], missed["enabled"], missed["nextSlot"], missed["skippedSlots"]),
                         ("completed", False, 2, 2))

    def test_inflight_slot_recovers_with_same_id_and_disable_blocks_future_work(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)
        calls = []

        def fail_once(current_policy, command, prompt, *, now=None):
            calls.append((current_policy, now))
            raise OSError("simulated restart boundary")

        self.assertTrue(schedule.process_due(path, policy, now=first, process=fail_once))
        recovering = schedule.list_schedules(path, now=first + 1)["schedules"][0]
        self.assertTrue(recovering["inProgress"])
        self.assertEqual(recovering["state"], "resource_waiting")
        self.assertFalse(schedule.process_due(path, policy, now=first + 2, process=fail_once))
        self.assertTrue(schedule.process_due(path, policy, now=first + 6,
                                             process=lambda p, c, t, *, now=None: {"state": "proposal_ready"}))
        self.assertEqual(len(calls), 1)
        self.assertEqual(schedule.list_schedules(path)["schedules"][0]["nextSlot"], 1)
        stopped = schedule.disable(path, created["schedule"]["id"], now=first + 7)
        self.assertTrue(stopped["disabled"])
        self.assertEqual(stopped["schedule"]["state"], "disabled")
        self.assertFalse(schedule.process_due(path, policy, now=first + 60,
                                              process=lambda *args, **kwargs: self.fail("disabled schedule ran")))

    def test_pause_blocks_future_slots_and_resume_skips_missed_slots(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=4, now=now)
        paused = schedule.pause(path, created["schedule"]["id"], now=now + 1)
        self.assertTrue(paused["paused"])
        self.assertEqual((paused["schedule"]["state"], paused["schedule"]["enabled"],
                          paused["schedule"]["nextAt"]), ("paused", False, None))
        self.assertFalse(schedule.process_due(path, policy, now=first + 1,
                                              process=lambda *args, **kwargs: self.fail("paused schedule ran")))
        self.assertFalse(schedule.pause(path, created["schedule"]["id"], now=first + 2)["paused"])

        resumed_at = first + 2 * 60 + 5
        resumed = schedule.resume(path, created["schedule"]["id"], policy, now=resumed_at)
        self.assertTrue(resumed["resumed"])
        self.assertEqual((resumed["schedule"]["nextSlot"], resumed["schedule"]["skippedSlots"],
                          resumed["schedule"]["nextAt"]), (2, 2, first + 2 * 60))
        calls = []
        self.assertTrue(schedule.process_due(
            path, policy, now=resumed_at,
            process=lambda _policy, _command, _prompt, *, now=None: calls.append(now) or {"state": "proposal_ready"}))
        self.assertEqual(calls, [first + 2 * 60])
        current = schedule.list_schedules(path, now=resumed_at)["schedules"][0]
        self.assertEqual((current["state"], current["nextSlot"], current["skippedSlots"]), ("active", 3, 2))
        self.assertFalse(schedule.process_due(path, policy, now=resumed_at,
                                              process=lambda *args, **kwargs: self.fail("missed slots replayed")))
        self.assertTrue(schedule.process_due(
            path, policy, now=first + 3 * 60,
            process=lambda *args, **kwargs: {"state": "proposal_ready"}))
        self.assertEqual(schedule.list_schedules(path)["schedules"][0]["state"], "completed")

    def test_pause_rejects_claimed_slots_and_resume_rechecks_authorization_and_capacity(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)
        self.assertTrue(schedule.process_due(path, policy, now=first,
                                             process=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("retry"))))
        with self.assertRaisesRegex(ValueError, "claimed slot"):
            schedule.pause(path, created["schedule"]["id"], now=first + 1)
        self.assertTrue(schedule.process_due(path, policy, now=first + 5,
                                             process=lambda *args, **kwargs: {"state": "proposal_ready"}))
        self.assertTrue(schedule.pause(path, created["schedule"]["id"], now=first + 6)["paused"])
        changed = dict(policy, authorization=dict(policy["authorization"], boundaries="different scope"))
        with self.assertRaisesRegex(ValueError, "authorization changed"):
            schedule.resume(path, created["schedule"]["id"], changed, now=first + 7)

        self.create(path, policy, now=first + 7, start=int(first + 7) + 61,
                    prompt="Another schedule", count=1)
        with patch.object(schedule, "MAX_ACTIVE", 1):
            with self.assertRaisesRegex(ValueError, "capacity reached"):
                schedule.resume(path, created["schedule"]["id"], policy, now=first + 8)

    def test_resume_after_all_remaining_slots_expire_marks_them_skipped(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)
        schedule.pause(path, created["schedule"]["id"], now=now + 1)
        result = schedule.resume(path, created["schedule"]["id"], policy, now=first + 2 * 60)
        self.assertFalse(result["resumed"])
        self.assertEqual((result["schedule"]["state"], result["schedule"]["nextSlot"],
                          result["schedule"]["skippedSlots"]), ("completed", 2, 2))

    def test_disabling_preserves_claimed_slot_retry_but_blocks_future_slots(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)

        def fail_once(*args, **kwargs):
            raise OSError("temporary planning interruption")

        self.assertTrue(schedule.process_due(path, policy, now=first, process=fail_once))
        stopped = schedule.disable(path, created["schedule"]["id"], now=first + 1)
        self.assertFalse(stopped["schedule"]["enabled"])
        self.assertTrue(stopped["schedule"]["inProgress"])
        self.assertTrue(schedule.process_due(
            path, policy, now=first + 5,
            process=lambda *args, **kwargs: {"state": "proposal_ready"}))
        current = schedule.list_schedules(path)["schedules"][0]
        self.assertEqual((current["state"], current["enabled"], current["nextSlot"], current["inProgress"]),
                         ("disabled", False, 1, False))
        self.assertFalse(schedule.process_due(
            path, policy, now=first + 60,
            process=lambda *args, **kwargs: self.fail("future slot ran after disable")))

    def test_retry_reuses_per_slot_request_id_and_distinguishes_next_slot(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)
        request_ids = []

        def run(current_policy, command, text, *, now=None):
            request_ids.append(goal_intake.request(current_policy, current_policy["source"], text, now)["requestId"])
            if len(request_ids) == 1:
                raise OSError("retry this slot")
            return {"state": "proposal_ready"}

        self.assertTrue(schedule.process_due(path, policy, now=first, process=run))
        self.assertFalse(schedule.process_due(path, policy, now=first + 4, process=run))
        self.assertTrue(schedule.process_due(path, policy, now=first + 5, process=run))
        self.assertTrue(schedule.process_due(path, policy, now=first + 60, process=run))
        base = "sched_" + created["schedule"]["id"][:50]
        self.assertEqual(request_ids, [base + "-0", base + "-0", base + "-1"])

    def test_retry_backoff_is_bounded_and_exhaustion_disables_schedule(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                        interval_seconds=60, count=1, now=now)
        offsets = [0]
        for delay in schedule.RETRY_DELAYS:
            offsets.append(offsets[-1] + delay)

        def fail(*args, **kwargs):
            raise OSError("temporary failure")

        for index, offset in enumerate(offsets):
            self.assertTrue(schedule.process_due(path, policy, now=first + offset, process=fail))
            state = schedule.list_schedules(path)["schedules"][0]
            if index < len(schedule.RETRY_DELAYS):
                self.assertEqual(state["state"], "resource_waiting")
                self.assertEqual(state["retryAt"], first + offset + schedule.RETRY_DELAYS[index])
                self.assertFalse(schedule.process_due(path, policy, now=state["retryAt"] - 1, process=fail))
        final = schedule.list_schedules(path)["schedules"][0]
        self.assertEqual((final["state"], final["enabled"], final["inProgress"]), ("failed", False, False))

    def test_policy_change_and_expiry_stop_future_slots(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        now = time.time()
        first = int(now) + 61
        created = schedule.create(path, policy, prompt="Review the weekly report", start_at=first,
                                  interval_seconds=60, count=2, now=now)
        changed = dict(policy, authorization=dict(policy["authorization"], boundaries="different scope"))
        self.assertFalse(schedule.process_due(path, changed, now=now + 1,
                                              process=lambda *args, **kwargs: self.fail("changed policy ran")))
        record = schedule.list_schedules(path)["schedules"][0]
        self.assertFalse(record["enabled"])
        self.assertEqual(record["state"], "authorization_changed")

        path2 = self.root / "expired-schedule.json"
        policy2 = dict(policy, authorization=dict(policy["authorization"]))
        another = schedule.create(path2, policy2, prompt="Review a report", start_at=first,
                                  interval_seconds=60, count=1, now=now)
        expired = dict(policy2, authorization=dict(policy2["authorization"], expiresAt=first - 1))
        self.assertTrue(schedule.process_due(path2, expired, now=first,
                                             process=lambda *args, **kwargs: self.fail("expired policy ran")))
        record2 = schedule.list_schedules(path2)["schedules"][0]
        self.assertEqual(record2["state"], "authorization_expired")
        self.assertFalse(record2["enabled"])
        self.assertEqual(another["schedule"]["id"], schedule.list_schedules(path2)["schedules"][0]["id"])

    def test_registry_fails_closed_on_permissions_corruption_and_symlink(self):
        _, _, policy = self.setup_policy()
        path = schedule.registry_path(self.root)
        created = self.create(path, policy)
        original = path.read_bytes()
        invalid = json.loads(original)
        invalid["schedules"][0]["state"] = "paused"
        path.write_text(json.dumps(invalid))
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            schedule.list_schedules(path)
        path.write_bytes(original)
        path.chmod(0o600)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            schedule.list_schedules(path)
        path.chmod(0o600)
        path.write_text("not json")
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            schedule.list_schedules(path)
        path.unlink()
        target = self.root / "outside.json"
        target.write_text(json.dumps({"version": 1, "schedules": []}))
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            schedule.disable(path, created["schedule"]["id"])

    def test_policy_loader_requires_private_regular_file_and_valid_authorization(self):
        config, policy_path, policy = self.setup_policy(private=False)
        with self.assertRaises(ValueError):
            schedule.load_policy(policy_path, config)
        policy_path.chmod(0o600)
        self.assertTrue(schedule.policy_available(policy_path, config))
        missing_channel = dict(policy, channel="not-configured")
        self.assertFalse(schedule.policy_available(missing_channel, config))
        expired = dict(policy, authorization=dict(policy["authorization"], expiresAt=time.time() - 1))
        self.assertFalse(schedule.policy_available(expired, config))
        symlink = self.root / "policy-link.json"
        symlink.symlink_to(policy_path)
        with self.assertRaises(ValueError):
            schedule.load_policy(symlink, config)

    def test_workspace_source_startup_argument_requires_and_validates_repository(self):
        source = self.root / "workspace-source"
        # 同 test_repository_workspace：owner-controlled 0o700，chmod 免疫 umask
        source.mkdir()
        os.chmod(source, 0o700)
        for args in (("init", "-b", "main"), ("config", "user.name", "Workspace Fixture"),
                     ("config", "user.email", "workspace@example.invalid"),
                     ("remote", "add", "origin", "https://github.com/acme/ledger.git")):
            subprocess.run(["git", "-C", str(source), *args], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        (source / "README.md").write_text("workspace source\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(source), "add", "README.md"], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "-C", str(source), "commit", "-m", "base"], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        self.assertIsNone(web.configured_repository_workspace_source(None, None))
        with self.assertRaisesRegex(ValueError, "requires --repository"):
            web.configured_repository_workspace_source(source, None)
        with self.assertRaisesRegex(ValueError, "origin does not match"):
            web.configured_repository_workspace_source(source, "acme/other")
        self.assertEqual(web.configured_repository_workspace_source(source, "acme/ledger"),
                         source.resolve())

    def test_owner_api_exposes_create_pause_resume_disable_and_keeps_disable_available_without_intake(self):
        config, policy_path, policy = self.setup_policy()
        registry = schedule.registry_path(self.root)
        source = self.root / "repository-source"
        source.mkdir()
        os.chmod(source, 0o700)
        for args in (("init", "-b", "main"), ("config", "user.name", "Schedule Fixture"),
                     ("config", "user.email", "schedule@example.invalid"),
                     ("remote", "add", "origin", "https://github.com/acme/ledger.git")):
            subprocess.run(["git", "-C", str(source), *args], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        (source / "README.md").write_text("schedule workspace fixture\n")
        subprocess.run(["git", "-C", str(source), "add", "README.md"], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "-C", str(source), "commit", "-m", "base"], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        server.auth = b"Bearer " + b"schedule" + b"-fixture"
        server.config = config
        server.policy = policy_path
        server.repository = "acme/ledger"
        server.repository_workspace_source = source
        server.schedule_registry = registry
        server.github_issue_policy = None
        server.github_issue_queue = None
        server.github_check_run_policy = None
        server.github_check_run_queue = None
        server.github_review_policy = None
        server.github_review_queue = None
        server.linear_issue_policy = None
        server.linear_issue_queue = None
        server.linear_event_secret = ""
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def send(body, auth="Bearer " + "schedule" + "-fixture"):
            # schedule_workspace create 服务端要跑多次 git 子进程（clone 预算
            # 120 秒），客户端 5 秒在并发负载下必然误超时；对齐到 60 秒仍有界。
            conn = http.client.HTTPConnection(*server.server_address, timeout=60)
            try:
                origin = "http://127.0.0.1:" + str(server.server_port)
                conn.request("POST", "/api/goal-control", json.dumps(body), {
                    "Content-Type": "application/json", "Authorization": auth, "Origin": origin})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        self.assertEqual(send({"action": "schedule_list"}, auth="")[0], 403)
        self.assertEqual(send({"action": "schedule_list"})[1], {"enabled": True, "schedules": []})
        now = time.time()
        body = {"action": "schedule_create", "prompt": "Review the weekly report", "repository": "acme/ledger",
                "startAt": int(now) + 61, "intervalSeconds": 60, "count": 2}
        status, created = send(body)
        self.assertEqual(status, 200)
        self.assertTrue(created["created"])
        self.assertEqual(created["schedule"]["repository"], "acme/ledger")
        self.assertEqual(send(dict(body, extra="rejected"))[0], 409)
        workspace_status = send({"action": "schedule_workspace", "scheduleId": created["schedule"]["id"],
                                 "operation": "list"})
        self.assertEqual(workspace_status[0], 200)
        self.assertFalse(workspace_status[1]["exists"])
        workspace_created = send({"action": "schedule_workspace", "scheduleId": created["schedule"]["id"],
                                  "operation": "create"})
        self.assertEqual(workspace_created[0], 200)
        self.assertTrue(workspace_created[1]["exists"])
        self.assertTrue(Path(workspace_created[1]["path"], "README.md").is_file())
        workspace_container = Path(workspace_created[1]["path"]).parent
        workspace_record = web.repository_workspace._read_record(workspace_container)
        workspace_record["phase"] = "creating"
        web.repository_workspace._write_record(workspace_container, workspace_record)
        recovery_request = {"action": "schedule_workspace", "scheduleId": created["schedule"]["id"],
                            "operation": "recover"}
        self.assertEqual(send(recovery_request, auth="")[0], 403)
        recovered_workspace = send(recovery_request)
        self.assertEqual(recovered_workspace[0], 200, recovered_workspace[1])
        self.assertEqual(recovered_workspace[1]["phase"], "ready")
        repeated_workspace = send({"action": "schedule_workspace", "scheduleId": created["schedule"]["id"],
                                   "operation": "create"})
        self.assertEqual(repeated_workspace[1]["path"], workspace_created[1]["path"])
        server.repository = "acme/other"
        mismatched_workspace = send({"action": "schedule_workspace", "scheduleId": created["schedule"]["id"],
                                     "operation": "create"})
        self.assertEqual(mismatched_workspace[0], 200)
        self.assertFalse(mismatched_workspace[1]["enabled"])
        server.repository = "acme/ledger"
        policy_path.chmod(0o644)
        self.assertFalse(send({"action": "schedule_list"})[1]["enabled"])
        self.assertEqual(send(dict(body, prompt="Another schedule"))[0], 409)
        paused = send({"action": "schedule_pause", "scheduleId": created["schedule"]["id"]})
        self.assertEqual((paused[0], paused[1]["schedule"]["state"]), (200, "paused"))
        self.assertEqual(send({"action": "schedule_pause", "scheduleId": created["schedule"]["id"],
                               "extra": True})[0], 409)
        self.assertEqual(send({"action": "schedule_resume", "scheduleId": created["schedule"]["id"]})[0], 409)
        policy_path.chmod(0o600)
        resumed = send({"action": "schedule_resume", "scheduleId": created["schedule"]["id"]})
        self.assertEqual((resumed[0], resumed[1]["schedule"]["state"]), (200, "active"))
        stopped = send({"action": "schedule_disable", "scheduleId": created["schedule"]["id"]})
        self.assertEqual(stopped[0], 200)
        self.assertEqual(stopped[1]["schedule"]["state"], "disabled")

        server.policy = None
        status, listing = send({"action": "schedule_list"})
        self.assertEqual(status, 200)
        self.assertFalse(listing["enabled"])
        self.assertEqual(len(listing["schedules"]), 1)
        self.assertEqual(send({"action": "schedule_disable", "scheduleId": created["schedule"]["id"]})[0], 200)


if __name__ == "__main__":
    unittest.main()
