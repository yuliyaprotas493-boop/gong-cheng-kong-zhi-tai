"""Stage E Round 8 · 就绪触发的贯穿式验收（Readiness-Triggered Continuous Acceptance）。

验收不再只在模型调用 finish 时发生：只要候选成果具备验收条件，就在当轮工具执行结束后立即检查。
- required_deliverables / candidate_ready_for_acceptance：领域无关的就绪判定——
  (a) 要求中点名的每个交付文件都在 candidate/ 中存在且非空（宿主内部目录与日志不计）；
  (b) 候选区内容哈希（排除内部日志目录）相对上一次验收检查发生了变化，相同状态绝不重复检查。
- check_after_turn：先过 D 权威闸门（evaluate 内部每个宿主检查都要授权），再在 bwrap 中运行确定性验收；
  通过 → 把通过状态钉入下一步紧凑上下文；失败 → 记入有界修复历史，触发止损则立即 blocked 并保留全部证据，
  否则把逐项精确失败证据与剩余调用/修复额度回喂下一步。
- reverify_before_commit：提交前若候选内容相对最后一次验收已变化，强制重新验收，过期的通过结论不能提交。
不使用任何固定步号；不增加模型调用预算（验收只运行本地确定性检查）。
"""
from __future__ import annotations

import hashlib
import re
import time

from . import acceptance as acceptance_mod
from . import env_context, env_gate, env_state

HOST_DIR = env_gate.HOST_DIR


def required_deliverables(reqs: list[dict]) -> list[str]:
    out: list[str] = []
    for r in reqs or []:
        rid = str(r.get("id") or "")
        if rid.startswith("deliverable:"):
            name = rid.split(":", 1)[1]
            if name and name not in out:
                out.append(name)
    return out


def candidate_content_hash(candidate_dir) -> str:
    stash = env_context.stash_internal_logs(candidate_dir)
    try:
        snap = env_state.snapshot_dir(candidate_dir)
    finally:
        env_context.restore_internal_logs(candidate_dir, stash)
    h = hashlib.sha256()
    for rel, info in sorted(snap.items()):
        if rel == HOST_DIR or rel.startswith(HOST_DIR + "/") or rel.startswith(env_context.INTERNAL_LOG_DIR + "/"):
            continue
        h.update(f"{rel}\0{info.get('sha256')}\n".encode())
    return h.hexdigest()[:24]


def candidate_ready_for_acceptance(requirements, candidate_dir, state_hash=None, last_checked_hash=None) -> dict:
    names = required_deliverables(requirements)
    if not names:
        return {"ready": False, "reason": "no_named_deliverables", "deliverables": []}
    missing = []
    for rel in names:
        try:
            _, target = env_state.resolve_in_dir(candidate_dir, rel)
        except (ValueError, OSError):
            missing.append(rel)
            continue
        if not target.is_file() or target.stat().st_size == 0:
            missing.append(rel)
    if missing:
        return {"ready": False, "reason": "missing_or_empty:" + ",".join(missing), "deliverables": names}
    h = state_hash or candidate_content_hash(candidate_dir)
    if last_checked_hash is not None and h == last_checked_hash:
        return {"ready": False, "reason": "unchanged_since_last_check", "deliverables": names, "hash": h}
    return {"ready": True, "reason": "deliverables_present_and_changed", "deliverables": names, "hash": h}


def _budget(m: dict, step: int, max_steps: int, sl: dict | None) -> str:
    calls_left = max(0, max_steps - step)
    max_rep = int(m.get("maxRepairs", env_gate.DEFAULT_MAX_REPAIRS))
    rep_left = max(0, max_rep - int((sl or {}).get("repairsUsed", 0)))
    return f"剩余模型调用 {calls_left}/{max_steps}；剩余可修复次数 {rep_left}/{max_rep}"


def surgical_feedback(acc: dict, budget: str) -> str:
    passed = [str(r.get("id")) for r in acc.get("requirements") or [] if r.get("status") == "passed"]
    lines = [f"[贯穿式真实验收 overallStatus={acc.get('overallStatus')}] 候选成果已具备验收条件，宿主已自动检查。",
             "已通过的要求：" + (", ".join(passed) if passed else "无")]
    for r in acc.get("requirements") or []:
        if r.get("status") == "passed":
            continue
        ev = str(r.get("evidence") or "")
        mm = re.search(r"\brun (host-\d+)\b", ev)
        ref = f"（完整日志 .stage_e_logs/accept-{mm.group(1).split('-')[1]}.stdout.txt / .stderr.txt）" if mm else ""
        lines.append(f"- 未通过 {r.get('id')} [{r.get('status')}] {str(r.get('description'))[:160]} → {ev[:600]}{ref}")
    for d in acc.get("declaredDeliverablesMissing") or []:
        lines.append(f"- 声明交付物缺失或为空: {d}")
    lines.append(f"请只针对上述未通过项修复对应缺陷并自行复核；修复后系统会在内容变化时再次自动验收（{budget}）。"
                 "全部通过后再调用 finish。")
    return "\n".join(lines)


def _record(wb, m: dict, acc: dict, step: int, h: str, trigger: str) -> None:
    from . import evidence_progress
    rev = evidence_progress.candidate_revision(wb.gdir(m["goalId"]) / "candidate")
    acc = dict(acc, candidateRevision=rev, stale=False)
    m.setdefault("acceptanceAttempts", []).append(dict(acc, step=step, at=int(time.time()), trigger=trigger,
                                                     candidateHash=h))
    m["acceptanceStatus"], m["acceptance"] = acc["overallStatus"], acc
    m["acceptanceCandidateRevision"] = rev
    m["lastAcceptanceHash"] = h
    wb.save(m)
    wb.event(m["goalId"], "acceptance_evaluated", overallStatus=acc["overallStatus"], counts=acc["counts"],
             step=step, trigger=trigger)


def check_after_turn(wb, gid: str, route: dict, step: int, max_steps: int, latest: dict, mem: dict) -> str:
    """当轮工具执行后调用。返回 continue / stop_loss / halted。"""
    from .orchestrator import write_json
    m = wb.meta(gid)
    candidate_dir = wb.gdir(gid) / "candidate"
    reqs = env_gate.requirements_for(m)
    ready = candidate_ready_for_acceptance(reqs, candidate_dir, None, m.get("lastAcceptanceHash"))
    if not ready["ready"]:
        return "continue"
    acc, denied = env_gate.evaluate(wb, m, route, None)
    m = wb.meta(gid)
    if denied is not None:
        return "halted"
    h = ready["hash"]
    _record(wb, m, acc, step, h, "readiness")
    m.setdefault("continuousChecks", []).append({"step": step, "hash": h, "overallStatus": acc["overallStatus"]})
    status = acc["overallStatus"]
    if status == "passed":
        m["acceptancePin"] = ("[贯穿式真实验收 overallStatus=passed] 当前候选内容已通过全部目标要求。"
                              "若之后再修改任何文件，提交前会重新验收最终版本。确认无误后调用 finish(summary, deliverables)。")
        wb.save(m)
        env_gate.save_evidence(wb, m)
        wb.event(gid, "continuous_acceptance_passed", step=step)
        return "continue"
    if status != "failed":
        m["acceptancePin"] = surgical_feedback(acc, _budget(m, step, max_steps, None)).replace(
            "请只针对上述未通过项修复对应缺陷并自行复核", "上述要求尚无确定性验证证据（未知不等于通过）；请补充真实验证")
        wb.save(m)
        env_gate.save_evidence(wb, m)
        return "continue"
    sl = acceptance_mod.should_stop_loss(m["acceptanceAttempts"], int(m.get("maxRepairs", env_gate.DEFAULT_MAX_REPAIRS)))
    feedback = surgical_feedback(acc, _budget(m, step, max_steps, sl))
    m["acceptancePin"] = feedback
    if step < max_steps and not sl["stop_loss"]:
        m["acceptanceRepairs"] = int(m.get("acceptanceRepairs", 0)) + 1
        latest.setdefault("notices", []).append(feedback)
        mem["latest"] = latest
        write_json(wb.gdir(gid) / "env-memory.json", mem)
        wb.save(m)
        wb.event(gid, "acceptance_repair_requested", step=step, trigger="readiness",
                 failureSignature=acc.get("failureSignature"))
        return "continue"
    reason = sl["reason"] if sl["stop_loss"] else f"no_steps_left:{step}/{max_steps}"
    m["stopLoss"] = {"stop_loss": True, "reason": reason, "at": int(time.time()), "trigger": "readiness",
                     "repairsUsed": sl["repairsUsed"], "maxRepairs": sl["maxRepairs"]}
    wb.save(m)
    wb.event(gid, "acceptance_stop_loss", reason=reason, trigger="readiness")
    env_gate.save_evidence(wb, m)
    return "stop_loss"


def reverify_before_commit(wb, gid: str, route: dict, finish_args: dict | None) -> dict | None:
    """提交前：候选内容若与最后一次验收时不同，则强制重新验收最终版本。返回被拒绝的授权或 None。"""
    m = wb.meta(gid)
    if not m.get("acceptanceAttempts") or not m.get("lastAcceptanceHash"):
        return None
    h = candidate_content_hash(wb.gdir(gid) / "candidate")
    if h == m.get("lastAcceptanceHash"):
        return None
    acc, denied = env_gate.evaluate(wb, m, route, finish_args)
    m = wb.meta(gid)
    if denied is not None:
        return denied
    _record(wb, m, acc, len(m.get("envSteps") or []), h, "reverify_before_commit")
    wb.event(gid, "acceptance_reverified_before_commit", overallStatus=acc["overallStatus"])
    return None
