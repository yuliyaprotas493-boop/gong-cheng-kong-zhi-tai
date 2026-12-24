"""Stage F · 长目标动态检查点图（Model-Declared Dynamic Checkpoint Graph）。

架构修正（针对 5757405）：宿主不再预设任何阶段名、阶段顺序或线性流水线。
阶段/分支由模型按目标自主声明与更新：可自定义名称、声明依赖形成分支或并行路径、
激活多个节点、完成（仅记为 recorded）、重新打开（reopen）已记录节点。
宿主只负责状态与证据的真实性：
- 结构完整性校验（引用的节点/依赖必须已声明、id 合法）；
- 证据引用的真实文件存在性、sha256、字节数与记录时间；
- 崩溃安全的原子落盘（临时文件 + os.replace）与跨会话恢复指针。
关键约束：**证据文件存在 ≠ 验收/验证通过**。节点与成果的记录状态（recorded/unverified）
与验证状态（verified/failed/unknown）分开保存；验证状态只能由宿主根据真实验收检查结果写入
（apply_verification），模型通过工具不能把任何节点或成果标为 verified。
"""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from .orchestrator import read_json, write_json
from .evidence_progress import candidate_revision

FILE = "phase-checkpoint.json"
CONTRACT = "stage-f.dynamic-checkpoint-graph/2"
ID_RX = re.compile(r"^[\w][\w.\-:/ ]{0,79}$")
RECORD_STATES = ("declared", "active", "recorded", "reopened")
MODEL_DELIVERABLE_STATES = ("pending", "recorded")
VERIFY_STATES = ("unverified", "verified", "failed", "unknown")

PHASE_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "checkpoint_phase",
        "description": (
            "Persist your own dynamic plan checkpoints for a long goal. You choose phase/branch names, order, "
            "dependencies (branching or parallel paths) and may reopen recorded phases. Actions: "
            "declare (phase, depends_on?, branch?), activate (phase), record (phase, evidence_refs) = mark work recorded, "
            "reopen (phase, note?), deliverable (deliverable, evidence_refs?) = mark deliverable recorded, "
            "note (note). Recording is NOT verification: verification status is written only by the host from real "
            "acceptance checks. Checkpoints survive process restarts."),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["declare", "activate", "record", "reopen", "deliverable", "note"]},
                "phase": {"type": "string", "description": "Your own phase/branch id or name."},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "branch": {"type": "string", "description": "Optional branch/track label for parallel paths."},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
                "note": {"type": "string"},
                "deliverable": {"type": "string"},
            },
            "required": ["action"],
        },
    },
}


def _path(gdir: Path) -> Path:
    return Path(gdir) / FILE


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def candidate_hash(candidate_dir: Path) -> str:
    h = hashlib.sha256()
    if Path(candidate_dir).is_dir():
        for p in sorted(Path(candidate_dir).rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(candidate_dir)).encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:24]


def load(gdir: Path) -> dict | None:
    cp = read_json(_path(gdir), None)
    return cp if isinstance(cp, dict) and cp.get("contract") == CONTRACT else None


def init(gdir: Path, gid: str, session: str, deliverables: list[str] | None = None) -> dict:
    cp = load(gdir)
    if cp:
        return cp
    now = int(time.time())
    cp = {
        "contract": CONTRACT, "goalId": gid,
        "declaredBy": "model", "nodes": {}, "nodeOrder": [], "history": [],
        "deliverables": {str(d): {"recordStatus": "pending", "evidence": [], "verification": {"status": "unverified"},
                                  "updatedAt": now} for d in deliverables or []},
        "resumePointer": {"activeNodes": [], "step": 0, "stateVersion": 0, "candidateHash": None, "session": session},
        "sessions": [{"session": session, "event": "started", "at": now}],
        "updatedAt": now,
    }
    write_json(_path(gdir), cp)
    return cp


def _evidence(gdir: Path, refs) -> list[dict]:
    """记录证据引用的真实状态：存在性、sha256、字节数。存在只记 exists=True，不代表验证通过。"""
    out = []
    for r in refs or []:
        rel = str(r).strip().lstrip("/")
        item = {"ref": rel, "exists": False, "recordedAt": int(time.time())}
        if rel and ".." not in Path(rel).parts:
            for base in (Path(gdir) / "candidate", Path(gdir)):
                p = base / rel
                if p.is_file():
                    item.update({"exists": True, "sha256": _sha(p), "bytes": p.stat().st_size})
                    break
        out.append(item)
    return out


def _node(cp: dict, pid: str) -> dict | None:
    return cp["nodes"].get(pid)


def apply_tool(gdir: Path, session: str, args: dict) -> dict:
    cp = load(gdir)
    if not cp:
        return {"ok": False, "error": "phase_checkpoint_not_enabled"}
    now = int(time.time())
    action = str(args.get("action") or "")
    pid = str(args.get("phase") or "").strip()
    if action in ("declare", "activate", "record", "reopen") and not ID_RX.match(pid):
        return {"ok": False, "error": "phase id required (1-80 chars: letters, digits, _ . - : / space)"}
    res: dict
    if action == "declare":
        deps = [str(d).strip() for d in (args.get("depends_on") or []) if str(d).strip()]
        missing = [d for d in deps if d not in cp["nodes"]]
        if missing:
            return {"ok": False, "error": "depends_on references undeclared phases: " + ",".join(missing)}
        if pid in deps:
            return {"ok": False, "error": "phase cannot depend on itself"}
        n = cp["nodes"].get(pid)
        if n is None:
            n = {"id": pid, "recordStatus": "declared", "dependsOn": deps, "branch": args.get("branch"),
                 "evidence": [], "verification": {"status": "unverified"}, "declaredAt": now, "reopenCount": 0}
            cp["nodes"][pid] = n
            cp["nodeOrder"].append(pid)
        else:
            n["dependsOn"] = sorted(set(n.get("dependsOn") or []) | set(deps))
            if args.get("branch"):
                n["branch"] = args.get("branch")
        res = {"ok": True, "declared": pid, "dependsOn": n["dependsOn"]}
    elif action == "activate":
        n = _node(cp, pid)
        if n is None:
            return {"ok": False, "error": f"phase not declared: {pid}"}
        n["recordStatus"] = "active"
        res = {"ok": True, "active": pid}
    elif action == "record":
        n = _node(cp, pid)
        if n is None:
            return {"ok": False, "error": f"phase not declared: {pid} (declare it first)"}
        ev = _evidence(gdir, args.get("evidence_refs"))
        if not ev:
            return {"ok": False, "error": "record requires evidence_refs"}
        n["evidence"] = (n.get("evidence") or []) + ev
        n["recordStatus"] = "recorded"
        n["recordedAt"], n["recordedSession"] = now, session
        # 记录证据后验证状态回到 unverified：旧验证不自动延续到新证据。
        n["verification"] = {"status": "unverified", "reason": "recorded_not_verified"}
        res = {"ok": True, "recorded": pid, "evidence": ev, "verification": n["verification"]["status"],
               "note": "recorded ≠ verified；验证状态只由宿主真实验收写入"}
    elif action == "reopen":
        n = _node(cp, pid)
        if n is None:
            return {"ok": False, "error": f"phase not declared: {pid}"}
        n["recordStatus"] = "reopened"
        n["reopenCount"] = int(n.get("reopenCount", 0)) + 1
        n["verification"] = {"status": "unverified", "reason": "reopened"}
        res = {"ok": True, "reopened": pid, "reopenCount": n["reopenCount"]}
    elif action == "deliverable":
        name = str(args.get("deliverable") or "").strip()
        if not name:
            return {"ok": False, "error": "deliverable required"}
        d = cp["deliverables"].setdefault(name, {"recordStatus": "pending", "evidence": [],
                                                 "verification": {"status": "unverified"}})
        d["evidence"] = (d.get("evidence") or []) + _evidence(gdir, args.get("evidence_refs") or [name])
        d["recordStatus"], d["updatedAt"] = "recorded", now
        d["verification"] = {"status": "unverified", "reason": "recorded_not_verified"}
        res = {"ok": True, "deliverable": name, "recordStatus": "recorded",
               "verification": "unverified", "evidence": d["evidence"][-3:]}
    elif action == "note":
        res = {"ok": True, "noted": True}
    else:
        return {"ok": False, "error": "unknown action"}
    cp["history"].append({"action": action, "phase": pid or None, "deliverable": args.get("deliverable"),
                          "note": str(args.get("note") or "")[:400], "at": now, "session": session})
    cp["history"] = cp["history"][-300:]
    cp["updatedAt"] = now
    _refresh_pointer(cp, gdir)
    write_json(_path(gdir), cp)
    res["activeNodes"] = active_nodes(cp)
    return res


def apply_verification(gdir: Path, acceptance: dict | None, candidate_hash_now: str | None = None) -> dict | None:
    """仅宿主调用：把真实验收结论写入成果/节点验证状态。文件存在类检查不算验证。"""
    cp = load(gdir)
    if not cp or not isinstance(acceptance, dict):
        return cp
    now = int(time.time())
    current_rev = candidate_revision(Path(gdir) / "candidate")
    bound_rev = acceptance.get("candidateRevision")
    if bound_rev is not None and bound_rev != current_rev:
        for d in cp["deliverables"].values():
            d["verification"] = {"status": "unverified", "reason": "stale_candidate_revision_changed",
                                 "boundCandidateRevision": bound_rev, "currentCandidateRevision": current_rev}
        cp["lastAcceptance"] = {"overallStatus": acceptance.get("overallStatus"), "at": now, "stale": True,
                                "candidateRevision": bound_rev, "currentCandidateRevision": current_rev}
        write_json(_path(gdir), cp)
        return cp
    reqs = acceptance.get("requirements") or []
    real_checks = [r for r in reqs if r.get("kind") not in ("file_exists", "non_empty_answer")
                   and not (r.get("requiresIndependentMeasurement") and r.get("verifiedBy") != "host_bwrap_check")]
    for name, d in cp["deliverables"].items():
        related = [r for r in real_checks if name in str(r.get("id")) or name in str((r.get("checkSpec") or {}).get("path", ""))
                   or name in json_text(r.get("checkSpec"))]
        if not related:
            if d["verification"].get("status") == "verified":
                d["verification"] = {"status": "unverified", "reason": "no_real_check_for_deliverable"}
            continue
        st = _combine([r.get("status") for r in related])
        d["verification"] = {"status": st, "at": now, "checks": [r.get("id") for r in related],
                             "acceptanceCandidateHash": candidate_hash_now, "candidateRevision": bound_rev}
    overall = acceptance.get("overallStatus")
    cp["lastAcceptance"] = {"overallStatus": overall, "at": now, "candidateHash": candidate_hash_now,
                            "candidateRevision": bound_rev or current_rev, "stale": False,
                            "realChecks": len(real_checks)}
    write_json(_path(gdir), cp)
    return cp


def json_text(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False) if obj is not None else ""


def _combine(statuses: list) -> str:
    if any(s == "failed" for s in statuses):
        return "failed"
    if statuses and all(s == "passed" for s in statuses):
        return "verified"
    return "unknown"


def active_nodes(cp: dict) -> list[str]:
    return [k for k in cp.get("nodeOrder") or [] if cp["nodes"][k].get("recordStatus") in ("active", "reopened")]


def _refresh_pointer(cp: dict, gdir: Path) -> None:
    cp["resumePointer"]["activeNodes"] = active_nodes(cp)
    cp["resumePointer"]["recordedNodes"] = [k for k in cp["nodeOrder"] if cp["nodes"][k].get("recordStatus") == "recorded"]


def touch_step(gdir: Path, session: str, step: int, state_version: int) -> None:
    cp = load(gdir)
    if not cp:
        return
    cp["resumePointer"].update({"step": int(step), "stateVersion": int(state_version), "session": session,
                                "candidateHash": candidate_hash(Path(gdir) / "candidate")})
    _refresh_pointer(cp, gdir)
    cp["updatedAt"] = int(time.time())
    write_json(_path(gdir), cp)
    meta = read_json(Path(gdir) / "meta.json", {}) or {}
    if meta.get("acceptanceAttempts"):
        apply_verification(gdir, meta.get("acceptance"), meta.get("lastAcceptanceHash"))


def note_session(gdir: Path, session: str, event: str) -> dict | None:
    cp = load(gdir)
    if not cp:
        return None
    if any(s.get("session") == session for s in cp["sessions"]):
        return None
    ptr = dict(cp["resumePointer"])
    cp["sessions"].append({"session": session, "event": event, "at": int(time.time()), "resumedFrom": ptr,
                           "recordedNodesAtResume": list(ptr.get("recordedNodes") or [])})
    write_json(_path(gdir), cp)
    return ptr


def prompt_block(gdir: Path) -> str | None:
    cp = load(gdir)
    if not cp:
        return None
    lines = ["【F 阶段长目标动态检查点（由你自主规划）】宿主不预设阶段名称、顺序或流水线；"
             "你可按目标用 checkpoint_phase 声明自己的阶段/分支、依赖（可分支或并行）、激活、记录证据、重新打开。"]
    if cp["nodeOrder"]:
        for k in cp["nodeOrder"][:20]:
            n = cp["nodes"][k]
            dep = ("，依赖 " + ",".join(n["dependsOn"])) if n.get("dependsOn") else ""
            br = f"，分支 {n['branch']}" if n.get("branch") else ""
            lines.append(f"- {k}: 记录状态={n['recordStatus']}，验证状态={n['verification'].get('status')}{dep}{br}")
    else:
        lines.append("- 尚未声明任何阶段。")
    if cp["deliverables"]:
        lines.append("成果: " + "; ".join(
            f"{k}=记录:{v['recordStatus']}/验证:{v['verification'].get('status')}" for k, v in cp["deliverables"].items()))
    lines.append("注意：证据文件存在或已记录 ≠ 验收通过；验证状态只由宿主真实验收检查写入。")
    resumed = [s for s in cp["sessions"] if s.get("event") != "started"]
    if resumed:
        last = resumed[-1]
        ptr = last.get("resumedFrom") or {}
        lines.append(f"本目标已跨会话接手 {len(resumed)} 次；接手时步={ptr.get('step')}，"
                     f"已记录节点={','.join(last.get('recordedNodesAtResume') or []) or '无'}。请基于磁盘现状继续，不要重做已记录且未重新打开的工作。")
    return "\n".join(lines)


def public_view(gdir: Path) -> dict | None:
    cp = load(gdir)
    if not cp:
        return None
    return {k: cp.get(k) for k in ("contract", "declaredBy", "nodes", "nodeOrder", "history", "deliverables",
                                   "resumePointer", "sessions", "lastAcceptance", "updatedAt")}
