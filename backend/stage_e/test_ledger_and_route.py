"""Stage E Round 3 · 用户授权测试线路、调用上限与 D/E 共用 SQLite 账本（全部使用本机协议桩，不访问外网）。

运行：PYTHONPATH=backend python3 -m unittest stage_e.test_ledger_and_route -v
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from stage_e import ledger, model_config
from stage_e.model_bridge import ModelError, chat
from stage_e.orchestrator import Workbench
from stage_e.planner import local_planner
from stage_e.protocol_harness import ProtocolHarness
from stage_e.test_model_bridge import Env, good_plan


class LedgerAndRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "spans.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **kv):
        base = {"GENAI_SPANS_DB": str(self.db), "CONSOLE_DATA_DIR": str(self.dir), "STAGE_E_MODEL_ALLOW_PAID": None}
        base.update(kv)
        return Env(**base)

    def test_user_authorized_test_route_allowed_and_cost_unknown(self):
        with ProtocolHarness([{"content": good_plan("g")}] + [{"content": {
                "protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                "root": {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}}}}] * 10) as h:
            f = h.route_file(self.dir / "r.json", funding="user_authorized_test")
            with self.env(STAGE_E_MODEL_ROUTE_FILE=str(f)):
                route, diag = model_config.resolve_route()
                self.assertIsNotNone(route, diag)
                self.assertFalse(route["costKnown"])
                wb = Workbench(self.dir / "ws")
                v = wb.submit("整理本周工作清单")
                row = ledger.read_goal(v["id"])
                calls = ledger.calls_for(v["id"])
        self.assertIsNone(v["cost"]["spentMicros"])
        self.assertFalse(v["cost"]["known"])
        self.assertEqual(row["status"], v["status"])
        self.assertEqual(row["cost_known"], 0)
        self.assertIsNone(row["cost_micros"], "未知费用必须写 NULL，不能写 0")
        self.assertGreaterEqual(len(calls), 1)
        for c in calls:
            self.assertIsNone(c["actualCostUsd"])
            self.assertEqual(c["costSource"], "unpriced")

    def test_metered_route_still_blocked(self):
        with ProtocolHarness([{"content": good_plan()}]) as h:
            f = h.route_file(self.dir / "paid.json", funding="metered")
            with self.env(STAGE_E_MODEL_ROUTE_FILE=str(f)):
                route, diag = model_config.resolve_route()
            self.assertIsNone(route)
            self.assertEqual(h.requests, [])

    def test_call_cap_stops_before_request(self):
        cap_file = self.dir / "cap.json"
        with ProtocolHarness([{"content": "{}"}] * 5) as h:
            route = {"id": "harness", "baseUrl": h.base_url, "model": "m", "funding": "user_authorized_test",
                     "loopback": True, "timeoutSec": 5, "callCap": 2, "callLedger": str(cap_file)}
            with self.env():
                chat(route, [{"role": "user", "content": "a"}])
                chat(route, [{"role": "user", "content": "b"}])
                with self.assertRaises(ModelError) as cm:
                    chat(route, [{"role": "user", "content": "c"}])
                self.assertIn("model_call_cap_reached", str(cm.exception))
            self.assertEqual(len(h.requests), 2)
            self.assertEqual(h.requests[0]["body"]["max_tokens"], 4096)
        self.assertEqual(json.loads(cap_file.read_text())["used"], 2)

    def test_declaration_generated_once_per_goal(self):
        decl = {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                "root": {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}}}
        with ProtocolHarness([{"content": good_plan("g")}] + [{"content": decl}] * 10) as h:
            f = h.route_file(self.dir / "r.json", funding="user_authorized_test")
            with self.env(STAGE_E_MODEL_ROUTE_FILE=str(f)):
                wb = Workbench(self.dir / "ws")
                v = wb.submit("整理本周工作清单")
                for _ in range(3):
                    wb.view(v["id"])
            genui = [r for r in h.requests if "proposal" not in r["body"]["messages"][0]["content"]]
        self.assertLessEqual(len(genui), 1, "同一目标的界面声明不应反复请求模型")

    def test_local_goal_records_zero_only_for_local_free(self):
        with self.env(STAGE_E_MODEL_ROUTE_FILE=str(self.dir / "none.json")):
            wb = Workbench(self.dir / "ws")
            v = wb.submit("整理本周工作清单")
            row = ledger.read_goal(v["id"])
        self.assertEqual(row["cost_known"], 1)
        self.assertEqual(row["cost_micros"], 0)
        self.assertEqual(local_planner("x", "g-x")["shape"], "deliver")


if __name__ == "__main__":
    unittest.main(verbosity=2)
