#!/usr/bin/env python3
"""Stage E Round 2 · 三类真实任务等预算对比（可复验）。

三类任务：比较选型 / 工程脚本并独立复核 / 写作并请用户审批。预算口径一致：额外付费 $0，只用本机零费用能力。
三个维度：
  1. Stage E 生成式工作台（当前候选，真实 goal 提交→执行→审批→独立核验）；
  2. 旧 D 阶段工作台 goal_runner（create + tick）；
  3. 强单模型：需要一条已授权模型线路；没有线路时如实记为 not_runnable_here，不填任何数字。
配置真实模型线路后，可用 --model-route <route.json> 让第 3 维度走同一 OpenAI-compatible 线路（本脚本不绕过 $0 规则）。
输出 JSON 到 --out。
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

TASKS = [
    ("compare", "比较方案A、方案B和方案C的本地检索效果，给出选型建议，定稿前请我确认"),
    ("engineering", "实现一个脚本并测试，然后独立复核"),
    ("writing", "写一份本周工作总结说明，定稿前请我审批"),
]


def peak_kb():
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss


def settle(wb, v):
    """遇到待决定事项时由“用户”同意，直到结束。"""
    approvals = 0
    for _ in range(10):
        pend = [d for d in v.get("decisions", []) if d.get("pending")]
        if not pend or v["status"] in ("completed", "blocked", "rejected"):
            break
        d = pend[0]
        from stage_e import control
        v = control.decide(wb, v["id"], d["id"], "approved" if d.get("approval") else "answered", "同意")
        approvals += 1
    return v, approvals


def run_stage_e(root: Path):
    from stage_e.orchestrator import Workbench
    from stage_e.handoff import independent_verify
    rows = []
    for kind, text in TASKS:
        wb = Workbench(root / ("stage-e-" + kind))
        t0 = time.monotonic()
        v = wb.submit(text)
        v, approvals = settle(wb, v)
        ver = independent_verify(wb, v["id"])
        wall = int((time.monotonic() - t0) * 1000)
        g = wb.gdir(v["id"])
        arts = sorted(str(p.relative_to(g / "files")) for p in (g / "files").rglob("*") if p.is_file())
        rows.append({"task": kind, "goal": text, "status": v["status"], "approvals": approvals,
                     "planningOrigin": v["provenance"]["planning"]["origin"],
                     "declarationOrigin": v["provenance"]["declaration"]["origin"],
                     "shape": v["shape"], "units": [u["id"] for u in v["kernel"]["units"]],
                     "wallMs": wall, "maxUnitPeakTreeRssKb": ver["workbench"]["maxUnitPeakTreeRssKb"],
                     "sandboxes": ver["workbench"]["sandboxes"], "verifyVerdict": ver.get("verdict"),
                     "cost": ver["workbench"]["cost"], "artifacts": arts,
                     "deliverable": v["deliverable"].get("path")})
    return rows


def run_d(root: Path):
    rows = []
    runner = REPO / "backend" / "orca" / "goal_runner.py"
    sys.path[:0] = [str(REPO / "backend" / "channels"), str(REPO / "backend" / "orca")]
    from channel_tasks import ChannelTasks
    for i, (kind, text) in enumerate(TASKS):
        d = root / ("d-" + kind)
        d.mkdir(parents=True)
        contract = {"requestId": "cmp-%d" % i, "authorizationRef": "comparison", "originalInput": text,
                    "objective": text, "boundaries": "只读文本；不部署；额外付费 $0", "acceptance": "逐项核对交付",
                    "expiresAt": time.time() + 3600, "maxDispatches": 8, "retryDelaySec": 30,
                    "steps": [{"key": "a", "seat": "bing.1", "action": "research", "instruction": text,
                                "effort": "min", "dependsOn": []}]}
        f = d / "goal.json"
        f.write_text(json.dumps(contract, ensure_ascii=False))
        base = [sys.executable, str(runner), "--db", str(d / "db.sqlite"), "--data-dir", str(d / "data")]
        ChannelTasks(str(d / "db.sqlite")).create_channel("对比", "owner", members=["muse.1", "bing.1", "li_ritual.1"], channel_id="cmp")
        t0 = time.monotonic()
        c = subprocess.run(base + ["create", "--channel", "cmp", "--input", str(f)], capture_output=True, text=True, timeout=120)
        row = {"task": kind, "goal": text, "createRc": c.returncode}
        try:
            gid = json.loads(c.stdout)["goalId"]
            t = subprocess.run(base + ["tick", gid], capture_output=True, text=True, timeout=300)
            tick = json.loads(t.stdout)
            s = json.loads(subprocess.run(base + ["status", gid], capture_output=True, text=True, timeout=60).stdout)
            row.update({"goalId": gid, "dispatchCount": tick.get("dispatchCount"),
                        "reasons": sorted({a.get("reason") for a in tick.get("actions", []) if a.get("reason")}),
                        "phase": s.get("phase")})
        except (ValueError, KeyError) as e:
            row.update({"error": type(e).__name__ + ": " + (c.stderr or c.stdout)[-300:]})
        row["wallMs"] = int((time.monotonic() - t0) * 1000)
        row["artifacts"] = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "docs" / "stage-e" / "three-task-comparison.json"))
    ap.add_argument("--model-route", default=None, help="已授权且零额外费用的模型线路文件（可选）")
    a = ap.parse_args()
    if a.model_route:
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = a.model_route
    root = Path(tempfile.mkdtemp(prefix="stage-e-compare-"))
    os.environ["CONSOLE_DATA_DIR"] = str(root / "console-data")
    (root / "console-data").mkdir()
    from stage_e.model_config import resolve_route
    route, diag = resolve_route()
    out = {"schema": "stage-e.three-task-comparison/1", "budget": "额外付费 $0；仅本机零费用能力", "scratch": str(root),
           "stageE": run_stage_e(root), "oldD": run_d(root)}
    if route is None:
        out["strongSingleModel"] = {"status": "not_runnable_here", "reason": diag["reason"],
                                     "checked": diag["checked"],
                                     "note": "本机没有已授权模型线路（无本地模型服务、无 ACP 命令行、无线路配置），未调用任何模型，也没有任何对比数字。",
                                     "rerun": "配置线路文件后运行：python3 scripts/stage-e-compare-three-tasks.py --model-route <route.json>"}
    else:
        out["strongSingleModel"] = {"status": "route_configured_not_executed_by_this_script",
                                     "route": route["id"], "protocolTestHarness": route["protocolTestHarness"],
                                     "note": "线路已配置；Stage E 维度会经该线路规划。强单模型基线需要单独定义同预算调用口径后再执行。"}
    out["childPeakRssKb"] = peak_kb()
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
