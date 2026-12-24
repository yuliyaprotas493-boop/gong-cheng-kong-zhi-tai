"""Stage E · 模型桥协议契约测试（protocol test harness，不是真实模型）。

验证：OpenAI-compatible HTTP 请求/响应、genkernel 准入失败后的精确错误回传与自纠错（≤2 次）、
超时/HTTP 错误回退、未配置线路回退、付费线路 $0 拦截、GenUI 声明同源校验与拒绝记录。
运行：PYTHONPATH=backend python3 -m unittest stage_e.test_model_bridge -v
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from stage_e import model_config
from stage_e.model_bridge import ModelError, declare_with_model, plan_with_model
from stage_e.orchestrator import Workbench
from stage_e.planner import local_planner
from stage_e.protocol_harness import ProtocolHarness


class Env:
    def __init__(self, **kv):
        self.kv = kv

    def __enter__(self):
        self.old = {k: os.environ.get(k) for k in self.kv}
        for k, v in self.kv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def good_plan(gid="g-x"):
    p = local_planner("整理本周工作清单", gid)
    return {"proposal": p["proposal"], "stations": p["stations"]}


class ModelBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_admitted_first_try_and_labelled_harness(self):
        with ProtocolHarness([{"content": good_plan()}]) as h:
            route_file = h.route_file(self.dir / "route.json")
            route = json.loads(route_file.read_text())["sources"][0]
            route.update({"loopback": True, "configFile": str(route_file)})
            out = plan_with_model("整理本周工作清单", "g-x", route)
            self.assertEqual(out["modelTrace"]["origin"], "protocol_test_harness")
            self.assertEqual(out["modelTrace"]["attempts"][-1]["verdict"], "admitted")
            self.assertTrue(h.requests[0]["path"].endswith("/chat/completions"))
            self.assertEqual(h.requests[0]["body"]["model"], "protocol-harness")

    def test_kernel_rejection_feedback_then_repair(self):
        bad = good_plan()
        bad["proposal"]["units"][0]["dependsOn"] = ["no-such-unit"]
        with ProtocolHarness([{"content": bad}, {"content": good_plan()}]) as h:
            route = {"id": "harness", "baseUrl": h.base_url, "model": "protocol-harness", "funding": "free",
                     "protocolTestHarness": True, "timeoutSec": 5}
            out = plan_with_model("整理本周工作清单", "g-x", route)
            self.assertEqual(len(out["modelTrace"]["attempts"]), 2)
            self.assertEqual(out["modelTrace"]["attempts"][0]["verdict"], "rejected")
            repair_msg = h.requests[1]["body"]["messages"][-1]["content"]
            self.assertIn("missing_dependency", repair_msg)
            self.assertIn("no-such-unit", repair_msg)

    def test_gives_up_after_two_repairs(self):
        bad = good_plan()
        bad["proposal"]["units"][0]["dependsOn"] = ["ghost"]
        with ProtocolHarness([{"content": bad}] * 3) as h:
            route = {"id": "harness", "baseUrl": h.base_url, "model": "m", "funding": "free", "timeoutSec": 5}
            with self.assertRaises(ModelError) as cm:
                plan_with_model("整理", "g-x", route)
            self.assertEqual(str(cm.exception), "kernel_rejected_after_repairs")
            self.assertEqual(len(h.requests), 3)

    def test_no_route_falls_back_honestly(self):
        with Env(STAGE_E_MODEL_ROUTE_FILE=str(self.dir / "missing.json"), CONSOLE_DATA_DIR=str(self.dir)):
            route, diag = model_config.resolve_route()
            self.assertIsNone(route)
            wb = Workbench(self.dir / "ws")
            v = wb.submit("整理本周工作清单")
            self.assertEqual(v["provenance"]["planning"]["origin"], "local_deterministic")
            self.assertEqual(v["provenance"]["planning"]["fallbackReason"], "no_model_route_configured")
            self.assertEqual(v["provenance"]["declaration"]["origin"], "fallback")
            self.assertEqual(v["provenance"]["declaration"]["originDetail"], "local_deterministic")

    def test_paid_route_blocked_by_zero_spend_rule(self):
        with ProtocolHarness([{"content": good_plan()}]) as h:
            f = h.route_file(self.dir / "paid.json", funding="metered")
            with Env(STAGE_E_MODEL_ROUTE_FILE=str(f), STAGE_E_MODEL_ALLOW_PAID=None, CONSOLE_DATA_DIR=str(self.dir)):
                route, diag = model_config.resolve_route()
                self.assertIsNone(route)
                self.assertEqual(diag["reason"], "paid_route_not_authorized_zero_spend_rule")
            self.assertEqual(h.requests, [], "未授权付费线路不得发出任何请求")

    def test_timeout_and_http_error_fall_back(self):
        for script, label in (([{"delay": 2, "content": "{}"}], "transport"), ([{"status": 500}], "http_500")):
            with ProtocolHarness(script) as h:
                f = h.route_file(self.dir / "r.json", timeoutSec=0.5)
                with Env(STAGE_E_MODEL_ROUTE_FILE=str(f), CONSOLE_DATA_DIR=str(self.dir)):
                    wb = Workbench(self.dir / ("ws-" + label))
                    v = wb.submit("整理本周工作清单")
                    p = v["provenance"]["planning"]
                    self.assertEqual(p["origin"], "local_deterministic")
                    self.assertTrue(p["fallbackReason"].startswith(label), p)

    def test_declaration_validation_rejects_fake_fact_and_records(self):
        fake = {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                "root": {"type": "Text", "props": {"text": {"$fact": "made.up.fact"}}}}
        illegal = {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                   "root": {"type": "NotAPrimitive"}}
        good = {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                "root": {"type": "Stack", "props": {"gap": 2}, "children": [
                    {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}},
                    {"type": "Button", "props": {"label": "刷新现场"}, "action": {"$action": "workspace.refresh"}}]}}
        with ProtocolHarness([{"content": fake}, {"content": illegal}, {"content": good}]) as h:
            route = {"id": "harness", "baseUrl": h.base_url, "model": "m", "funding": "free",
                     "protocolTestHarness": True, "timeoutSec": 5}
            view = {"text": "目标", "status": "running"}
            r = declare_with_model(view, ["workspace.refresh"], route)
            self.assertEqual(len(r["rejections"]), 2)
            codes = [i["code"] for rej in r["rejections"] for i in rej["issues"]]
            self.assertIn("unknown_fact", codes)
            self.assertIn("unknown_type", codes)
            self.assertEqual(r["declaration"]["origin"], "model")

    def test_workbench_uses_harness_route_end_to_end_labelled(self):
        with ProtocolHarness([{"content": good_plan("g")}] * 1 + [{"content": {
                "protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model",
                "root": {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}}}}] * 40) as h:
            f = h.route_file(self.dir / "r.json")
            with Env(STAGE_E_MODEL_ROUTE_FILE=str(f), CONSOLE_DATA_DIR=str(self.dir)):
                wb = Workbench(self.dir / "ws")
                v = wb.submit("整理本周工作清单")
                self.assertEqual(v["provenance"]["planning"]["origin"], "protocol_test_harness")
                self.assertTrue(v["planner"].startswith("model:"))
                self.assertEqual(v["provenance"]["declaration"]["origin"], "fallback")
                self.assertIn(v["provenance"]["declaration"]["originDetail"], ("protocol_test_harness", "local_deterministic"))
                self.assertIn(v["status"], ("completed", "awaiting_decision", "blocked"))


    def test_extract_json_strips_think_tags_and_route_options(self):
        from stage_e.model_bridge import extract_json
        from stage_e.model_config import resolve_route
        self.assertEqual(extract_json("<think>plan</think>{\"a\": 1}"), {"a": 1})
        self.assertEqual(extract_json("<think>x\ny</think>```json\n{\"b\": 2}\n```"), {"b": 2})
        f = self.dir / "route-opts.json"
        f.write_text(json.dumps({"sources": [{
            "id": "r1", "adapter": "openai-compatible", "baseUrl": "http://127.0.0.1:9999/v1",
            "model": "m", "funding": "free", "disableThinking": True, "extraBody": {"top_p": 0.9}
        }]}), encoding="utf-8")
        with Env(STAGE_E_MODEL_ROUTE_FILE=str(f), CONSOLE_DATA_DIR=str(self.dir)):
            route, diag = resolve_route()
            self.assertEqual(diag["reason"], "configured")
            self.assertEqual(route["maxTokens"], 4096)
            self.assertTrue(route["disableThinking"])
            self.assertEqual(route["extraBody"], {"top_p": 0.9})

if __name__ == "__main__":
    unittest.main(verbosity=2)
