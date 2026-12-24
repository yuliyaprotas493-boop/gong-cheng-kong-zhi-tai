"""Stage E Round 9 · 有效收敛与有效纠错的进展跟踪（Progress Tracking，领域无关）。

只依据两个通用信号：候选内容哈希是否变化（本轮是否真正改动了成果）与最近一次验收结论。
- 有效收敛：最近一次验收 overallStatus=passed 且候选哈希未变时，允许至多一次只读复核轮；
  若在同一已验证哈希上再次出现未改动成果的轮次，则收敛：最终版本复验 + D 提交授权门 → 提交，
  记录 converged_after_verified_pass=True。模型一旦改动文件，计数清零并照常重新验收。
- 有效纠错：验收 failed 后，若一轮未改动任何成果或重复完全相同的工具调用，第一次给出领域无关的策略调整提示；
  连续 2 次无改动轮，或同一工具+参数在失败后累计出现 3 次，则诚实提前止损
  （blocked，stop_loss_reason=no_progress_after_failure_feedback），保留候选文件与全部失败证据。
不使用固定步号，不针对任何具体任务。
"""
from __future__ import annotations

import hashlib
import json
import time

from . import env_continuous, env_gate

POST_PASS_REVIEW_TURNS = 1
FAILED_NO_EDIT_LIMIT = 2
IDENTICAL_CALL_LIMIT = 3

PASS_BANNER = ("[贯穿式真实验收 overallStatus=passed] 当前候选状态已通过全部宿主定义要求与目标要求。"
               "除非你确实打算改进或修改交付物，请立即调用 finish(summary, deliverables) 结束，"
               "不要重复只读检查。允许至多一次简短复核；若在同一已验证的候选内容上再次只读/不改动，"
               "系统将在最终版本复验与 D 提交授权通过后收敛提交。此后若修改任何文件，会重新验收最终版本。")


def call_signature(name: str, args) -> str:
    try:
        blob = json.dumps(args if isinstance(args, dict) else {}, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        blob = str(args)
    return hashlib.sha256(f"{name}\0{blob}".encode()).hexdigest()[:16]


def latest_status(m: dict) -> str | None:
    if not m.get("acceptanceAttempts"):
        return None
    return (m.get("acceptance") or {}).get("overallStatus")


def _failing_ids(m: dict) -> str:
    ids = [str(r.get("id")) for r in (m.get("acceptance") or {}).get("requirements") or []
           if r.get("status") != "passed"]
    return ", ".join(ids) if ids else "unknown"


def observe_turn(wb, gid: str, step: int, hash_before: str, signatures: list[str]) -> tuple[str, str | None]:
    """每轮工具执行与贯穿式验收之后调用。返回 (continue | converge | stop_loss, notice)。"""
    m = wb.meta(gid)
    h = env_continuous.candidate_content_hash(wb.gdir(gid) / "candidate")
    mutated = h != hash_before
    status = latest_status(m)
    prog = m.setdefault("progress", {"postPassNoopTurns": 0, "failedNoEditTurns": 0, "failedSignatures": {},
                                     "failedAnchorHash": None, "nudges": 0})
    verified = status == "passed" and h == m.get("lastAcceptanceHash")

    if verified and not mutated:
        prog["postPassNoopTurns"] = int(prog.get("postPassNoopTurns", 0)) + 1
    else:
        prog["postPassNoopTurns"] = 0

    notice = None
    if status == "failed" and h == m.get("lastAcceptanceHash"):
        if prog.get("failedAnchorHash") != h:
            prog.update(failedAnchorHash=h, failedNoEditTurns=0, failedSignatures={})
        counts = prog.setdefault("failedSignatures", {})
        repeated = False
        for s in signatures:
            counts[s] = int(counts.get(s, 0)) + 1
            if counts[s] >= 2:
                repeated = True
        if not mutated or repeated:
            prog["failedNoEditTurns"] = int(prog.get("failedNoEditTurns", 0)) + 1
        else:
            prog["failedNoEditTurns"] = 0
        max_same = max(counts.values()) if counts else 0
        if prog["failedNoEditTurns"] >= FAILED_NO_EDIT_LIMIT or max_same >= IDENTICAL_CALL_LIMIT:
            m["stopLoss"] = {"stop_loss": True, "reason": "no_progress_after_failure_feedback",
                             "stop_loss_reason": "no_progress_after_failure_feedback", "at": int(time.time()),
                             "trigger": "progress_tracking", "failedNoEditTurns": prog["failedNoEditTurns"],
                             "maxIdenticalCallCount": max_same, "failingRequirements": _failing_ids(m)}
            m["stop_loss_reason"] = "no_progress_after_failure_feedback"
            wb.save(m)
            wb.event(gid, "acceptance_stop_loss", reason="no_progress_after_failure_feedback",
                     trigger="progress_tracking", step=step)
            env_gate.save_evidence(wb, m)
            return "stop_loss", None
        if prog["failedNoEditTurns"] >= 1 and not mutated:
            prog["nudges"] = int(prog.get("nudges", 0)) + 1
            notice = (f"[有效纠错提示] 上一轮在验收仍未通过（未通过项：{_failing_ids(m)}）的情况下没有修改任何交付物。"
                      "请现在针对未通过项对交付物做出具体修改，或在确实无法解决时停止；"
                      "若继续只读或重复相同操作而不改动成果，系统将诚实止损并保留失败证据。")
            wb.event(gid, "no_progress_nudge", step=step)
    elif mutated or status != "failed":
        prog.update(failedNoEditTurns=0, failedSignatures={}, failedAnchorHash=None)

    if verified and prog["postPassNoopTurns"] > POST_PASS_REVIEW_TURNS:
        wb.save(m)
        return "converge", None
    wb.save(m)
    return "continue", notice


def converge(wb, gid: str, route: dict) -> tuple[dict | None, str | None]:
    """通过后收敛：对最终版本强制复验，再交给 final_gate 走 D 提交授权门与确定性提交门。
    返回 (finish_args, aborted_reason)。"""
    m = wb.meta(gid)
    acc, denied = env_gate.evaluate(wb, m, route, None)
    m = wb.meta(gid)
    if denied is not None:
        return None, "authority_denied_before_convergence"
    h = env_continuous.candidate_content_hash(wb.gdir(gid) / "candidate")
    env_continuous._record(wb, m, acc, len(m.get("envSteps") or []), h, "convergence_final_recheck")
    m = wb.meta(gid)
    m["converged_after_verified_pass"] = acc["overallStatus"] == "passed"
    m["convergence"] = {"at": int(time.time()), "candidateHash": h, "finalRecheck": acc["overallStatus"],
                        "postPassNoopTurns": (m.get("progress") or {}).get("postPassNoopTurns")}
    wb.save(m)
    wb.event(gid, "converged_after_verified_pass", finalRecheck=acc["overallStatus"])
    if acc["overallStatus"] != "passed":
        return None, "convergence_final_recheck_" + str(acc["overallStatus"])
    names = env_continuous.required_deliverables(env_gate.requirements_for(m))
    return {"summary": "候选成果已通过完整验收；在一次复核后候选内容未再变化，系统收敛提交最终版本。",
            "deliverables": names}, None
