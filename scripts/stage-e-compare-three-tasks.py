#!/usr/bin/env python3
"""Stage E · 三类真实任务等预算对比（可复验）。

三类任务：比较选型 / 工程脚本并独立复核 / 写作并请用户审批。
三个维度：
  1. Stage E 生成式工作台（目标提交→规划→内核→工位→bwrap 执行→审批→独立核验）；
  2. 旧 D 阶段工作台 goal_runner（create + tick）；
  3. 强单模型：同一线路、同一模型、同一 max_tokens，每个任务只调用一次直接作答。
--live-model-route <route.json>：使用用户授权的测试线路真实调用模型（Stage E 由模型生成工作结构与界面声明）。
线路文件只写 apiKeyEnv（环境变量名），不写密钥。没有线路时第 3 维度如实记为 not_runnable_here，不填任何数字。
费用：线路 funding 不是 free 时一律记 unknown/null，绝不记 0。输出 JSON 到 --out。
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
    ("compare", "比较 SQLite WAL、JSONL 与 RocksDB 三种本地持久化方案在 8GB 单机工作台上的适用性，给出选型建议，定稿前请我确认"),
    ("engineering", "实现一个校验 JSONL 哈希链完整性并检测篡改行的 Python 脚本，编写自动化测试在沙箱中真实运行验证，然后独立复核"),
    ("writing", "撰写一份 8GB 单机工作台 D/E 阶段单一权威账本迁移的架构决策文档（含风险约束与回滚方案），定稿前请我审批"),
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


def primitives(node, out):
    if isinstance(node, dict):
        if isinstance(node.get("type"), str):
            out.append(node["type"])
        for v in node.values():
            primitives(v, out)
    elif isinstance(node, list):
        for v in node:
            primitives(v, out)
    return out


def run_stage_e(root: Path):
    from stage_e.orchestrator import Workbench
    from stage_e.handoff import independent_verify
    from stage_e import ledger
    rows = []
    for kind, text in TASKS:
        ws = root / ("stage-e-" + kind)
        wb = Workbench(ws)
        t0 = time.monotonic()
        v = wb.submit(text)
        v, approvals = settle(wb, v)
        wall = int((time.monotonic() - t0) * 1000)
        ver = independent_verify(wb, v["id"])
        g = wb.gdir(v["id"])
        m = wb.meta(v["id"])
        arts = sorted(str(p.relative_to(g / "files")) for p in (g / "files").rglob("*") if p.is_file())
        deliver = v["deliverable"].get("path") or ""
        dtext = (g / "files" / deliver).read_text("utf-8")[:3000] if deliver and (g / "files" / deliver).is_file() else ""
        units = m["proposal"]["units"]
        decl = v.get("declaration") or {}
        prims = primitives(decl.get("root"), [])
        rows.append({"task": kind, "goal": text, "goalId": v["id"], "workspace": str(ws), "status": v["status"],
                     "approvals": approvals,
                     "planningOrigin": v["provenance"]["planning"]["origin"],
                     "planningModel": v["provenance"]["planning"].get("model"),
                     "planningAttempts": v["provenance"]["planning"].get("attempts"),
                     "planningFallbackReason": v["provenance"]["planning"].get("fallbackReason"),
                     "declarationOrigin": v["provenance"]["declaration"]["origin"],
                     "declarationModel": v["provenance"]["declaration"].get("model"),
                     "declarationRejections": v["provenance"]["declaration"].get("rejections"),
                     "declarationFallbackReason": v["provenance"]["declaration"].get("fallbackReason"),
                     "shape": v["shape"],
                     "participants": [p.get("id") for p in m["proposal"].get("participants", [])],
                     "units": [{"id": u["id"], "participant": u.get("participant"), "dependsOn": u.get("dependsOn"),
                                "capability": (u.get("run") or {}).get("capabilityId") or (u.get("run") or {}).get("kind"),
                                "reviews": u.get("reviews")} for u in units],
                     "stations": [{"key": s["key"], "seat": s["seat"]} for s in m["stationSpecs"]],
                     "modelCalls": m.get("modelCalls", []),
                     "declarationPrimitives": prims,
                     "declarationPrimitiveCounts": {p: prims.count(p) for p in sorted(set(prims))},
                     "wallMs": wall, "maxUnitPeakTreeRssKb": ver["workbench"]["maxUnitPeakTreeRssKb"],
                     "sandboxes": ver["workbench"]["sandboxes"], "verifyVerdict": ver.get("verdict"),
                     "cost": ver["workbench"]["cost"], "artifacts": arts, "deliverable": deliver,
                     "deliverableText": dtext,
                     "ledgerGoalRow": ledger.read_goal(v["id"]), "ledgerCalls": ledger.calls_for(v["id"])})
    return rows


def run_single_model(route: dict, root: Path):
    from stage_e.model_bridge import ModelError, chat
    rows = []
    out_dir = root / "single-model"
    out_dir.mkdir(parents=True, exist_ok=True)
    for kind, text in TASKS:
        t0 = time.monotonic()
        row = {"task": kind, "goal": text, "model": route["model"], "maxTokens": route.get("maxTokens")}
        try:
            res = chat(route, [{"role": "system", "content": "你是一个能力很强的助手。请直接完成用户的任务，给出完整、可用的最终交付内容。"},
                               {"role": "user", "content": text}], kind="single_model_baseline", goal_id="single-" + kind)
            answer = res["text"]
            f = out_dir / (kind + ".md")
            f.write_text(answer, encoding="utf-8")
            row.update({"status": "answered", "usage": res["usage"], "finishReason": res.get("finishReason"),
                        "responseModel": res.get("responseModel"), "answerChars": len(answer),
                        "answerFile": str(f), "answer": answer[:3000]})
        except ModelError as e:
            row.update({"status": "error", "error": str(e)})
        row["wallMs"] = int((time.monotonic() - t0) * 1000)
        row["capabilities"] = {"sandboxExecution": False, "reviewableArtifactsWithReceipts": False,
                               "interactiveControls": False, "crossProcessResume": False,
                               "independentVerification": False,
                               "userApprovalGate": False}
        row["cost"] = {"costMicros": None, "known": False, "note": "中转站测试线路费用未知，不按 0 计"} \
            if route.get("funding") != "free" else {"costMicros": 0, "known": True}
        rows.append(row)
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
    ap.add_argument("--live-model-route", default=None, help="用户授权的测试模型线路文件（费用未知，按 unknown 记）")
    ap.add_argument("--scratch", default=None, help="保留工作区的目录（默认临时目录）")
    a = ap.parse_args()
    route_file = a.live_model_route or a.model_route
    if route_file:
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = route_file
    root = Path(a.scratch) if a.scratch else Path(tempfile.mkdtemp(prefix="stage-e-compare-"))
    root.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CONSOLE_DATA_DIR", str(root / "console-data"))
    Path(os.environ["CONSOLE_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
    from stage_e.model_config import resolve_route
    route, diag = resolve_route()
    live = bool(a.live_model_route) and route is not None
    budget = ("用户授权的第三方中转站测试线路；费用未知（unknown），不按 0 计；同一模型、同一 max_tokens"
              if live else "额外付费 $0；仅本机零费用能力")
    out = {"schema": "stage-e.three-task-comparison/1", "budget": budget, "scratch": str(root),
           "route": ({"id": route["id"], "model": route["model"], "funding": route["funding"],
                      "maxTokens": route.get("maxTokens"), "callCap": route.get("callCap"),
                      "protocolTestHarness": route["protocolTestHarness"]} if route else None)}
    if live:
        out["stageE"] = run_stage_e(root)
        out["strongSingleModel"] = {"status": "executed", "rows": run_single_model(route, root)}
    else:
        out["stageE"] = run_stage_e(root)
    out["oldD"] = run_d(root)
    if route is None:
        out["strongSingleModel"] = {"status": "not_runnable_here", "reason": diag["reason"],
                                     "checked": diag["checked"],
                                     "note": "本机没有已授权模型线路，未调用任何模型，也没有任何对比数字。"}
    elif not live:
        out["strongSingleModel"] = {"status": "route_configured_not_executed_by_this_script",
                                     "route": route["id"], "protocolTestHarness": route["protocolTestHarness"]}
    out["childPeakRssKb"] = peak_kb()
    se_rows = out.get("stageE") or []
    sm_rows = (out.get("strongSingleModel") or {}).get("rows") or []
    out["comparisonSummary"] = {
        "stageEModelPlanPassed": sum(1 for r in se_rows if r.get("planningOrigin") == "model"),
        "stageEModelGenuiPassed": sum(1 for r in se_rows if r.get("declarationOrigin") == "model"),
        "stageECompleted": sum(1 for r in se_rows if r.get("status") == "completed"),
        "stageEVerifyPassed": sum(1 for r in se_rows if r.get("verifyVerdict") == "PASS"),
        "stageETotalTokens": sum((c.get("promptTokens") or 0) + (c.get("completionTokens") or 0)
                                 for r in se_rows for c in (r.get("modelCalls") or [])),
        "stageETotalCalls": sum(len(r.get("modelCalls") or []) for r in se_rows),
        "singleModelAnswered": sum(1 for r in sm_rows if r.get("status") == "answered"),
        "singleModelTotalTokens": sum(((r.get("usage") or {}).get("total_tokens") or 0) for r in sm_rows),
        "singleModelTotalCalls": len(sm_rows),
        "distinctGenuiPrimitiveSets": len({tuple(sorted((r.get("declarationPrimitiveCounts") or {}).keys())) for r in se_rows}),
        "distinctUnitStructures": len({tuple((u.get("capability"), bool(u.get("reviews"))) for u in (r.get("units") or [])) for r in se_rows}),
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(json.dumps({k: (v if k != "stageE" else [{kk: r[kk] for kk in ("task", "status", "planningOrigin", "declarationOrigin")} for r in v])
                      for k, v in out.items()}, ensure_ascii=False, indent=1)[:6000])


if __name__ == "__main__":
    main()
