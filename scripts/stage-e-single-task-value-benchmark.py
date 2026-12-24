#!/usr/bin/env python3
"""Stage E Round 5 · 单任务同等预算正面价值对照（可复验）。

同一目标提示、同一 deepseek-v4.1-flash-1214 线路、同一 max_tokens、同一思考策略、同一独立验收测试集
（scripts/stage-e-chain-acceptance.py，12 个用例）：
  A. 直接用强单模型：一次调用直接给出 chain_tool.py 全文，落盘后跑独立验收；
  B. 收敛后的 Stage E：单一工作语义驱动执行与界面，bwrap 真实执行，失败时授权范围内有界 stderr 自修复。
费用：user_authorized_test 线路费用未知，一律记 unknown/null。线路文件只写 apiKeyEnv，不含密钥。
用法：python3 scripts/stage-e-single-task-value-benchmark.py --route <route.json> --work <dir> --out <json>
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile


def downstream_required(tool_dir: Path) -> dict:
    """目标原文要求：篡改第 N 行后，除报告第 N 行外还要报告其后受影响的行。独立 12 项用例不检查这一点，故单列。"""
    lines = []
    prev = "0" * 64
    import hashlib, json as _j
    for i in range(1, 6):
        body = {"seq": i - 1, "data": "row-%d" % i, "prev": prev}
        h = hashlib.sha256(_j.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        lines.append(_j.dumps(dict(body, hash=h), sort_keys=True, ensure_ascii=False))
        prev = h
    rec = _j.loads(lines[1]); rec["data"] = "tampered"; lines[1] = _j.dumps(rec, sort_keys=True, ensure_ascii=False)
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "chain.jsonl"; f.write_text(chr(10).join(lines) + chr(10), "utf-8")
        p = subprocess.run([sys.executable, str(Path(tool_dir) / "chain_tool.py"), "verify", str(f)],
                           capture_output=True, text=True, timeout=60)
    reported = sorted({int(x) for x in __import__("re").findall(r'"line"\s*:\s*(\d+)', p.stdout)})
    return {"passed": p.returncode != 0 and 2 in reported and any(n > 2 for n in reported),
            "returncode": p.returncode, "reportedLines": reported, "stdoutHead": p.stdout[:300]}

import json
import os
import re
import resource
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

GOAL = (
    "编写一个 Python 命令行工具 chain_tool.py，用于校验和修复 JSONL 哈希链，并确保它在真实运行中通过全部边界用例。\n"
    "链规则：每行一个 JSON 对象，字段 seq、data、prev、hash。第 i 条（从 0 起）seq 必须等于 i；"
    "prev 必须等于上一条的 hash，首条 prev 为 64 个字符 \"0\"。hash 等于 sha256(canonical({\"seq\": seq, \"data\": data, \"prev\": prev})) 的十六进制，"
    "其中 canonical 指 json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False) 的 UTF-8 编码。\n"
    "命令：\n"
    "1) python3 chain_tool.py verify <file.jsonl>：向 stdout 输出 JSON {\"ok\": bool, \"errors\": [{\"line\": 从 1 起的行号, \"reason\": 字符串}, ...]}；"
    "链完整时退出码 0，发现任何问题时退出码 1，输入文件不存在时退出码 2。必须能检测：data 被篡改、prev 断裂、seq 错误、记录被删除、记录被调换顺序、"
    "无法解析的 JSON 行、空行、缺少 hash 等字段；出错行及其后受影响的行都应报告。\n"
    "2) python3 chain_tool.py repair <in.jsonl> <out.jsonl>：丢弃无法解析为 JSON 对象的行（含空行和坏 JSON），保留其余记录的原有顺序以及除 prev/hash 之外的全部字段"
    "（包括额外字段），重新编号 seq 并重算 prev/hash，写出一条合法链；成功退出码 0，输入文件不存在退出码 2。\n"
    "最终交付文件名必须是 chain_tool.py。"
)
FENCE = chr(96) * 3


def acceptance(directory: Path) -> dict:
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "stage-e-chain-acceptance.py"), str(directory)],
                       capture_output=True, text=True, timeout=300)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"error": (p.stderr or p.stdout)[-500:], "passed": 0, "total": 12}


def extract_code(text: str) -> str:
    blocks = re.findall(FENCE + r"(?:python|py)?\s*\n(.*?)" + FENCE, text or "", flags=re.S)
    if blocks:
        return max(blocks, key=len)
    return text or ""


def usage_sum(calls: list[dict]) -> dict:
    def s(k):
        vals = [c.get(k) for c in calls]
        return sum(vals) if vals and all(isinstance(v, int) for v in vals) else (0 if not vals else None)
    return {"promptTokens": s("promptTokens"), "completionTokens": s("completionTokens"),
            "totalTokens": (s("promptTokens") + s("completionTokens"))
            if isinstance(s("promptTokens"), int) and isinstance(s("completionTokens"), int) else None}


def run_single(route: dict, out_dir: Path) -> dict:
    from stage_e.model_bridge import CALLS, chat
    mark = len(CALLS)
    t0 = time.monotonic()
    err = None
    text = ""
    res = {}
    try:
        res = chat(route, [{"role": "system", "content": "你是资深 Python 工程师。只输出 chain_tool.py 的完整代码，可放在一个代码块中，不要解释。"},
                           {"role": "user", "content": GOAL}], kind="single_baseline", goal_id="single-chain", attempt=1)
        text = res.get("text") or ""
    except Exception as e:  # noqa: BLE001
        err = str(e)
    wall = int((time.monotonic() - t0) * 1000)
    out_dir.mkdir(parents=True, exist_ok=True)
    code = extract_code(text)
    (out_dir / "chain_tool.py").write_text(code, encoding="utf-8")
    (out_dir / "raw_response.txt").write_text(text, encoding="utf-8")
    calls = [{"promptTokens": (c.get("usage") or {}).get("prompt_tokens"),
              "completionTokens": (c.get("usage") or {}).get("completion_tokens")} for c in CALLS[mark:]]
    acc = acceptance(out_dir)
    return {"arm": "A_strong_single_model", "error": err, "finishReason": res.get("finishReason"),
            "calls": len(calls), "usage": usage_sum(calls), "wallMs": wall, "codeChars": len(code),
            "acceptance": acc, "task_passed": acc.get("passed") == acc.get("total") and acc.get("total") == 12,
            "cost": "unknown", "costNote": "user_authorized_test 中转线路费用未知，不按 0 计"}


def find_tool_dir(files_root: Path) -> Path | None:
    hits = sorted(h for h in files_root.rglob("chain_tool.py") if ".failed-attempts" not in h.parts and ".semantics" not in h.parts)
    return hits[0].parent if hits else None


def run_stage_e(route_file: Path, ws: Path) -> dict:
    from stage_e.model_bridge import CALLS
    from stage_e import control, handoff
    from stage_e.orchestrator import Workbench
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(route_file)
    mark = len(CALLS)
    t0 = time.monotonic()
    wb = Workbench(ws)
    v = wb.submit(GOAL)
    approvals = 0
    for _ in range(6):
        pend = [d for d in v.get("decisions", []) if d.get("pending")]
        if not pend or v["status"] in ("completed", "blocked", "rejected"):
            break
        d = pend[0]
        v = control.decide(wb, v["id"], d["id"], "approved" if d.get("approval") else "answered", "同意")
        approvals += 1
    wall = int((time.monotonic() - t0) * 1000)
    gid = v["id"]
    m = wb.meta(gid)
    ver = handoff.independent_verify(wb, gid)
    tool_dir = find_tool_dir(wb.gdir(gid) / "files")
    acc = acceptance(tool_dir) if tool_dir else {"toolPresent": False, "passed": 0, "total": 12}
    goal_req = downstream_required(tool_dir) if tool_dir else {"passed": False, "reason": "no chain_tool.py"}
    calls = m.get("modelCalls") or []
    usage = usage_sum([{"promptTokens": c.get("promptTokens"), "completionTokens": c.get("completionTokens")} for c in calls])
    return {"arm": "B_stage_e_converged", "goalId": gid, "workspace": str(ws), "status": v["status"],
            "approvals": approvals, "workMode": m.get("workMode"), "shape": m.get("shape"),
            "planningOrigin": (m.get("provenance") or {}).get("origin"),
            "planningFallbackReason": (m.get("provenance") or {}).get("fallbackReason"),
            "declarationOrigin": (v.get("provenance") or {}).get("declaration", {}).get("origin"),
            "declarationSource": (v.get("provenance") or {}).get("declaration", {}).get("source"),
            "participants": [p.get("id") for p in m["proposal"].get("participants", [])],
            "units": [{"id": u["id"], "participant": u["participant"], "capability": (u.get("run") or {}).get("capabilityId"),
                       "reviews": u.get("reviews")} for u in m["proposal"]["units"]],
            "stations": m.get("stationSpecs"),
            "receipts": {k: {"status": r.get("status"), "exitCode": r.get("exitCode"), "sandbox": r.get("sandbox")}
                         for k, r in m.get("receipts", {}).items()},
            "repairs": [{"unitId": r["unitId"], "repair": r["repair"], "result": r.get("result"),
                         "failedExitCode": (r.get("failureReceipt") or {}).get("exitCode"),
                         "stderrTail": ((r.get("failureReceipt") or {}).get("stderr") or "")[-300:],
                         "rerunExitCode": (r.get("rerunReceipt") or {}).get("exitCode")} for r in m.get("repairs", [])],
            "modelCalls": [{k: c.get(k) for k in ("kind", "attempt", "promptTokens", "completionTokens", "finishReason", "elapsedMs")}
                           for c in calls],
            "calls": len(CALLS[mark:]), "usage": usage, "wallMs": wall,
            "peakChildRssKb": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            "maxUnitPeakTreeRssKb": (ver.get("workbench") or {}).get("maxUnitPeakTreeRssKb"),
            "task_passed": ver.get("task_passed"), "integrity_passed": ver.get("integrity_passed"),
            "overall": ver.get("overall"), "taskVerdict": ver.get("taskVerdict"),
            "toolDir": str(tool_dir) if tool_dir else None, "acceptance": acc,
            "goalDownstreamReporting": goal_req, "independentAcceptancePassed": acc.get("passed") == 12,
            "cost": "unknown", "costNote": "user_authorized_test 中转线路费用未知，不按 0 计",
            "log": m.get("log", [])[-10:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--route", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arms", default="A,B")
    a = ap.parse_args()
    from stage_e.model_config import resolve_route
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = a.route
    route, diag = resolve_route()
    if route is None:
        print(json.dumps({"error": diag}))
        return 2
    work = Path(a.work)
    result = {"goal": GOAL, "model": route["model"], "maxTokens": route.get("maxTokens"),
              "thinking": {"policy": route.get("thinkingPolicy"), "disabled": route.get("disableThinking"),
                           "starvesOutput": route.get("thinkingStarvesOutput")},
              "funding": route["funding"], "cost": "unknown", "startedAt": int(time.time())}
    if "A" in a.arms:
        result["A"] = run_single(route, work / "single")
    if "B" in a.arms:
        result["B"] = run_stage_e(Path(a.route), work / "stage-e")
    Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: {kk: result[k].get(kk) for kk in ("status", "calls", "usage", "wallMs", "task_passed", "integrity_passed",
                                                    "independentAcceptancePassed")}
               | {"acceptance": f"{result[k]['acceptance'].get('passed')}/{result[k]['acceptance'].get('total')}"}
               for k in ("A", "B") if k in result}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
