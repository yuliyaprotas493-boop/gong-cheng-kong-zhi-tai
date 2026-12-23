"""Two real temporary environments. Only the target HTTP transport is simulated."""
from dataclasses import asdict, replace
from email.message import Message
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ag_ui
import handoff_session as session
import model_resources as mr
import resource_config as cfg
import spend_account as account
from channel_tasks import ChannelTasks
import test_model_resources as models
import test_organization_handoff as fixture


class Session(unittest.TestCase):
    def setUp(self):
        self.src = fixture.Handoff()
        self.addCleanup(self.src.doCleanups)
        self.src.setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.control = Path(tmp.name) / "control"
        self.root = Path(tmp.name) / "target"
        for path in (self.control, self.root):
            path.mkdir(mode=0o700)
        self.db = self.root / "channel-tasks.json"
        ChannelTasks(self.db).create_channel("independent", "muse.1", members=["bing.1", "li_ritual.1"],
                                             instructions="PRIVATE_TARGET", channel_id="other")
        self.grant = replace(self.src.grant,
                             source=replace(self.src.source, environment=str(self.src.root), model="oc/model"),
                             target=replace(self.src.target, environment=str(self.root), ledger=str(self.db), model="writer"))
        self.write_grant()
        self.routes = self.root / "routes.json"
        self.route = dict(url="http://127.0.0.1:9999/run", model="writer", funding="free", reportsModel=True)
        mr.atomic_json(self.routes, dict(agent=self.route))
        self.enterContext(patch.dict(os.environ, CONSOLE_AG_UI_ROUTES_FILE=str(self.routes)))
        raw = models.policy("agent", "ag-ui", "pool", "writer", order=["default"])
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=dict(version=1, sources=[raw]))
        for seat in ("bing.1", "li_ritual.1"):
            rev = cfg.change(self.root, mr, rev, seat=seat,
                             bindings=[models.binding("agent", "ag-ui", "writer", "default", "default")])
        self.permit = self.root / "handoff-permit.json"
        self.calls = []
        self.mode = "normal"
        self.enterContext(patch.object(ag_ui.http.client.HTTPConnection, "connect", return_value=None))
        self.enterContext(patch.object(ag_ui.http.client.HTTPConnection, "request", side_effect=self.request))
        self.enterContext(patch.object(ag_ui.http.client.HTTPConnection, "getresponse", side_effect=self.response))

    def write_grant(self):
        mr.atomic_json(self.control / "grant.json", asdict(self.grant))

    def invoke(self, operation="run"):
        seat = "bing.1" if self.grant.step == "a" else "li_ritual.1"
        return session.main([operation, str(self.control), "--channel", "other", "--seat", seat])

    def authorize(self):
        policy = dict(unit="CNY", capMicros=20, routes=[
            dict(sourceId="agent", model="writer", funding="free", reserveMicros=10)],
            scopeLimits=dict(version=1, requests=[dict(**self.invoke("scope"), capMicros=10, maxCalls=1)]))
        account.configure(self.root, policy, expected_revision=0)
        mr.atomic_json(self.permit, self.invoke("describe"))

    def request(self, method, path, data, headers):
        self.calls.append(json.loads(data))
        if self.mode == "unknown":
            raise OSError("unknown outcome")
        if self.mode == "revoke":
            mr.atomic_json(self.permit, {})

    def response(self):
        call = self.calls[-1]
        ids = {k: call[k] for k in ("threadId", "runId")}
        job = json.loads(call["messages"][0]["content"])["task"]
        advice = "建议核对 " + job["instruction"]
        events = [dict(type="RUN_STARTED", **ids, metadata=dict(model="other" if self.mode == "swap" else "writer")),
                  dict(type="TEXT_MESSAGE_CHUNK", messageId="one", delta=advice),
                  dict(type="RUN_FINISHED", **ids)]
        if self.mode == "tool":
            events.insert(1, dict(type="TOOL_CALL_START"))
        response = io.BytesIO(b"".join(b"data: " + json.dumps(item).encode() + b"\n\n" for item in events))
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "text/event-stream"
        return response

    def test_consume_dependency_and_resume(self):
        self.src.tick(limit=1)
        self.src.approve("a")
        self.src.tick(limit=1)
        proof = self.src.task("a")["textExecution"]["outputDigest"]
        self.grant = replace(self.grant, step="b", evidence=(("a", proof),), snapshot=self.src.snapshot())
        self.write_grant()
        self.authorize()
        before = self.src.db.read_bytes(), self.db.read_bytes()
        result = self.invoke()
        self.assertEqual(result["state"], "review_required")
        self.assertEqual(result["advice"], "建议核对 根据 A 写说明")
        self.assertEqual(self.invoke(), result)
        # A fresh host process reads the durable receipt. No network is possible.
        code = """import sys,runpy,socket
from unittest.mock import patch
with patch.object(socket.socket, "connect", side_effect=AssertionError("network prohibited")):
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
"""
        command = [sys.executable, "-B", "-c", code, session.__file__, "run", str(self.control),
                   "--channel", "other", "--seat", "li_ritual.1"]
        self.assertEqual(json.loads(subprocess.check_output(command, cwd=Path(session.__file__).parent)), result)
        call, = self.calls
        self.assertEqual((call["tools"], call["context"], call["state"]), ([], [], {}))
        self.assertNotIn("PRIVATE", json.dumps(call))
        self.assertNotIn(str(self.src.root), json.dumps(call))
        message, = call["messages"]
        job = json.loads(message["content"])["task"]
        self.assertEqual(job["evidence"], [{"text": "reply", "digest": proof}])
        self.assertEqual(account.status(self.root)["heldMicros"], 10)
        self.assertEqual(before, (self.src.db.read_bytes(), self.db.read_bytes()))
        self.assertEqual(len(self.src.clients), 1)
        receipt, = (self.root / "resource-receipts").glob("*.json")
        mr.atomic_json(receipt, dict(json.loads(receipt.read_text()), output="forged"))
        with self.assertRaises(PermissionError):
            self.invoke()
        self.assertEqual(len(self.calls), 1)

    def test_restored_account_cannot_replay_unfunded_advice(self):
        self.authorize()
        with sqlite3.connect(":memory:") as saved:
            with account._connection(self.root) as db:
                db.backup(saved)
            self.assertEqual(self.invoke()["state"], "review_required")
            self.assertEqual(account.status(self.root)["heldMicros"], 10)
            with sqlite3.connect(self.root / account.ACCOUNT / "account.sqlite3") as db:
                saved.backup(db)
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        for _ in range(2):
            self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertEqual(len(self.calls), 1)

    def test_held_charge_must_remain_published_and_identical(self):
        self.authorize()
        first = self.invoke()
        self.assertEqual(first["state"], "review_required")
        for field, value in (("published", 0), ("scope", "unrelated"), ("route", "other"),
                             ("fingerprint", "changed"), ("reserved", 9)):
            with self.subTest(field=field):
                with account._connection(self.root, write=True) as db:
                    old = db.execute("SELECT " + field + " FROM charges").fetchone()[0]
                    db.execute("UPDATE charges SET " + field + "=?", (value,))
                self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
                with account._connection(self.root, write=True) as db:
                    db.execute("UPDATE charges SET " + field + "=?", (old,))
        self.assertEqual(self.invoke(), first)
        self.assertEqual(len(self.calls), 1)

    def test_target_overreported_hold_still_requires_exact_account_totals(self):
        self.authorize()
        self.assertEqual(self.invoke()["state"], "review_required")
        with account._connection(self.root, write=True) as db:
            db.execute("UPDATE balance SET held=held+1")
        self.assertEqual(self.invoke(), {"state": "reconciliation_required"})
        self.assertEqual(len(self.calls), 1)

    def test_scope_and_route(self):
        with self.assertRaises(PermissionError):
            self.invoke("describe")
        self.authorize()
        initial = self.grant
        for field in ("owner", "model", "project"):
            self.grant = replace(initial, target=replace(initial.target, **{field: "changed"}))
            self.write_grant()
            with self.assertRaises(PermissionError):
                self.invoke()
        self.grant = initial
        self.write_grant()
        mr.atomic_json(self.routes, dict(agent=dict(self.route, url="http://127.0.0.1:9999/other")))
        with self.assertRaises(PermissionError):
            self.invoke()
        self.assertFalse(self.calls)
        self.assertEqual(account.status(self.root)["heldMicros"], 0)

    def test_pending_source(self):
        self.src.tick(limit=1)
        self.grant = replace(self.grant, snapshot=self.src.snapshot())
        self.write_grant()
        self.authorize()
        with self.assertRaisesRegex(ValueError, "recover existing"):
            self.invoke()
        self.assertFalse(self.calls)

    def test_source_change_after_reservation(self):
        import spend_intent
        self.authorize()
        publish = spend_intent.publish

        def change(*args, **kwargs):
            sent = publish(*args, **kwargs)
            self.grant = replace(self.grant, generation=2)
            self.write_grant()
            return sent

        with patch.object(spend_intent, "publish", side_effect=change), self.assertRaises(PermissionError):
            self.invoke()
        self.assertFalse(self.calls)

    def test_revoked_while_responding(self):
        self.authorize()
        self.mode = "revoke"
        with self.assertRaises(PermissionError):
            self.invoke()
        mr.atomic_json(self.permit, self.invoke("describe"))
        self.assertEqual(self.invoke(), dict(state="reconciliation_required"))
        self.assertEqual(len(self.calls), 1)

    def check_unknown(self, mode):
        self.authorize()
        self.mode = mode
        for _ in range(2):
            self.assertEqual(self.invoke(), dict(state="reconciliation_required"))
        self.assertEqual(len(self.calls), 1)

    def test_tool_event(self):
        self.check_unknown("tool")

    def test_unknown_receipt(self):
        self.check_unknown("unknown")

    def test_changed_model(self):
        self.check_unknown("swap")
