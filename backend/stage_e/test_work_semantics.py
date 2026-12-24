"""Stage E Round 5 · 单一工作语义、移除业务定额、可配思考策略的回归测试（协议测试桩，不是真实模型）。

运行：PYTHONPATH=backend python3 -m unittest stage_e.test_work_semantics -v
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from stage_e import model_config, work_semantics
from stage_e.model_prompt import GENUI_SYSTEM, PLAN_SYSTEM, structural_errors
from stage_e.orchestrator import Workbench
from stage_e.planner import kernel_request, run_kernel
from stage_e.protocol_harness import ProtocolHarness


class WorkSemantics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.old = os.environ.get("STAGE_E_MODEL_ROUTE_FILE")
        os.environ.pop("STAGE_E_MODEL_ROUTE_FILE", None)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("STAGE_E_MODEL_ROUTE_FILE", None)
        else:
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = self.old
        self.tmp.cleanup()

    def run_with(self, script, goal, **route):
        with ProtocolHarness(script) as h:
            f = h.route_file(self.dir / "r.json", **route)
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(f)
            wb = Workbench(self.dir / "ws")
            v = wb.submit(goal)
        return wb, v, h

    def test_prompts_have_no_business_quotas(self):
        for bad in ("3–6", "300–800", "25–60", "至少", "必须保留"):
            self.assertNotIn(bad, PLAN_SYSTEM, bad)
            self.assertNotIn(bad, GENUI_SYSTEM, bad)
        self.assertIn("直接回答", PLAN_SYSTEM)

    def test_plain_text_answer_is_first_class_single_unit(self):
        ans = {"mode": "answer", "answer": "TCP 是面向连接的可靠传输协议；UDP 是无连接的尽力而为协议。",
               "ui": {"present": "text"}}
        wb, v, h = self.run_with([{"content": ans}], "TCP 和 UDP 有什么区别？")
        self.assertEqual(v["status"], "completed")
        self.assertEqual(len(v["kernel"]["units"]), 1)
        self.assertEqual(v["shape"], "model-answer")
        self.assertIn("UDP", v["deliverable"]["text"])
        self.assertEqual(len(h.requests), 1, "同一份工作语义已含界面意图，不应再为画界面追加模型调用")
        self.assertEqual(v["provenance"]["declaration"]["source"], "same_work_semantics")
        self.assertEqual(v["declaration"]["root"]["type"], "Code")

    def test_single_station_without_review_is_admitted(self):
        gid = "g-single"
        prop = {"mode": "work", "participants": ["writer"], "units": [
            {"id": "w", "kind": "work", "purpose": "写一段说明", "participant": "writer", "produces": ["note.md"],
             "run": {"capabilityId": "fn.fs.write", "outputs": [f"work/{gid}/note.md"],
                     "input": {"path": f"work/{gid}/note.md", "content": "单工位交付"}}}]}
        wb, v, h = self.run_with([{"content": prop}], "写一段说明")
        self.assertEqual(v["status"], "completed", v.get("kernel"))
        self.assertEqual(len(v["kernel"]["units"]), 1)

    def test_review_of_one_deliverable_does_not_force_review_of_all(self):
        gid = "g-rev"
        base = f"work/{gid}/"
        def w(uid, who, name, deps=(), reviews=None):
            u = {"id": uid, "kind": "independent_check" if reviews else "work", "purpose": uid, "participant": who,
                 "dependsOn": list(deps), "produces": [] if reviews else [name],
                 "run": {"capabilityId": "fn.fs.write", "outputs": [base + (uid + ".json" if reviews else name)],
                         "input": {"path": base + (uid + ".json" if reviews else name), "content": "内容 " + uid}}}
            if reviews:
                u["reviews"] = reviews
            return u
        prop = {"participants": [{"id": "a", "form": "temporary_executor"}, {"id": "b", "form": "temporary_executor"}], "units": [w("x", "a", "x.md"), w("y", "a", "y.md", ["x"]),
                                                     w("rx", "b", "", ["x"], reviews="x")]}
        prop["units"][1]["acceptance"] = ["acceptance"]
        req = kernel_request(gid, "目标", 1, prop)
        self.assertFalse(req["goal"]["independentReview"])
        _, plan = run_kernel("compile", req)
        self.assertEqual(plan.get("verdict"), "admitted", plan.get("errors"))
        prop["independentReview"] = True
        _, plan2 = run_kernel("compile", kernel_request(gid, "目标", 1, prop))
        self.assertEqual(plan2.get("verdict"), "rejected", "目标明确要求全面独立审查时仍须执行该要求")

    def test_no_deliverable_quota_in_structural_precheck(self):
        prop = {"participants": [{"id": "a"}], "units": [{"id": "u", "participant": "a", "produces": [],
                "run": {"capabilityId": "fn.fs.write", "outputs": [], "input": {}}}]}
        self.assertFalse([e for e in structural_errors(prop, None, "g") if e["code"] == "no_deliverable"])

    def test_long_content_is_spilled_to_artifact_reference_and_executed(self):
        long_text = "长文档内容。" * 400
        prop = {"mode": "work", "participants": ["a"], "units": [
            {"id": "doc", "kind": "work", "purpose": "写长文档", "participant": "a", "produces": ["doc.md"],
             "run": {"capabilityId": "fn.fs.write", "outputs": ["work/GID/doc.md"],
                     "input": {"path": "work/GID/doc.md", "content": long_text}}}], "ui": {"present": "text"}}
        # goal id 由服务生成，路径在提案中用占位会被拒绝；改为让桩按请求里的 goalId 生成
        def responder(body):
            user = json.loads(body["messages"][-1]["content"])
            return json.dumps(prop, ensure_ascii=False).replace("GID", user["goalId"])
        with ProtocolHarness([]) as h:
            h.responder = responder
            f = h.route_file(self.dir / "r.json")
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(f)
            wb = Workbench(self.dir / "ws")
            v = wb.submit("写一份长文档")
        self.assertEqual(v["status"], "completed")
        self.assertEqual(v["deliverable"]["text"][:6], "长文档内容。")
        m = wb.meta(v["id"])
        ref = m["proposal"]["units"][0]["run"]["input"]["content"]
        self.assertIsInstance(ref, dict, "长内容应落盘为 artifact 引用")
        self.assertTrue((wb.gdir(v["id"]) / "files" / ref["$artifact"]).is_file())
        self.assertEqual(len(m["contentRefs"]), 1)

    def test_thinking_policy_is_configurable_not_globally_disabled(self):
        self.assertEqual(model_config.thinking_policy({}), "auto")
        self.assertFalse(model_config.thinking_disabled({}))
        self.assertTrue(model_config.thinking_disabled({"thinkingPolicy": "disabled"}))
        self.assertTrue(model_config.thinking_disabled({"disableThinking": True}))
        self.assertFalse(model_config.thinking_disabled({"thinkingPolicy": "enabled", "thinkingStarvesOutput": True}))
        self.assertTrue(model_config.thinking_disabled({"thinkingPolicy": "auto", "thinkingStarvesOutput": True}))
        ans = {"mode": "answer", "answer": "好的", "ui": {"present": "text"}}
        _, _, h = self.run_with([{"content": ans}], "回答：好")
        self.assertNotIn("thinking", h.requests[0]["body"], "默认 auto 不应关闭思考")
        _, _, h2 = self.run_with([{"content": ans}], "回答：好", thinkingPolicy="disabled")
        self.assertEqual(h2.requests[0]["body"].get("thinking"), {"type": "disabled"})

    def test_model_designed_nodes_are_kept_verbatim(self):
        nodes = [{"type": "Heading", "props": {"text": "我的标题", "level": 2}},
                 {"type": "Grid", "props": {"columns": 2}, "children": [
                     {"type": "Text", "props": {"text": "左"}}, {"type": "Text", "props": {"text": "右"}}]}]
        d = work_semantics.expand_ui(nodes)
        self.assertEqual(d["root"]["children"], nodes)
        self.assertEqual(work_semantics.expand_ui("直接展示这句话")["root"]["props"]["text"], "直接展示这句话")


if __name__ == "__main__":
    unittest.main(verbosity=2)
