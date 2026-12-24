"""Stage E Closure (Round 7) · 环境闭环的确定性提交门与目标绑定三态验收（从 env_loop 拆出，按职责分模块）。

- commit_gate：结构性提交检查 + 三态验收结论 + 提交授权结论；只有全部通过才把 candidate/ 提升到 files/work/<goalId>/。
- acceptance_on_finish：finish 时运行验收；failed 且仍有步数与修复额度且未触发止损时回喂失败证据要求有界修复。
- final_gate：循环结束时补做验收、提交前 authorize_commit、落盘回执一致性结论与验收证据。
"""
from __future__ import annotations

import time

from . import acceptance as acceptance_mod
from . import env_context, env_gate, env_state, handoff
from .orchestrator import write_json

def commit_gate(wb, m: dict, finish_args: dict | None, *, aborted_reason: str | None = None,
                 acceptance_result: dict | None = None, forced_status: str | None = None) -> dict:
    gid = m["goalId"]
    gdir = wb.gdir(gid)
    candidate_dir, committed_dir = gdir / "candidate", gdir / "files" / "work" / gid
    base_manifest = env_state.load_base_manifest(gdir)
    diff = env_state.compute_diff(base_manifest, candidate_dir)
    m["candidateDiff"] = diff
    reasons: list[str] = [aborted_reason] if aborted_reason else []
    if finish_args is None:
        reasons.append("model_did_not_call_finish")

    deliverables: list[str] = []
    summary = str(finish_args.get("summary") or "").strip() if isinstance(finish_args, dict) else ""
    ui_intent = finish_args.get("ui") if isinstance(finish_args, dict) and isinstance(finish_args.get("ui"), dict) else None
    if isinstance(finish_args, dict) and isinstance(finish_args.get("deliverables"), list):
        for d in finish_args["deliverables"]:
            if isinstance(d, str) and d.strip():
                try:
                    deliverables.append(env_state.safe_rel(d))
                except ValueError:
                    reasons.append(f"invalid_deliverable_path:{d}")

    if not deliverables and not summary:
        reasons.append("empty_summary_and_deliverables")
    for rel in deliverables:
        _, target = env_state.resolve_in_dir(candidate_dir, rel)
        if not target.is_file() or target.stat().st_size == 0:
            reasons.append(f"missing_or_empty_deliverable:{rel}")

    sandbox_receipts = [(rid, r) for rid, r in m.get("receipts", {}).items() if str(rid).startswith("env-")]
    if sandbox_receipts:
        unknowns = [rid for rid, r in sandbox_receipts if r.get("status") == "unknown"]
        if unknowns:
            reasons.append("unknown_sandbox_receipts:" + ",".join(unknowns))
        last_id, last_r = sandbox_receipts[-1]
        if last_r.get("status") != "succeeded" or last_r.get("exitCode") not in (0, None):
            reasons.append(f"last_sandbox_failed:{last_id}:exit={last_r.get('exitCode')}")

    m["envSummary"], m["deliverables"] = summary, deliverables
    if ui_intent is not None:
        ui_intent.setdefault("protocol", "stage-e.genui/1")
        ui_intent.setdefault("origin", "model")
        ui_intent["basedOn"] = str(ui_intent.get("basedOn") or f"env-v{int(m.get('stateVersion', 0)) + 1}")
        m["uiIntent"], m["uiIntentProvided"] = ui_intent, True

    if acceptance_result is not None:
        if acceptance_result.get("overallStatus") != "passed":
            reasons.append("acceptance_" + str(acceptance_result.get("overallStatus")))
        m["acceptanceStatus"] = acceptance_result.get("overallStatus")
        m["acceptance"] = acceptance_result
    if forced_status:
        reasons.append("commit_not_authorized:" + forced_status)
    if not reasons:
        promoted = env_state.promote_candidate(candidate_dir, committed_dir, base_manifest)
        m["stateVersion"] = int(m.get("stateVersion", 0)) + 1
        m["committedStateVersion"] = m["stateVersion"]
        m["candidateDiff"] = promoted
        m["status"] = "completed"
        m["workMode"] = "answer" if not deliverables else "deliverable"
        m["commitGate"] = {"passed": True, "reasons": [], "committedAt": int(time.time())}
        wb.event(gid, "env_committed", stateVersion=m["stateVersion"], deliverables=deliverables,
                 diffSummary=promoted["summary"])
    else:
        m["status"] = forced_status or ("needs_reconcile" if acceptance_result is not None
                                      and acceptance_result.get("overallStatus") == "unknown"
                                      and set(reasons) <= {"acceptance_unknown"} else "blocked")
        if forced_status in env_gate.HALT_STATUSES:
            m["status"] = forced_status
        m["commitGate"] = {"passed": False, "reasons": reasons, "checkedAt": int(time.time())}
        wb.event(gid, "env_commit_blocked", reasons=reasons, stateVersion=m.get("stateVersion", 0))

    write_json(gdir / "env-state.json", {
        "goalId": gid, "executionMode": "environment", "stateVersion": m.get("stateVersion", 0),
        "committedStateVersion": m.get("committedStateVersion"), "status": m["status"],
        "commitGate": m["commitGate"], "deliverables": deliverables, "candidateDiff": m["candidateDiff"],
        "acceptanceStatus": m.get("acceptanceStatus"),
    })
    wb.save(m)
    handoff.seal(wb, m, "env-finish")
    return m



def acceptance_on_finish(wb, gid: str, route: dict, finish_args: dict, step: int, max_steps: int,
                          latest: dict, mem: dict) -> str:
    """finish 时运行目标绑定三态验收。返回 commit / repair / halted。"""
    m = wb.meta(gid)
    acc, denied = env_gate.evaluate(wb, m, route, finish_args)
    m = wb.meta(gid)
    if denied is not None:
        return "halted"
    m.setdefault("acceptanceAttempts", []).append(dict(acc, step=step, at=int(time.time())))
    m["acceptanceStatus"] = acc["overallStatus"]
    m["acceptance"] = acc
    wb.save(m)
    wb.event(gid, "acceptance_evaluated", overallStatus=acc["overallStatus"], counts=acc["counts"], step=step)
    if acc["overallStatus"] != "failed":
        env_gate.save_evidence(wb, m)
        return "commit"
    hist = m["acceptanceAttempts"]
    sl = acceptance_mod.should_stop_loss(hist, int(m.get("maxRepairs", env_gate.DEFAULT_MAX_REPAIRS)))
    if step < max_steps and not sl["stop_loss"]:
        m["acceptanceRepairs"] = int(m.get("acceptanceRepairs", 0)) + 1
        wb.save(m)
        left = int(m.get("maxRepairs", env_gate.DEFAULT_MAX_REPAIRS)) - sl["repairsUsed"]
        latest["notices"].append(env_gate.failure_feedback(acc, max(0, left)))
        mem["latest"] = latest
        write_json(wb.gdir(gid) / "env-memory.json", mem)
        wb.event(gid, "acceptance_repair_requested", step=step, failureSignature=acc.get("failureSignature"))
        return "repair"
    reason = sl["reason"] if sl["stop_loss"] else f"no_steps_left:{step}/{max_steps}"
    m["stopLoss"] = {"stop_loss": True, "reason": reason, "at": int(time.time()),
                     "repairsUsed": sl["repairsUsed"], "maxRepairs": sl["maxRepairs"]}
    wb.save(m)
    wb.event(gid, "acceptance_stop_loss", reason=reason)
    env_gate.save_evidence(wb, m)
    return "commit"


def final_gate(wb, gid: str, route: dict, finish_args: dict | None, aborted_reason: str | None) -> dict:
    gdir = wb.gdir(gid)
    m = wb.meta(gid)
    if finish_args is None or not m.get("acceptanceAttempts"):
        acc, denied = env_gate.evaluate(wb, m, route, finish_args)
        m = wb.meta(gid)
        if denied is not None:
            return m
        m.setdefault("acceptanceAttempts", []).append(dict(acc, step=len(m.get("envSteps") or []), at=int(time.time()),
                                                         finishCalled=finish_args is not None))
        m["acceptanceStatus"], m["acceptance"] = acc["overallStatus"], acc
        wb.save(m)
    from . import env_continuous
    denied = env_continuous.reverify_before_commit(wb, gid, route, finish_args)
    m = wb.meta(gid)
    if denied is not None:
        return m
    acc = m.get("acceptance")
    if acc is not None and acc.get("overallStatus") == "passed":
        m.pop("acceptancePin", None)
    elif acc is not None:
        m["acceptancePin"] = env_continuous.surgical_feedback(acc, "已结束")
    forced = None
    if finish_args is not None or (acc or {}).get("overallStatus") == "passed":
        cdec = env_gate.guard(wb, m, "candidate_commit", "env_commit", route, kind="candidate_commit")
        m = wb.meta(gid)
        m["commitAuthorization"] = {k: cdec.get(k) for k in ("allowed", "invocationId", "control", "reason")}
        wb.save(m)
        if not cdec.get("allowed"):
            forced = cdec.get("haltStatus") or "blocked"
    stash = env_context.stash_internal_logs(gdir / "candidate")
    try:
        commit_gate(wb, m, finish_args, aborted_reason=aborted_reason, acceptance_result=acc, forced_status=forced)
    finally:
        env_context.restore_internal_logs(gdir / "candidate", stash)
    out = wb.meta(gid)
    out["receiptConsistency"] = env_gate.receipt_consistency(wb, gid)
    wb.save(out)
    env_gate.save_evidence(wb, out)
    return out


