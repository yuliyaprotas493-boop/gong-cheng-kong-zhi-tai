"""Stage E Closure (Round 7) · 集成闸门：统一 D/E 授权与调用回执 + 目标绑定三态真实验收提交门。

- guard：在每一次模型调用、文件写入、沙箱运行、候选提交之前生成确定性 invocationId 并调用
  d_receipts.authorize_invocation；paused_by_authority 立即停在 paused_by_authority，revoked_by_authority
  终态停止并阻止提交，revised 时采纳新版本并把 revisedInstruction 注入下一步状态增量上下文。
- receipt_model_call：每次模型调用后以同一 invocationId 写入 D genai_spans（费用未知为 SQL NULL）。
- acceptance_gate：finish 或循环结束时逐项独立核验目标要求；宿主定义的检查命令由宿主在 bwrap 中确定性执行，
  模型自写命令/自贴 covers 标签不能替代宿主检查，也不能在宿主检查失败时翻转结论。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from . import acceptance, authority, d_authority, d_receipts, env_context, env_state, env_tools, handoff, ledger
from .orchestrator import write_json

HOST_DIR = ".stage_e_host_checks"
DEFAULT_MAX_REPAIRS = 2
HALT_STATUSES = ("paused_by_authority", "revoked_by_authority")


def _binding(wb, m: dict) -> tuple[str | None, str | None]:
    a = m.get("authority") or {}
    return a.get("dGoalId"), a.get("configPath") or getattr(wb, "authority_config", None)


def next_invocation(m: dict, kind: str) -> str:
    seq = int(m.get("invocationSeq", 0)) + 1
    m["invocationSeq"] = seq
    return d_receipts.new_invocation_id(m["goalId"], kind, seq, int(m.get("generation", 1)))


def guard(wb, m: dict, action: str, where: str, route: dict | None = None, kind: str = "env_step") -> dict:
    """返回 {"allowed", "invocationId", "control", ...}；不允许时已把停止状态写入 meta 并封存胶囊。"""
    gid = m["goalId"]
    gdir = wb.gdir(gid)
    d_goal, cfg = _binding(wb, m)
    iid = next_invocation(m, kind if action == "model_call" else action)
    if d_goal and not m.get("dAuthorityBaselined"):
        # 绑定时刻的 D 计划版本即 E 的已知版本：绑定之后的改口才会被识别为 revised
        bound = (m.get("authority") or {}).get("boundPlanRevision")
        if isinstance(bound, int):
            d_authority._write_json(gdir / d_authority.KNOWN_FILE, {"dGoalId": d_goal, "planRevision": bound})
        m["dAuthorityBaselined"] = True
    dec = d_receipts.authorize_invocation(gdir, iid, d_goal_id=d_goal, config_path=cfg, e_goal_id=gid,
                                          action=action, route=route, kind=kind)
    if d_goal:
        authority.gate(wb, m, where)  # 保留 E 侧权威版本引用记录（meta.authority.revisions）
    control = dec.get("control")
    m["authorityStatus"] = control
    if dec.get("revised") and dec.get("allowed"):
        auth = dec.get("authority") or {}
        d_authority.adopt_revision(gdir, auth)
        revs = m.setdefault("dRevisedInstructions", [])
        if not any(r.get("planRevision") == auth.get("planRevision") for r in revs):
            revs.append({"planRevision": auth.get("planRevision"), "revisedInstruction": dec.get("revisedInstruction")})
        wb.event(gid, "d_revision_adopted", planRevision=auth.get("planRevision"), where=where)
        m["authorityStatus"] = "revised"
    wb.save(m)
    if dec.get("allowed"):
        return dec
    if control == "revoked_by_authority":
        status = "revoked_by_authority"
    elif control == "paused_by_authority":
        status = "paused_by_authority"
    else:
        status = "blocked"
    m["status"] = status
    m["authorityBlock"] = {"at": int(time.time()), "where": where, "reason": dec.get("reason"),
                          "control": control, "invocationId": iid}
    if status == "revoked_by_authority":
        m["commitGate"] = {"passed": False, "reasons": ["revoked_by_authority:" + str(dec.get("reason"))],
                          "checkedAt": int(time.time())}
        m["task_passed"] = False
    wb.save(m)
    wb.event(gid, status, where=where, reason=dec.get("reason"), control=control)
    handoff.seal(wb, m, status.replace("_", "-"))
    dec["haltStatus"] = status
    return dec


def receipt_model_call(wb, m: dict, iid: str, route: dict, res: dict | None, kind: str = "env_step",
                       error: str = "") -> dict:
    d_goal, _ = _binding(wb, m)
    plan_rev = None
    if d_goal:
        known = d_authority._read_json(wb.gdir(m["goalId"]) / d_authority.KNOWN_FILE, {})
        plan_rev = known.get("planRevision")
    out = d_receipts.record_unified_receipt(
        wb.gdir(m["goalId"]), iid, d_goal_id=d_goal, e_goal_id=m["goalId"], plan_revision=plan_rev, route=route,
        res=res, latency_ms=int((res or {}).get("elapsedMs") or 0), outcome="ok" if res is not None else "error",
        error_code=error, kind=kind, cost_usd=None)
    m["invocationReceiptCount"] = len(d_authority.read_jsonl(wb.gdir(m["goalId"]) / d_receipts.RECEIPTS))
    return out


def receipt_consistency(wb, gid: str) -> dict:
    return d_receipts.verify_receipt_consistency(ledger.db_path(), wb.gdir(gid))


def revision_entries(m: dict) -> list[dict]:
    revs = [dict(r) for r in authority.revision_context(m)]
    for r in m.get("dRevisedInstructions") or []:
        hit = next((x for x in revs if x.get("planRevision") == r.get("planRevision")), None)
        if hit is None:
            revs.append({"planRevision": r.get("planRevision"), "objective": r.get("revisedInstruction")})
        elif r.get("revisedInstruction"):
            hit["objective"] = r["revisedInstruction"]
    return revs


def requirements_for(m: dict) -> list[dict]:
    return acceptance.extract_goal_requirements(str(m.get("text") or ""), m.get("acceptanceRequirements") or None)


def _host_requirements(reqs: list[dict]) -> list[dict]:
    return [r for r in reqs if r.get("source") == "explicit"
            and (r.get("kind") == "command_exit_zero" or (r.get("checkSpec") or {}).get("command"))]


def _model_runs(m: dict) -> list[dict]:
    """模型自己运行的沙箱回执：剥掉 covers 自贴标签，模型不能用自贴标签证明目标要求。"""
    runs = []
    for rid, r in (m.get("receipts") or {}).items():
        if str(rid).startswith("env-") and isinstance(r, dict):
            runs.append({k: v for k, v in r.items() if k not in ("covers", "coversRequirementIds")} | {"id": rid})
    return runs


def run_host_checks(wb, m: dict, route: dict | None, reqs: list[dict]) -> tuple[list[dict], dict | None]:
    """宿主定义的检查：把宿主文件临时放入候选区，在真实 bwrap 中执行；返回 (宿主运行记录, 被拒绝的授权)。"""
    gid = m["goalId"]
    gdir = wb.gdir(gid)
    candidate_dir = gdir / "candidate"
    host_reqs = _host_requirements(reqs)
    if not host_reqs:
        return [], None
    runs: list[dict] = []
    host_dir = candidate_dir / HOST_DIR
    stash = env_context.stash_internal_logs(candidate_dir)
    try:
        files = m.get("acceptanceFiles") or {}
        if files:
            host_dir.mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                _, target = env_state.resolve_in_dir(host_dir, str(name))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(content), encoding="utf-8")
        for req in host_reqs:
            spec = req.get("checkSpec") or {}
            cmd = str(spec.get("command") or "")
            dec = guard(wb, m, "sandbox_run", f"acceptance_host_check:{req['id']}", route, kind="acceptance")
            m = wb.meta(gid)
            if not dec.get("allowed"):
                return runs, dec
            n = int(m.get("acceptanceRunSeq", 0)) + 1
            m["acceptanceRunSeq"] = n
            if not cmd:
                runs.append({"id": f"host-{n}", "requirementId": req["id"], "hostCheck": True,
                             "command": "", "status": "unknown", "exitCode": None})
                continue
            res, summary = env_tools.run_in_bwrap(candidate_dir, gdir / "runtime", gdir / "env-logs",
                                                 f"accept-{n}", cmd, int(spec.get("timeoutSec") or 60))
            run = {"id": f"host-{n}", "requirementId": req["id"], "hostCheck": True, "acceptance": True,
                   "command": cmd, "status": res.get("status"), "exitCode": res.get("exitCode"),
                   "sandbox": res.get("sandbox"), "stdout": res.get("stdout"),
                   "stderr": res.get("stderr"),
                   "stdoutLog": res.get("stdoutLog"), "stderrLog": res.get("stderrLog"), "covers": [req["id"]] + [str(c) for c in spec.get("covers") or []],
                   "expectExitCode": spec.get("expectExitCode")}
            runs.append(run)
            m.setdefault("acceptanceHostRuns", []).append({k: run[k] for k in (
                "id", "requirementId", "command", "status", "exitCode", "sandbox")})
            wb.save(m)
    finally:
        if host_dir.exists():
            shutil.rmtree(host_dir)
        env_context.restore_internal_logs(candidate_dir, stash)
    return runs, None


def evaluate(wb, m: dict, route: dict | None, finish_args: dict | None) -> tuple[dict, dict | None]:
    gid = m["goalId"]
    gdir = wb.gdir(gid)
    candidate_dir = gdir / "candidate"
    reqs = requirements_for(m)
    host_runs, denied = run_host_checks(wb, m, route, reqs)
    m = wb.meta(gid)
    if denied is not None:
        return {}, denied
    host_ids = {r["id"] for r in _host_requirements(reqs)}
    summary = str((finish_args or {}).get("summary") or "").strip() if isinstance(finish_args, dict) else ""
    deliverables = [d for d in ((finish_args or {}).get("deliverables") or []) if isinstance(d, str)] \
        if isinstance(finish_args, dict) else []
    stash = env_context.stash_internal_logs(candidate_dir)
    try:
        diff = env_state.compute_diff(env_state.load_base_manifest(gdir), candidate_dir)
        base = acceptance.evaluate_candidate_acceptance(
            candidate_dir, reqs, goal_text=str(m.get("text") or ""), candidate_diff=diff,
            deliverables=deliverables, summary=summary, sandbox_runs=_model_runs(m) + host_runs, run_sandbox_fn=None)
    finally:
        env_context.restore_internal_logs(candidate_dir, stash)
    results = []
    for req, res in zip(reqs, base["requirements"]):
        res = dict(res)
        if req["id"] in host_ids:
            hr = next((h for h in host_runs if h["requirementId"] == req["id"]), None)
            if hr is None:
                res["status"], res["evidence"] = "unknown", "宿主检查未执行"
            else:
                st, ev = acceptance._check_run(hr, req.get("checkSpec") or {}, f"host run {hr['id']}")
                res["status"], res["evidence"] = st, "宿主确定性检查 " + ev
            res["verifiedBy"] = "host_bwrap_check"
        elif res["status"] == "passed" and req.get("kind") in ("behavior", "command_exit_zero"):
            res["verifiedBy"] = "model_run_or_static"
        results.append(res)
    from . import evidence_progress as _ep
    for req, res in zip(reqs, results):
        if not (req.get("independentMeasurement") or req.get("performanceGoal")):
            continue
        host_ok = res.get("verifiedBy") == "host_bwrap_check" and req["id"] in host_ids
        if res.get("status") == "passed" and not host_ok:
            res["status"] = "unknown"
            res["evidence"] = "性能/行为目标必须由宿主独立测量验证；报告存在或命令 exit 0 本身不算达成。原证据: " + str(res.get("evidence"))[:300]
        res["requiresIndependentMeasurement"] = True
    counts = {s_: sum(1 for x in results if x["status"] == s_) for s_ in ("passed", "failed", "unknown")}
    # 宿主检查覆盖的抽取要求：只有宿主检查自身通过才能算通过
    host_failed = [h for h in host_runs if acceptance._exit_ok(h, h.get("expectExitCode")) is False]
    host_unknown = [h for h in host_runs if acceptance._exit_ok(h, h.get("expectExitCode")) is None]
    counts = {s: sum(1 for x in results if x["status"] == s) for s in ("passed", "failed", "unknown")}
    if not results:
        overall = "unknown"
    elif counts["failed"] or base["declaredDeliverablesMissing"] or host_failed:
        overall = "failed"
    elif counts["unknown"] or host_unknown:
        overall = "unknown"
    else:
        overall = "passed"
    out = dict(base, overallStatus=overall, canCommit=overall == "passed", taskPassed=overall == "passed",
               requirements=results, counts=counts, hostChecks=[
                   {k: h.get(k) for k in ("id", "requirementId", "command", "status", "exitCode", "sandbox")}
                   for h in host_runs],
               recommendedStatus={"passed": "completed", "failed": "blocked", "unknown": "needs_reconcile"}[overall])
    out["candidateRevision"] = _ep.candidate_revision(candidate_dir)
    if overall != "passed":
        # 稳定失败签名：只看要求 id 与三态，不含每次变化的运行编号，便于识别「同一失败重复出现、无进展」
        import hashlib
        sig = sorted(f"{x['id']}={x['status']}" for x in results if x["status"] != "passed")
        sig += [f"missing:{d}" for d in sorted(out.get("declaredDeliverablesMissing") or [])]
        out["failureSignature"] = hashlib.sha256("\n".join(sig or [overall]).encode()).hexdigest()[:16]
    return out, None


def failure_feedback(acc: dict, repairs_left: int) -> str:
    lines = [f"[真实验收未通过 overallStatus={acc.get('overallStatus')}] 候选成果尚未满足目标要求，不能提交。逐项证据："]
    for r in acc.get("requirements") or []:
        if r.get("status") != "passed":
            lines.append(f"- {r.get('id')} [{r.get('status')}] {str(r.get('description'))[:160]} → {str(r.get('evidence'))[:400]}")
    for h in acc.get("hostChecks") or []:
        if h.get("exitCode") not in (0, None) or h.get("status") not in ("succeeded",):
            lines.append(f"- 宿主检查 {h.get('requirementId')} exit={h.get('exitCode')}")
    for d in acc.get("declaredDeliverablesMissing") or []:
        lines.append(f"- 声明交付物缺失或为空: {d}")
    lines.append(f"请针对上述失败证据修复并重新验证后再调用 finish（剩余可修复次数 {repairs_left}）。")
    return "\n".join(lines)


def save_evidence(wb, m: dict) -> None:
    write_json(wb.gdir(m["goalId"]) / "acceptance-evidence.json", {
        "goalId": m["goalId"], "status": m.get("status"), "acceptanceStatus": m.get("acceptanceStatus"),
        "attempts": m.get("acceptanceAttempts") or [], "stopLoss": m.get("stopLoss"),
        "acceptanceRequirements": m.get("acceptanceRequirementsList") or [],
    })
