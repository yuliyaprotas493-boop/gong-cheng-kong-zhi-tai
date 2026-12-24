"""Stage E Round 6 · 环境优先闭环（Environment-First Closed Loop）与确定性提交门。

直接给单个强模型带版本号的隔离候选副本（candidate/）、受控通用能力、不可绕过的 D 权威闸门与确定性提交门；
只有验证通过才从 candidate/ 正式提交到 files/work/<goalId>/，否则保留已提交状态并标 blocked。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import authority, env_commit, env_context, env_continuous, env_gate, env_state, env_tools, handoff
from . import evidence_progress, phase_state
from . import acceptance as acceptance_mod
from .env_llm import chat_tools
from .model_bridge import ModelError, origin_label
from .model_config import resolve_route
from .orchestrator import read_json, write_json

DEFAULT_MAX_STEPS = 12

ENV_SYSTEM_PROMPT = env_context.ENV_SYSTEM_PROMPT


def _snapshot_context(candidate_dir: Path) -> str:
    listing = env_state.list_files(candidate_dir, max_entries=60)
    files = listing.get("files") or []
    if not files:
        return "当前候选工作区为空（0 个文件）。"
    lines = [f"当前候选工作区已有 {listing['total']} 个文件："]
    for f in files[:40]:
        lines.append(f"- {f['path']} ({f['bytes']} bytes, {f['lines']} lines)")
    if listing.get("truncated"):
        lines.append("...（其余文件可用 list_files 查看）")
    return "\n".join(lines)


def _save_messages(gdir: Path, messages: list[dict]) -> None:
    write_json(gdir / "env-messages.json", messages)


def _load_messages(gdir: Path) -> list[dict]:
    return read_json(gdir / "env-messages.json", []) or []


def _record_call(m: dict, res: dict, step: int, kind: str) -> None:
    m.setdefault("modelCalls", []).append({
        "kind": kind, "step": step, "model": res.get("responseModel"),
        "elapsedMs": res.get("elapsedMs"), "usage": res.get("usage"),
        "finishReason": res.get("finishReason"), "callNo": res.get("callNo"), "origin": res.get("origin"),
    })


def _mark_revisions_seen(m: dict) -> None:
    seen = set(m.get("envSeenRevisions") or [])
    for rev in authority.revision_context(m):
        pr = rev.get("planRevision")
        if pr in seen:
            continue
        seen.add(pr)
        for r in (m.get("authority") or {}).get("revisions", []):
            if r.get("planRevision") == pr:
                r.setdefault("appliedToPendingUnits", []).append("env-loop")
    m["envSeenRevisions"] = sorted(seen)


def _check_authority(wb, m: dict, where: str) -> bool:
    g = authority.gate(wb, m, where)
    if g["allowed"]:
        return True
    m["status"] = "paused_by_authority"
    m["authorityBlock"] = {"at": int(time.time()), "where": where, "reason": g["reason"]}
    wb.save(m)
    wb.event(m["goalId"], "paused_by_authority", where=where, reason=g["reason"])
    handoff.seal(wb, m, "paused-by-authority")
    return False


def _run_loop(wb, gid: str, route: dict, messages: list[dict] | None, max_steps: int) -> dict:
    gdir = wb.gdir(gid)
    candidate_dir, state_dir, logs_dir = gdir / "candidate", gdir / "runtime", gdir / "env-logs"
    base_manifest = env_state.load_base_manifest(gdir)
    finish_args: dict | None = None
    aborted_reason: str | None = None
    start_step = len(wb.meta(gid).get("envSteps") or []) + 1
    env_context.restore_internal_logs(candidate_dir, gdir / (env_context.INTERNAL_LOG_DIR + "_stash"))  # 崩溃遗留的暂存日志归位
    mem = env_context.load_memory(gdir)
    legacy_messages = messages if (messages and not mem.get("journal") and not mem.get("latest")
                                   and (gdir / "env-messages.json").is_file() and not (gdir / "env-memory.json").is_file()) else None
    phase_state.note_session(gdir, wb.session, "resumed")
    prog = read_json(gdir / "evidence-progress.json", None) or evidence_progress.new_state()
    naive_base = env_context.messages_chars([
        {"role": "system", "content": ENV_SYSTEM_PROMPT},
        {"role": "user", "content": f"目标：\n{wb.meta(gid).get('text', '')}\n\n{_snapshot_context(candidate_dir)}"},
    ])

    for step in range(start_step, max_steps + 1):
        m = wb.meta(gid)
        if m.get("paused"):
            m["status"] = "paused"
            wb.save(m)
            handoff.seal(wb, m, "env-paused")
            return m
        dec = env_gate.guard(wb, m, "model_call", f"env_step:{step}", route, kind="env_step")
        m = wb.meta(gid)
        if not dec.get("allowed"):
            return m
        model_iid = dec["invocationId"]
        _mark_revisions_seen(m)
        revisions = env_gate.revision_entries(m)
        stash = env_context.stash_internal_logs(candidate_dir)
        try:
            payload = env_context.build_messages(
                goal_text=str(m.get("text") or ""), candidate_dir=candidate_dir,
                state_version=int(m.get("stateVersion", 0)), candidate_diff=m.get("candidateDiff"),
                revisions=revisions, journal=list(mem.get("journal") or []), latest=mem.get("latest"),
                step=step, max_steps=max_steps, acceptance_pin=m.get("acceptancePin"),
                phase_note=phase_state.prompt_block(gdir),
                working_state=evidence_progress.working_state_block(gdir),
            )
        finally:
            env_context.restore_internal_logs(candidate_dir, stash)
        if legacy_messages is not None and step == start_step:
            payload = legacy_messages  # 兼容 Round 6 旧现场：仅首次恢复沿用旧消息，之后切换为状态增量
        write_json(gdir / "env-memory.json", mem)
        _save_messages(gdir, payload)
        prompt_chars = env_context.messages_chars(payload)
        naive_chars = env_context.naive_chars(mem.get("naiveMessages") or [], naive_base)
        tools = env_tools.TOOL_SCHEMAS + ([phase_state.PHASE_TOOL_SCHEMA] if phase_state.load(gdir) else [])
        try:
            res = chat_tools(route, payload, tools=tools, kind="env_step", goal_id=gid, attempt=step)
        except ModelError as e:
            env_gate.receipt_model_call(wb, m, model_iid, route, None, error=str(e)[:200])
            m = wb.meta(gid)
            aborted_reason = f"model_error:{e}"
            break

        env_gate.receipt_model_call(wb, m, model_iid, route, res)
        m = wb.meta(gid)
        _record_call(m, res, step, "env_step")
        m["modelCalls"][-1]["invocationId"] = model_iid
        metrics = m.setdefault("contextMetrics", {"historyMode": env_context.HISTORY_MODE, "steps": [],
                                                  "promptChars": 0, "naivePromptChars": 0, "promptCharsSaved": 0})
        metrics["steps"].append({"step": step, "promptChars": prompt_chars, "naivePromptChars": naive_chars})
        metrics["promptChars"] += prompt_chars
        metrics["naivePromptChars"] += naive_chars
        metrics["promptCharsSaved"] = metrics["naivePromptChars"] - metrics["promptChars"]
        m["historyMode"] = env_context.HISTORY_MODE

        tcs = res.get("toolCalls") or []
        naive = mem.setdefault("naiveMessages", [])
        assistant_msg: dict = {"role": "assistant", "content": res.get("content") or ""}
        if res.get("rawToolCalls"):
            assistant_msg["tool_calls"] = res["rawToolCalls"]
        naive.append(assistant_msg)
        step_rec = {"step": step, "at": int(time.time()), "tools": [], "usage": res.get("usage"),
                    "elapsedMs": res.get("elapsedMs"), "finishReason": res.get("finishReason")}
        prev_latest = mem.get("latest")
        if prev_latest:
            for c in prev_latest.get("calls") or []:
                mem.setdefault("journal", []).append(c["logEntry"])
            if not prev_latest.get("calls"):
                mem.setdefault("journal", []).append({"step": prev_latest.get("step"), "tool": "assistant_text",
                                                      "ok": True})
        latest: dict = {"step": step, "assistantText": res.get("content") or "", "calls": [], "notices": []}

        if not tcs:
            text = (res.get("content") or "").strip()
            step_rec["note"] = "text_only_response"
            m.setdefault("envSteps", []).append(step_rec)
            wb.save(m)
            if text:
                # 直接作答快速通道：纯文字回答且本轮无工具调用即作为最终回答提交，无需额外沙箱或确认轮次。
                finish_args = {"summary": text, "deliverables": []}
                step_rec["note"] = "direct_answer" if step == start_step and start_step == 1 else "text_only_answer"
                m["directAnswer"] = step_rec["note"] == "direct_answer"
                wb.save(m)
                mem["latest"] = latest
                write_json(gdir / "env-memory.json", mem)
                break
            latest["notices"].append("上一轮回复为空。请使用工具完成并验证；若无需文件交付请直接调用 finish(summary, deliverables=[])。")
            mem["latest"] = latest
            write_json(gdir / "env-memory.json", mem)
            continue

        halted_by_auth = False
        phase_boundary_stop = None
        for idx, tc in enumerate(tcs):
            name = tc["name"]
            args = tc["arguments"] if isinstance(tc["arguments"], dict) else {}
            if name == "checkpoint_phase":
                out = phase_state.apply_tool(gdir, wb.session, args) if not tc.get("parseError") else \
                    {"ok": False, "error": tc["parseError"]}
                _add_call(latest, step, name, args, out, tc, candidate_dir, naive)
                step_rec["tools"].append({"name": name, "ok": bool(out.get("ok"))})
                evidence_progress.observe_call(prog, step, name, args, out)
                wb.event(gid, "phase_checkpoint", step=step, ok=bool(out.get("ok")),
                         action=args.get("action"), phase=args.get("phase"))
                import os
                if (out.get("ok") and args.get("action") == "record"
                        and os.environ.get("STAGE_F_PAUSE_AT_CHECKPOINT") == "1"):
                    phase_boundary_stop = str(args.get("phase") or args.get("deliverable") or args.get("action"))
                continue

            if name == "finish":
                if tc.get("parseError"):
                    out = {"ok": False, "error": tc["parseError"]}
                    _add_call(latest, step, name, args, out, tc, candidate_dir, naive)
                    step_rec["tools"].append({"name": name, "ok": False, "error": tc["parseError"]})
                    continue
                finish_args = args
                step_rec["tools"].append({"name": name, "ok": True})
                break

            tool_action = {"write_file": "file_write", "patch_file": "file_write", "run_sandbox": "sandbox_run",
                           "spawn_helper": "model_call"}.get(name)
            tool_iid = None
            if tool_action:
                tdec = env_gate.guard(wb, m, tool_action, f"env_tool:{step}:{name}", route,
                                      kind="env_helper" if name == "spawn_helper" else f"env_tool:{name}")
                m = wb.meta(gid)
                if not tdec.get("allowed"):
                    halted_by_auth = True
                    break
                tool_iid = tdec["invocationId"]

            if tc.get("parseError"):
                tool_out, receipt_sum, mutated = {"ok": False, "error": tc["parseError"]}, None, False
            else:
                inv_id = f"env-{step}-{idx}"
                tool_out, receipt_sum, mutated = env_tools.execute_tool(
                    name, args, candidate_dir=candidate_dir, state_dir=state_dir,
                    logs_dir=logs_dir, invocation_id=inv_id, route=route, goal_id=gid, attempt=step,
                )
                if receipt_sum is not None:
                    m.setdefault("receipts", {})[inv_id] = receipt_sum
                if mutated:
                    m["stateVersion"] = int(m.get("stateVersion", 0)) + 1
                    m["candidateDiff"] = env_context.candidate_diff(gdir, candidate_dir, base_manifest)
                if name == "spawn_helper":
                    env_gate.receipt_model_call(wb, m, tool_iid, route, {"usage": tool_out.get("usage")},
                                                kind="env_helper")
                    m = wb.meta(gid)

            _add_call(latest, step, name, args, tool_out, tc, candidate_dir, naive)
            step_rec["tools"].append({
                "name": name, "ok": bool(tool_out.get("ok")),
                "path": args.get("path"),
                "exitCode": tool_out.get("exitCode"),
            })
            wb.event(gid, "env_tool", step=step, tool=name, ok=bool(tool_out.get("ok")),
                     stateVersion=m.get("stateVersion", 0))
            evidence_progress.observe_call(prog, step, name, args, tool_out)
            evidence_progress.remember_excerpt(gdir, step, name, args, tool_out)

        m.setdefault("envSteps", []).append(step_rec)
        remaining = max_steps - step
        if not halted_by_auth and finish_args is None and remaining in (1, 2):
            latest["notices"].append(f"[环境预算提醒] 仅剩 {remaining} 步，请立刻写出/确认最终交付物并调用 finish。")
        mem["latest"] = latest
        write_json(gdir / "env-memory.json", mem)
        evidence_progress.note_candidate_revision(prog, evidence_progress.candidate_revision(candidate_dir), step)
        evidence_progress.update_working_state(gdir, step, latest.get("assistantText") or "", latest.get("observedCalls") or [],
                                               prog, m.get("acceptance"), prog.get("candidateRevision"))
        write_json(gdir / "evidence-progress.json", prog)
        wb.save(m)
        phase_state.touch_step(gdir, wb.session, step, int(m.get("stateVersion", 0)))
        if halted_by_auth:
            return wb.meta(gid)
        if phase_boundary_stop and finish_args is None:
            m = wb.meta(gid)
            m["status"], m["paused"] = "paused", True
            m["phaseBoundaryPause"] = {"atCheckpoint": phase_boundary_stop, "step": step, "session": wb.session}
            wb.save(m)
            wb.event(gid, "phase_boundary_pause", atCheckpoint=phase_boundary_stop, step=step)
            handoff.seal(wb, m, "phase-boundary-pause")
            return m
        if halted_by_auth:
            return wb.meta(gid)
        if finish_args is None:
            verdict = env_continuous.check_after_turn(wb, gid, route, step, max_steps, latest, mem)
            if verdict == "halted":
                return wb.meta(gid)
            if verdict == "stop_loss":
                aborted_reason = "acceptance_stop_loss"
                break
            stuck = evidence_progress.stuck(prog)
            if stuck["stop_loss"] and wb.meta(gid).get("acceptanceStatus") != "passed":
                m = wb.meta(gid)
                m["stopLoss"] = dict(stuck, at=int(time.time()), trigger="evidence_progress")
                m["evidenceProgress"] = evidence_progress.summary(prog)
                wb.save(m)
                wb.event(gid, "evidence_stop_loss", reason=stuck["reason"])
                aborted_reason = "evidence_stop_loss:" + stuck["reason"]
                break
        if finish_args is not None:
            verdict = env_commit.acceptance_on_finish(wb, gid, route, finish_args, step, max_steps, latest, mem)
            if verdict == "repair":
                finish_args = None
                continue
            if verdict == "halted":
                return wb.meta(gid)
            break
    else:
        if finish_args is None and aborted_reason is None:
            aborted_reason = f"max_steps_reached:{max_steps}"

    out = env_commit.final_gate(wb, gid, route, finish_args, aborted_reason)
    out["evidenceProgress"] = evidence_progress.summary(prog)
    out["stationMode"] = evidence_progress.station_mode(prog)
    if phase_state.load(gdir):
        phase_state.apply_verification(gdir, out.get("acceptance"), phase_state.candidate_hash(gdir / "candidate"))
        out["phaseCheckpoint"] = phase_state.public_view(gdir)
    wb.save(out)
    return out


def _add_call(latest: dict, step: int, name: str, args: dict, out: dict, tc: dict,
              candidate_dir: Path, naive: list[dict]) -> None:
    rendered = env_tools.compact_tool_result(out)
    latest.setdefault("observedCalls", []).append({"tool": name, "args": args, "out": out})
    latest["calls"].append({
        "tool": name,
        "argsBrief": env_context.args_brief(name, args),
        "result": rendered,
        "logEntry": {"step": step, "tool": name, "target": env_context.action_target(name, args),
                      "ok": bool(out.get("ok")), "exitCode": out.get("exitCode"),
                      "ref": env_context.result_ref(name, out),
                      "error": None if out.get("ok") else (out.get("error") or None)},
    })
    naive.append({"role": "tool", "tool_call_id": tc.get("id"),
                  "content": env_tools.compact_tool_result(env_context.full_naive_result(candidate_dir, out))})


def run_environment_goal(wb, gid: str, text: str, *, d_goal_id: str | None = None,
                         seed_files: dict[str, str] | None = None,
                         max_steps: int = DEFAULT_MAX_STEPS,
                         acceptance_requirements: list | None = None,
                         acceptance_files: dict | None = None,
                         max_repairs: int | None = None, phase_deliverables: list | None = None,
                         enable_phases: bool = False) -> dict:
    route, diag = resolve_route()
    if route is None:
        raise ValueError("environment 模式需要可用的模型线路: " + str(diag.get("reason")))
    gdir = wb.gdir(gid)
    base_manifest = env_state.init_candidate(gdir, gid, seed_files=seed_files)
    candidate_dir = gdir / "candidate"
    m = {
        "goalId": gid, "text": text, "generation": 1, "shape": "environment",
        "executionMode": "environment", "planner": "environment-first",
        "provenance": {"origin": origin_label(route), "route": route["id"], "model": route["model"],
                       "funding": route["funding"], "costKnown": route["costKnown"]},
        "proposal": {"participants": [{"id": "solver", "form": "single_model_environment"}], "units": []},
        "stationSpecs": [], "ui": {"shape": "environment", "emphasis": "deliverable"},
        "deliverable": "", "deliverables": [], "status": "running", "paused": False,
        "workMode": "deliverable", "contentRefs": [], "uiIntent": None, "uiIntentProvided": False,
        "modelCalls": [], "decisions": {}, "receipts": {}, "attempts": {},
        "kernelPlan": None, "kernelState": None, "stateVersion": 0, "committedStateVersion": None,
        "candidateDiff": env_state.compute_diff(base_manifest, candidate_dir), "commitGate": None,
        "envSteps": [], "envSeenRevisions": [], "envSummary": "", "maxSteps": max_steps,
        "acceptanceRequirements": list(acceptance_requirements or []), "acceptanceFiles": dict(acceptance_files or {}),
        "maxRepairs": env_gate.DEFAULT_MAX_REPAIRS if max_repairs is None else int(max_repairs),
        "acceptanceAttempts": [], "historyMode": env_context.HISTORY_MODE,
        "sessions": [{"session": wb.session, "event": "created", "at": int(time.time())}],
        "handoffs": [], "log": [], "createdAt": int(time.time()),
    }
    wb.save(m)
    wb.event(gid, "env_started", route=route["id"], model=route["model"], baseFiles=len(base_manifest))
    if d_goal_id:
        cfg = getattr(wb, "authority_config", None)
        if not cfg:
            raise ValueError("绑定 D 权威目标需要 goal_web 宿主")
        authority.bind(wb, gid, d_goal_id, cfg)
    (gdir / "env-messages.json").unlink(missing_ok=True)
    (gdir / "env-memory.json").unlink(missing_ok=True)
    import os
    env_dels = [x for x in os.environ.get("STAGE_F_PHASE_DELIVERABLES", "").split(",") if x.strip()]
    if enable_phases or phase_deliverables or os.environ.get("STAGE_F_PHASE_CHECKPOINT") == "1" or env_dels:
        phase_state.init(gdir, gid, wb.session, list(phase_deliverables or env_dels))
    _run_loop(wb, gid, route, None, max_steps=max_steps)
    return wb.view(gid)


def resume_environment_goal(wb, gid: str) -> dict:
    m = wb.meta(gid)
    if m.get("status") in ("completed", "blocked", "revoked_by_authority", "needs_reconcile"):
        return m
    route, diag = resolve_route()
    if route is None:
        raise ValueError("恢复 environment 目标需要可用的模型线路: " + str(diag.get("reason")))
    m["paused"], m["status"] = False, "running"
    m.pop("authorityBlock", None)
    wb.save(m)
    return _run_loop(wb, gid, route, _load_messages(wb.gdir(gid)), max_steps=int(m.get("maxSteps") or DEFAULT_MAX_STEPS))
