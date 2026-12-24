"""Stage E · 协议验证通道下的生成式界面结构差异契约测试（protocol test harness，不是真实模型）。

桩按目标返回三种结构不同的 stage-e.genui/1 声明，经真实工作台、同源校验后进入现场；
断言：不同目标得到的交互结构（原语多重集与布局树）实质不同，且来源如实标为 protocol_test_harness。
这证明通道能承载模型给出的不同结构，不证明任何模型的智能。
运行：PYTHONPATH=backend python3 -m unittest stage_e.test_genui_diversity -v
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from stage_e.orchestrator import Workbench
from stage_e.planner import local_planner
from stage_e.protocol_harness import ProtocolHarness


def plan_for(text, gid):
    p = local_planner(text, gid)
    return {"proposal": p["proposal"], "stations": p["stations"]}


def walk(node, out):
    if isinstance(node, dict):
        if "type" in node:
            out.append(node["type"])
        for v in node.values():
            walk(v, out)
    elif isinstance(node, list):
        for v in node:
            walk(v, out)
    return out


def responder_for(kind):
    def respond(body):
        msgs = body.get("messages", [])
        system = msgs[0].get("content", "") if msgs else ""
        user = json.loads(msgs[-1]["content"]) if len(msgs) == 2 else None
        if "proposal" in system and user is not None:
            return plan_for(user["goal"], user["goalId"])
        if user is None:  # 纠错轮：原样返回，测试会因校验失败而暴露
            return "{}"
        ids = [a for a in user.get("actionIds", []) if a.startswith(("decision.", "unit.reconcile."))] or ["workspace.refresh"]
        return DECLS[kind](ids)
    return respond


def controls(ids):
    return [{"type": "Button", "props": {"label": a}, "action": {"$action": a}} for a in ids]


DECLS = {
    # 比较类：并列网格对照 + 指标
    "compare": lambda ids: {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model", "root": {
        "type": "Stack", "props": {"gap": 3}, "children": [
            {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}},
            {"type": "Grid", "props": {"columns": 2, "gap": 2}, "children": [
                {"type": "Section", "props": {"title": "执行回执"}, "children": [
                    {"type": "Metric", "props": {"label": "峰值内存", "value": {"$fact": "runtime.maxPeakTreeRssKb"}, "unit": "KB"}},
                    {"type": "Repeat", "props": {"source": "runtime.receipts"}, "item": [
                        {"type": "Field", "props": {"label": "能力", "value": {"$fact": "$item.capabilityId"}}}]}]},
                {"type": "Section", "props": {"title": "单元"}, "children": [
                    {"type": "Progress", "props": {"label": "完成", "done": {"$fact": "kernel.doneCount"}, "total": {"$fact": "kernel.unitCount"}}}]}]},
            {"type": "Field", "props": {"label": "费用", "value": {"$fact": "costLabel"}}},
            {"type": "Row", "props": {"gap": 2}, "children": controls(ids)}]}},
    # 工程类：代码交付为主 + 折叠的内核细节
    "engineering": lambda ids: {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model", "root": {
        "type": "Stack", "props": {"gap": 2}, "children": [
            {"type": "Row", "props": {"gap": 2}, "children": [
                {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}},
                {"type": "Status", "props": {"text": {"$fact": "statusLabel"}}}]},
            {"type": "Code", "props": {"text": {"$fact": "deliverable.text"}, "label": "交付物"}},
            {"type": "Disclosure", "props": {"title": "内核波次", "open": False}, "children": [
                {"type": "Repeat", "props": {"source": "kernel.waves"}, "item": [
                    {"type": "Text", "props": {"text": {"$fact": "$item.unitsLabel"}}}]}]},
            {"type": "Divider"},
            {"type": "Row", "props": {"gap": 1}, "children": controls(ids)}]}},
    # 审批类：决定置顶，输入与按钮
    "decision": lambda ids: {"protocol": "stage-e.genui/1", "basedOn": "server", "origin": "model", "root": {
        "type": "Stack", "props": {"gap": 2}, "children": [
            {"type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}},
            {"type": "Section", "props": {"title": "需要你决定", "tone": "attention"}, "children": [
                {"type": "Repeat", "props": {"source": "decisions"}, "item": [
                    {"type": "Stack", "props": {"gap": 1}, "children": [
                        {"type": "Text", "props": {"text": {"$fact": "$item.prompt"}, "tone": "strong"}}] + controls(ids)}]}]},
            {"type": "Notice", "props": {"text": {"$fact": "costLabel"}, "tone": "info"}}]}},
}


class Diversity(unittest.TestCase):
    def test_different_goals_get_structurally_different_surfaces(self):
        goals = [("compare", "比较三种缓存方案的读写表现"), ("engineering", "实现一个脚本并测试，然后独立复核"),
                 ("decision", "写一份发布说明并请我审批")]
        signatures, origins = {}, {}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for kind, text in goals:
                with ProtocolHarness([]) as h:
                    h.responder = responder_for(kind)
                    # 声明内容依赖运行时动作 id，这里由桩在响应时动态生成：改为包装 script 填充
                    f = h.route_file(d / (kind + ".json"))
                    old = dict(os.environ)
                    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(f)
                    os.environ["CONSOLE_DATA_DIR"] = str(d)
                    try:
                        wb = Workbench(d / ("ws-" + kind))
                        v = wb.submit(text)
                        v = wb.view(v["id"])
                    finally:
                        os.environ.clear()
                        os.environ.update(old)
                origins[kind] = v["provenance"]["declaration"]["origin"]
                signatures[kind] = sorted(walk(v["declaration"].get("root"), []))
                self.assertEqual(v["declaration"].get("origin"), "model", kind)
        print(json.dumps({"origins": origins, "primitives": signatures}, ensure_ascii=False))
        for k in origins:
            self.assertEqual(origins[k], "fallback", k)  # protocol test harness is not a model
        kinds = list(signatures)
        for i in range(len(kinds)):
            for j in range(i + 1, len(kinds)):
                a, b = set(signatures[kinds[i]]), set(signatures[kinds[j]])
                self.assertTrue(a ^ b, "%s 与 %s 结构没有实质差异" % (kinds[i], kinds[j]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
