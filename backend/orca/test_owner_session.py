"""Two real ledgers deliberately use the same local IDs and revisions."""
import http.client
import json
import threading
import unittest

import goal_web as web
import owner_memory
import owner_session
import test_mobile_goal as fixture


class Workspace(unittest.TestCase):
    def setUp(self):
        self.a, self.b = fixture.MobileTests(), fixture.MobileTests()
        for case, scope in ((self.a, "甲"), (self.b, "乙")):
            self.addCleanup(case.doCleanups)
            case.setUp()
            owner_memory.import_item(case.db, case.id, "pref", source="本人", scope=scope,
                                     text=scope + "偏好", authorized=True)
        self.assertEqual(self.a.id, self.b.id)
        server = self.server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        server.config = self.a.file
        server.auth = b"Bearer local-fixture"
        server.policy = server.repository = None
        server.owner_session = owner_session.Session(web.mobile.wake.read_config(self.a.file))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.token = None
        self.token = self.call("list")["ownerSession"]
        self.detail = self.call("detail")
        self.assertEqual(self.detail["brain"]["memories"][0]["text"], "甲偏好")

    def call(self, action, expected=200, **args):
        httpc = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        headers = {"Origin": "http://127.0.0.1:%d" % self.server.server_port,
                   "Content-Type": "application/json", "Authorization": self.server.auth.decode()}
        if self.token:
            headers["X-Owner-Session"] = self.token
        try:
            httpc.request("POST", "/api/goal-control", json.dumps(dict(action=action, id=self.a.id, **args)), headers)
            response = httpc.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, expected, action)
            if expected == 412:
                self.assertEqual(payload, {"error": "workspace_changed"})
            return payload
        finally:
            httpc.close()

    def denied(self):
        before = [case.db.read_bytes() for case in (self.a, self.b)]
        self.call("detail", 412)
        self.call("memory-withdraw", 412, ref="pref", version=1)
        self.call("command", 412, command="pause " + str(self.detail["status"]["revision"]))
        self.assertEqual(before, [case.db.read_bytes() for case in (self.a, self.b)])
        for case, scope in ((self.a, "甲"), (self.b, "乙")):
            self.assertEqual(owner_memory.list_items(case.db, case.id)[0]["text"], scope + "偏好")

    def test_switch_and_fresh_connection(self):
        self.a.file.write_text(self.b.file.read_text())
        self.denied()
        self.call("list", 412)
        self.server.owner_session = owner_session.Session(web.mobile.wake.read_config(self.a.file))
        self.denied()
        self.token = None
        self.denied()
        self.token = self.call("list")["ownerSession"]
        self.assertEqual(self.call("detail")["brain"]["memories"][0]["text"], "乙偏好")
        self.assertTrue(self.call("memory-withdraw", ref="pref", version=1)["updated"])

    def test_same_database_new_enrollment(self):
        config = json.loads(self.a.file.read_text())
        config["goals"][0]["acceptedCostMicros"] = 3
        self.a.file.write_text(json.dumps(config))
        self.call("detail")
        config["goals"][0]["enrollmentId"] = "f" * 32
        self.a.file.write_text(json.dumps(config))
        self.denied()

    def test_mobile_intake_channel_change(self):
        import seat_files
        import test_goal_planner
        from unittest.mock import patch
        c = test_goal_planner.GoalPlannerTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        test_goal_planner.ChannelTasks(c.db).create_channel(
            "other", "muse.1", instructions="other brief", members=["bing.1", "li_ritual.1"], channel_id="other")
        cfg = dict(version=1, db=str(c.db), dataDir=str(c.root), goals=[])
        conf, policy = c.root / "cfg.json", c.root / "policy.json"
        conf.write_text(json.dumps(cfg))
        c.envelope.pop("originalInput")

        def change(channel):
            policy.write_text(json.dumps(dict(source="mobile", config=str(conf), channel=channel,
                                              authorization=dict(c.envelope, objective=channel))))
            policy.chmod(0o600)

        change("work")
        for channel in ("work", "other"):
            item = seat_files.read_curated_memory(cfg, channel, "bing.1")
            seat_files.save_curated_memory(cfg, channel, "bing.1", channel + "-memory", item["digest"], item["scope"])
        self.server.config, self.server.policy = conf, policy
        self.server.owner_session = owner_session.Session(cfg)
        self.token = None
        self.token = self.call("list")["ownerSession"]
        first = self.call("memory_read", seat="bing.1")
        self.assertEqual(first["content"], "work-memory")
        change("other")
        with patch.object(web.goal_intake, "process", side_effect=AssertionError("unexpected planning")) as plan:
            self.call("list", 412)
            self.call("memory_read", 412, seat="bing.1")
            self.call("memory_save", 412, seat="bing.1", content="work edit", expectedDigest=first["digest"],
                      expectedScope=first["scope"])
            self.call("plan", 412, text="work draft", memories={}, souls={})
            plan.assert_not_called()
        self.assertEqual(seat_files.read_curated_memory(cfg, "other", "bing.1")["content"], "other-memory")
        self.token = None
        self.token = self.call("list")["ownerSession"]
        self.assertEqual(self.call("memory_read", seat="bing.1")["content"], "other-memory")
        # A policy switch after the HTTP precheck must be caught on the actual read.
        original = web.dispatch

        def switched(*args, **kwargs):
            change("work")
            return original(*args, **kwargs)

        with patch.object(web, "dispatch", switched):
            self.call("memory_read", 412, seat="bing.1")

    def test_worker_keeps_its_original_workspace(self):
        session = self.server.owner_session
        self.a.file.write_text(self.b.file.read_text())
        with self.assertRaises(owner_session.Changed):
            session.worker(web.mobile.wake.read_config)(self.a.file)
        self.assertEqual(web.mobile.wake.read_config(self.a.file)["db"], str(self.b.db))

    def test_upload_disallows_stale_policy_before_saving(self):
        self.server.policy = self.a.root / "mobile.json"
        self.server.policy.write_text(json.dumps({"config": str(self.a.file), "source": "mobile",
                                                 "channel": "work", "authorization": {}, "mobileImages": True}))
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(conn.close)
        headers = {"Origin": "http://127.0.0.1:%d" % self.server.server_port,
                   "Content-Type": "image/png", "Authorization": self.server.auth.decode(),
                   "X-Owner-Session": self.token}
        conn.request("POST", "/api/goal-image", b"x", headers)
        self.assertEqual(conn.getresponse().status, 412)
