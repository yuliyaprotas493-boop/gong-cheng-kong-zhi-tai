"""Stage E Round 5 · 有界 stderr 自修复、多复核工位拆分、task_passed / integrity_passed 拆分回归测试。

运行：PYTHONPATH=backend python3 -m unittest stage_e.test_round5_repair_review -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "genorg"))

from stage_e import handoff  # noqa: E402
from stage_e.model_bridge import derive_stations  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402
from stage_e.protocol_harness import ProtocolHarness  # noqa: E402
from stage_e.station_plan import station_key_for_unit  # noqa: E402


def buggy_proposal() -> dict:
    base = "work/__GOALID__/"
    code = ("import pathlib\n"
            "p=pathlib.Path('" + base + "chain.py')\n"
            "p.write_text('def double(x):\\n    return x + x\\n', encoding='utf-8')\n"
            "assert 1 + 1 == 3, 'deliberate bug'\n")
    return {"participants": [{"id": "coder", "form": "temporary_executor"}], "units": [
        {"id": "impl", "kind": "work", "purpose": "写代码并自测", "participant": "coder", "produces": ["chain.py"],
         "acceptance": ["acceptance"],
         "run": {"capabilityId": "cmd.python3", "outputs": [base + "chain.py"], "input": {"args": ["-c", code]}}}]}


def writing_proposal() -> dict:
    base = "work/__GOALID__/"

    def w(uid, who, name, deps=(), reviews=None, kind=None):
        out = base + ((uid + ".json") if reviews else name)
        u = {"id": uid, "kind": kind or ("independent_check" if reviews else "work"), "purpose": uid, "participant": who,
             "dependsOn": list(deps), "produces": [] if reviews else [name], "acceptance": [],
             "run": {"capabilityId": "fn.fs.write", "outputs": [out], "input": {"path": out, "content": "内容 " + uid}}}
        if reviews:
            u["reviews"] = reviews
        return u
    units = [w("u1", "架构师", "constraints.md"),
             w("u1r", "风险评审员", "", ["u1"], "u1"),
             w("u2", "架构师", "adr.md", ["u1", "u1r"]),
             w("u3", "风险评审员", "risk.md", ["u2"]),
             w("u3r", "文档定稿人", "", ["u3"], "u3"),
             w("u4", "风险评审员", "", ["u2", "u3", "u3r"], "u2"),
             w("u5", "文档定稿人", "adr-final.md", ["u2", "u3", "u4"]),
             w("u5r", "风险评审员", "", ["u5"], "u5"),
             w("u6", "文档定稿人", "", ["u5", "u5r"], kind="user_decision")]
    units[6]["acceptance"] = ["acceptance"]
    units[-1]["produces"] = []
    units[-1]["run"] = {"kind": "decision", "decisionType": "approval", "outputs": [base + "decision.json"], "prompt": "定稿？"}
    return {"participants": [{"id": x, "form": "temporary_executor"} for x in ("架构师", "风险评审员", "文档定稿人")],
            "units": units, "relations": []}


class Round5(unittest.TestCase):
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

    def test_bounded_stderr_repair_fixes_failing_sandbox_unit(self):
        fixed = ("import pathlib\n"
                 "p=pathlib.Path('work/__GOALID__/chain.py')\n"
                 "p.write_text('def double(x):\\n    return x + x\\n', encoding='utf-8')\n"
                 "assert 1 + 1 == 2\n")
        harness = ProtocolHarness([])
        def responder(body):
            payload = json.loads(body["messages"][-1]["content"])
            gid = payload["unit"]["outputs"][0].split("/")[1]
            return json.dumps({"args": ["-c", fixed.replace("__GOALID__", gid)]}, ensure_ascii=False)
        harness.responder = responder
        with harness:
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(harness.route_file(self.dir / "r.json"))
            wb = Workbench(self.dir / "ws")
            v = wb.submit("写一个脚本", buggy_proposal())
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "completed", m["log"])
        self.assertEqual(len(m["repairs"]), 1)
        rep = m["repairs"][0]
        self.assertEqual(rep["result"], "passed")
        self.assertNotEqual(rep["failureReceipt"]["exitCode"], 0)
        self.assertIn("AssertionError", rep["failureReceipt"]["stderr"])
        self.assertEqual(rep["rerunReceipt"]["exitCode"], 0)
        self.assertTrue(rep["modelCalls"])
        fixed_code = (wb.gdir(v["id"]) / "files" / "work" / v["id"] / "chain.py").read_text()
        self.assertIn("x + x", fixed_code)

    def test_repair_is_bounded_and_failure_stays_honest(self):
        harness = ProtocolHarness([])
        harness.responder = lambda body: json.dumps(buggy_proposal()["units"][0]["run"]["input"], ensure_ascii=False)
        with harness:
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(harness.route_file(self.dir / "r.json"))
            wb = Workbench(self.dir / "ws")
            v = wb.submit("写一个脚本", buggy_proposal())
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "blocked")
        self.assertEqual(len(m["repairs"]), 2, "最多修复 2 次，不得无限循环")
        self.assertTrue(all(r["result"] == "failed_again" for r in m["repairs"]))
        ver = handoff.independent_verify(wb, v["id"])
        self.assertFalse(ver["task_passed"])
        self.assertIn("integrity_passed", ver)
        self.assertNotEqual(ver["overall"], "task_and_integrity_passed")

    def test_multi_review_stations_activate(self):
        prop = writing_proposal()
        keys = {s["key"]: s for s in derive_stations(prop, "g")}
        self.assertIn("风险评审员", keys)
        self.assertEqual(keys["风险评审员"]["seat"], "gong.1", "既写作又复核的参与者，其写作部分应是普通工位")
        self.assertIn("风险评审员::review::架构师", keys)
        self.assertIn("风险评审员::review::文档定稿人", keys)
        self.assertEqual(keys["文档定稿人::review::风险评审员"]["reviewOf"], "风险评审员")
        u3r = next(u for u in prop["units"] if u["id"] == "u3r")
        self.assertEqual(station_key_for_unit(prop, u3r), "文档定稿人::review::风险评审员")
        wb = Workbench(self.dir / "ws")
        v = wb.submit("撰写 ADR，定稿前审批", writing_proposal())
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "awaiting_decision", m["log"])
        self.assertFalse([x for x in m["log"] if x.get("error") == "station not activatable"])
        states = {u["id"]: u["state"] for u in v["kernel"]["units"]}
        self.assertEqual(states["u5r"], "done")

    def test_blocked_task_is_not_reported_as_task_passed(self):
        wb = Workbench(self.dir / "ws")
        v = wb.submit("写一个脚本", buggy_proposal())
        self.assertEqual(v["status"], "blocked")
        self.assertFalse(v["task_passed"])
        ver = handoff.independent_verify(wb, v["id"])
        self.assertFalse(ver["task_passed"])
        self.assertTrue(ver["integrity_passed"], ver.get("failing"))
        self.assertEqual(ver["overall"], "integrity_passed_task_not_passed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
