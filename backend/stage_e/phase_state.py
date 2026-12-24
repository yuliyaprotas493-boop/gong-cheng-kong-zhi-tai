"""Stage F · 长目标多成果交付的阶段检查点（Phase Checkpoint Manifest）。

显式项目阶段 investigate -> implement -> verify -> handoff；每个目标在磁盘上持久化
phase-checkpoint.json：阶段历史、已验证证据引用、多成果状态、精确恢复指针与会话记录。
长目标可在阶段之间暂停或被 SIGTERM 终止，新会话/新进程从磁盘检查点接手：
已完成阶段不会被重置或重放，接手方无需重新解释目标。
阶段切换由模型通过 checkpoint_phase 工具自主声明，宿主只做顺序校验与落盘，不硬编码固定步数。
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from .orchestrator import read_json, write_json

PHASES = ("investigate", "implement", "verify", "handoff")
FILE = "phase-checkpoint.json"
DELIVERABLE_STATES = ("pending", "drafted", "verified", "failed")

PHASE_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "checkpoint_phase",
        "description": ("Record long-goal phase progress on disk. action=complete marks the current phase done with "
                        "evidence refs and advances to the next phase; action=deliverable updates one deliverable status "
                        "(pending/drafted/verified/failed). Completed phases survive process restarts and are not redone."),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["complete", "deliverable"]},
                "phase": {"type": "string", "enum": list(PHASES), "description": "Phase to complete (must be current)."},
                "evidence_refs": {"type": "array", "items": {"type": "string"},
                                  "description": "Candidate file paths or env-logs/ refs proving this phase."},
                "note": {"type": "string"},
                "deliverable": {"type": "string"},
                "status": {"type": "string", "enum": list(DELIVERABLE_STATES)},
            },
            "required": ["action"],
        },
    },
}


def _path(gdir: Path) -> Path:
    return Path(gdir) / FILE


def candidate_hash(candidate_dir: Path) -> str:
    h = hashlib.sha256()
    if Path(candidate_dir).is_dir():
        for p in sorted(Path(candidate_dir).rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(candidate_dir)).encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:24]


def load(gdir: Path) -> dict | None:
    cp = read_json(_path(gdir), None)
    return cp if isinstance(cp, dict) and cp.get("currentPhase") else None


def init(gdir: Path, gid: str, session: str, deliverables: list[str] | None = None) -> dict:
    cp = load(gdir)
    if cp:
        return cp
    now = int(time.time())
    cp = {
        "contract": "stage-f.phase-checkpoint/1", "goalId": gid, "phases": list(PHASES),
        "currentPhase": PHASES[0], "completedPhases": [],
        "phaseHistory": [{"phase": PHASES[0], "event": "entered", "at": now, "session": session}],
        "evidenceRefs": [],
        "deliverables": {str(d): {"status": "pending", "evidenceRefs": [], "updatedAt": now} for d in deliverables or []},
        "resumePointer": {"phase": PHASES[0], "step": 0, "stateVersion": 0, "candidateHash": None, "session": session},
        "sessions": [{"session": session, "event": "started", "at": now, "phase": PHASES[0]}],
        "updatedAt": now,
    }
    write_json(_path(gdir), cp)
    return cp


def _existing_refs(gdir: Path, refs) -> tuple[list[str], list[str]]:
    ok, bad = [], []
    for r in refs or []:
        rel = str(r).strip().lstrip("/")
        if not rel or ".." in Path(rel).parts:
            bad.append(str(r))
            continue
        if (Path(gdir) / "candidate" / rel).exists() or (Path(gdir) / rel).exists():
            ok.append(rel)
        else:
            bad.append(rel)
    return ok, bad


def apply_tool(gdir: Path, session: str, args: dict) -> dict:
    """checkpoint_phase 工具实现。返回工具结果 dict。"""
    cp = load(gdir)
    if not cp:
        return {"ok": False, "error": "phase_checkpoint_not_enabled"}
    now = int(time.time())
    action = str(args.get("action") or "")
    if action == "deliverable":
        name = str(args.get("deliverable") or "")
        status = str(args.get("status") or "")
        if not name or status not in DELIVERABLE_STATES:
            return {"ok": False, "error": "deliverable and valid status required"}
        ok, bad = _existing_refs(gdir, args.get("evidence_refs"))
        if status == "verified" and not ok:
            return {"ok": False, "error": "verified requires at least one existing evidence ref", "missing": bad}
        d = cp["deliverables"].setdefault(name, {"status": "pending", "evidenceRefs": []})
        d.update({"status": status, "updatedAt": now, "phase": cp["currentPhase"]})
        d["evidenceRefs"] = sorted(set(d.get("evidenceRefs") or []) | set(ok))
        write_json(_path(gdir), cp)
        return {"ok": True, "deliverable": name, "status": status, "missingRefs": bad,
                "deliverables": {k: v["status"] for k, v in cp["deliverables"].items()}}
    if action != "complete":
        return {"ok": False, "error": "action must be complete or deliverable"}
    phase = str(args.get("phase") or cp["currentPhase"])
    if phase in cp["completedPhases"]:
        return {"ok": True, "alreadyCompleted": True, "phase": phase, "currentPhase": cp["currentPhase"],
                "note": "该阶段此前已完成并已持久化，无需重做。"}
    if phase != cp["currentPhase"]:
        return {"ok": False, "error": f"phase_out_of_order: current={cp['currentPhase']} requested={phase}"}
    ok, bad = _existing_refs(gdir, args.get("evidence_refs"))
    if not ok:
        return {"ok": False, "error": "completing a phase requires at least one existing evidence ref", "missing": bad}
    cp["phaseHistory"].append({"phase": phase, "event": "completed", "at": now, "session": session,
                               "evidenceRefs": ok, "note": str(args.get("note") or "")[:400]})
    cp["completedPhases"].append(phase)
    cp["evidenceRefs"] = sorted(set(cp["evidenceRefs"]) | set(ok))
    idx = PHASES.index(phase)
    nxt = PHASES[idx + 1] if idx + 1 < len(PHASES) else None
    if nxt:
        cp["currentPhase"] = nxt
        cp["phaseHistory"].append({"phase": nxt, "event": "entered", "at": now, "session": session})
        cp["resumePointer"]["phase"] = nxt
    else:
        cp["currentPhase"] = "done"
        cp["resumePointer"]["phase"] = "done"
    cp["updatedAt"] = now
    write_json(_path(gdir), cp)
    return {"ok": True, "completed": phase, "currentPhase": cp["currentPhase"], "evidenceRefs": ok,
            "missingRefs": bad, "completedPhases": cp["completedPhases"]}


def touch_step(gdir: Path, session: str, step: int, state_version: int) -> None:
    """每步结束后刷新恢复指针（精确到步、状态版本与候选内容哈希）。"""
    cp = load(gdir)
    if not cp:
        return
    cp["resumePointer"].update({"step": int(step), "stateVersion": int(state_version), "session": session,
                                "candidateHash": candidate_hash(Path(gdir) / "candidate"), "phase": cp["currentPhase"]})
    cp["updatedAt"] = int(time.time())
    write_json(_path(gdir), cp)


def note_session(gdir: Path, session: str, event: str) -> dict | None:
    """新进程/新会话接手时记录；返回接手时的恢复指针（用于证明零重放）。"""
    cp = load(gdir)
    if not cp:
        return None
    if any(s.get("session") == session for s in cp["sessions"]):
        return None
    ptr = dict(cp["resumePointer"])
    cp["sessions"].append({"session": session, "event": event, "at": int(time.time()), "phase": cp["currentPhase"],
                           "resumedFrom": ptr, "completedPhasesAtResume": list(cp["completedPhases"])})
    write_json(_path(gdir), cp)
    return ptr


def prompt_block(gdir: Path) -> str | None:
    cp = load(gdir)
    if not cp:
        return None
    lines = [f"【F 阶段长目标阶段检查点】当前阶段: {cp['currentPhase']}；已完成阶段: "
             + ("、".join(cp["completedPhases"]) or "无") + "（已完成阶段已持久化，不要重做）。"]
    if cp["evidenceRefs"]:
        lines.append("已记录证据引用: " + ", ".join(cp["evidenceRefs"][:12]))
    if cp["deliverables"]:
        lines.append("多成果状态: " + "; ".join(f"{k}={v['status']}" for k, v in cp["deliverables"].items()))
    resumed = [s for s in cp["sessions"] if s.get("event") != "started"]
    if resumed:
        last = resumed[-1]
        lines.append(f"本目标已跨会话接手 {len(resumed)} 次；最近接手自恢复指针 {json_brief(last.get('resumedFrom'))}。"
                     "请从当前阶段继续，不要重复已完成阶段的调查或修改。")
    lines.append("阶段顺序 investigate -> implement -> verify -> handoff；完成一个阶段后调用 "
                 "checkpoint_phase(action=complete, phase, evidence_refs)，成果状态用 checkpoint_phase(action=deliverable, ...)。")
    return "\n".join(lines)


def json_brief(obj) -> str:
    if not isinstance(obj, dict):
        return str(obj)
    return f"phase={obj.get('phase')} step={obj.get('step')} stateVersion={obj.get('stateVersion')}"


def public_view(gdir: Path) -> dict | None:
    cp = load(gdir)
    if not cp:
        return None
    return {k: cp.get(k) for k in ("contract", "currentPhase", "completedPhases", "phaseHistory", "evidenceRefs",
                                   "deliverables", "resumePointer", "sessions", "updatedAt")}
