"""Stage F · 证据感知进展判定与单模型/多工位动态选择（Evidence-Aware Progress）。

与第九轮“连续两轮未改文件即停止”不同：有效调查、验证与发现新证据都算真实进展——
读取此前未见过的文件/切片、运行新的诊断/基准命令、观察到新的失败或发现、修改交付物。
只有真正卡住时才止损：
- 同一工具 + 同一参数连续重复 >= 3 次，且输出/证据完全相同（没有任何新输出）；
- 同一未变化的失败签名上，有界修复次数已耗尽（沿用验收模块的修复上限，不另设固定步数）。
默认单强模型快速路径；仅在模型自主判断需要时调用 spawn_helper（独立复核/定向调查），不固定分工。
"""
from __future__ import annotations

import hashlib
import json

REPEAT_LIMIT = 3
EDIT_TOOLS = ("write_file", "patch_file")
INVESTIGATE_TOOLS = ("read_file", "list_files", "run_sandbox", "spawn_helper")


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _stable_output(out: dict) -> dict:
    if not isinstance(out, dict):
        return {"raw": str(out)}
    return {k: v for k, v in out.items() if k not in ("elapsedMs", "invocationId", "durationMs", "peakTreeRssKb")}


def new_state() -> dict:
    return {"seenEvidence": [], "repeatKey": None, "repeatCount": 0, "events": [], "helpers": [],
            "stopLoss": None, "investigationTurns": 0}


def observe_call(state: dict, step: int, tool: str, args: dict, out: dict) -> dict:
    """记录一次工具调用，返回 {"progress": bool, "kind": str, "newEvidence": bool}。"""
    state = state if state else new_state()
    args = args if isinstance(args, dict) else {}
    out = out if isinstance(out, dict) else {"raw": str(out)}
    out_d = _digest(_stable_output(out))
    call_key = tool + ":" + _digest(args)
    if state.get("repeatKey") == call_key + ":" + out_d:
        state["repeatCount"] = int(state.get("repeatCount", 1)) + 1
    else:
        state["repeatKey"], state["repeatCount"] = call_key + ":" + out_d, 1
    seen = set(state.get("seenEvidence") or [])
    evidence_id, kind = None, "no_new_evidence"
    ok = bool(out.get("ok", True))
    if tool in EDIT_TOOLS and ok:
        evidence_id, kind = f"edit:{args.get('path')}:{out.get('sha256Prefix') or out_d}", "deliverable_edit"
    elif tool == "read_file" and ok:
        evidence_id = f"read:{args.get('path')}:{args.get('offset') or 1}:{args.get('limit') or 120}:{out_d}"
        kind = "investigation_read"
    elif tool == "list_files" and ok:
        evidence_id, kind = f"list:{args.get('subdir') or ''}:{out_d}", "investigation_list"
    elif tool == "run_sandbox":
        evidence_id = f"run:{_digest(str(args.get('command') or ''))}:{out.get('exitCode')}:{out_d}"
        kind = "verification_run" if out.get("exitCode") in (0, None) and ok else "new_failure_observed"
    elif tool == "spawn_helper" and ok:
        evidence_id, kind = f"helper:{out_d}", "helper_finding"
        state.setdefault("helpers", []).append({"step": step, "role": args.get("role") or "reviewer"})
    elif tool == "checkpoint_phase" and ok:
        evidence_id, kind = f"phase:{out_d}", "phase_checkpoint"
    elif not ok:
        evidence_id, kind = f"error:{tool}:{out_d}", "new_failure_observed"
    new = bool(evidence_id) and evidence_id not in seen
    if new:
        seen.add(evidence_id)
        state["seenEvidence"] = sorted(seen)
    if new and kind.startswith("investigation"):
        state["investigationTurns"] = int(state.get("investigationTurns", 0)) + 1
    rec = {"step": step, "tool": tool, "progress": new, "kind": kind if new else "no_new_evidence",
           "repeatCount": state["repeatCount"]}
    state.setdefault("events", []).append(rec)
    state["events"] = state["events"][-200:]
    if state["repeatCount"] >= REPEAT_LIMIT:
        state["stopLoss"] = {"stop_loss": True, "reason": f"identical_tool_call_repeated:{state['repeatCount']}",
                             "tool": tool, "step": step}
    return rec


def acceptance_progress(state: dict, step: int, status: str, failure_signature: str | None) -> bool:
    """新的验收结论/失败签名也是新证据。"""
    eid = f"accept:{status}:{failure_signature}"
    seen = set(state.get("seenEvidence") or [])
    if eid in seen:
        return False
    seen.add(eid)
    state["seenEvidence"] = sorted(seen)
    state.setdefault("events", []).append({"step": step, "tool": "acceptance", "progress": True,
                                           "kind": "acceptance_" + str(status)})
    return True


def stuck(state: dict) -> dict:
    sl = (state or {}).get("stopLoss")
    return sl if sl and sl.get("stop_loss") else {"stop_loss": False}


def station_mode(state: dict, model_requested_helper: bool = False) -> dict:
    """单强模型为默认快速路径；只有模型主动请求 spawn_helper 时才进入多工位。"""
    helpers = len((state or {}).get("helpers") or [])
    if model_requested_helper or helpers:
        return {"mode": "multi_station_on_demand", "helpers": helpers, "mandatory": False}
    return {"mode": "single_strong_model", "helpers": 0, "mandatory": False}


def summary(state: dict) -> dict:
    ev = (state or {}).get("events") or []
    kinds: dict[str, int] = {}
    for e in ev:
        if e.get("progress"):
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    return {"calls": len(ev), "progressCalls": sum(1 for e in ev if e.get("progress")), "progressKinds": kinds,
            "investigationTurns": (state or {}).get("investigationTurns", 0),
            "station": station_mode(state), "stopLoss": (state or {}).get("stopLoss")}


EXCERPT_CHARS = 1400
MAX_EXCERPTS = 6
MAX_EXCERPT_TOTAL = 7000


def remember_excerpt(gdir, step: int, tool: str, args: dict, out: dict) -> None:
    """长目标调查的关键事实保留：把读取切片/诊断输出的有界摘录落盘，供后续步骤与接手会话使用。

    只在启用动态检查点的长目标上开启；摘录是磁盘事实的引用副本，不代表验证结论。
    """
    from .orchestrator import read_json, write_json
    from pathlib import Path
    if not (Path(gdir) / "phase-checkpoint.json").is_file() or not isinstance(out, dict):
        return
    args = args if isinstance(args, dict) else {}
    if tool == "read_file" and out.get("ok"):
        key = f"read {out.get('path')} L{out.get('offset')}+{out.get('returnedLines')}"
        text = str(out.get("content") or "")
    elif tool == "run_sandbox":
        key = "run " + str(args.get("command") or "")[:120]
        text = (str(out.get("stdout") or "") + ("\n[stderr] " + str(out.get("stderr")) if out.get("stderr") else ""))
        key += f" exit={out.get('exitCode')}"
    else:
        return
    if len(text) > EXCERPT_CHARS:
        text = text[:EXCERPT_CHARS * 2 // 3] + "\n…[摘录截断，完整内容见磁盘引用]…\n" + text[-EXCERPT_CHARS // 3:]
    path = Path(gdir) / "evidence-excerpts.json"
    items = [x for x in (read_json(path, []) or []) if x.get("key") != key]
    items.append({"key": key, "step": step, "text": text})
    write_json(path, items[-40:])


def excerpt_block(gdir) -> str | None:
    from .orchestrator import read_json
    from pathlib import Path
    items = read_json(Path(gdir) / "evidence-excerpts.json", []) or []
    if not items:
        return None
    chosen, total = [], 0
    for x in reversed(items):
        size = len(x.get("text") or "")
        if len(chosen) >= MAX_EXCERPTS or total + size > MAX_EXCERPT_TOTAL:
            break
        chosen.append(x)
        total += size
    lines = ["【近期调查/诊断摘录（磁盘事实副本，按时间从早到晚；不要重复读取同一内容，请把结论写入工作笔记或继续推进）】"]
    for x in reversed(chosen):
        lines.append(f"--- 第 {x.get('step')} 步 {x.get('key')}")
        lines.append(str(x.get("text") or ""))
    return "\n".join(lines)
