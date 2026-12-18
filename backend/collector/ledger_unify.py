#!/usr/bin/env python3
"""ledger_unify.py — 双账本统一口径（工部 2026-12-18）。

问题：派活有两套账本各说各话——
  任务账本 backend/channels/channel_tasks.py：task.id / owner / state
    (queued/running/waiting/paused/failed/completed/cancelled)
  记分账本 backend/collector/score_ledger.py：回执 task_id / seat|who / result
    (done/partial/failed/rejected)
同一件活在两本账里对不上：任务完成了没回执、回执报完成任务还挂着、
署名 seat 与 owner 不是一个字段，奖惩榜只能认记分那本。

统一口径（唯一权威，本模块是唯一定义处）：
  账本键 ledgerKey = "<task_id>|<seat>"，两本账都按此键对齐。
  署名统一 seat：任务账本 owner 即 seat，回执 who 缺省取 seat。
  状态映射 TASK_STATE_TO_RESULT / RESULT_TO_TASK_STATES 见下，
  对不上的条目打 flag 明标，不静默吞、不编造。
对账 reconcile(entries, tasks)：
  - 回执 task_id 在任务账本查无此任务 → flag task_not_in_ledger
    （任务账本文件不存在时整体标 ledger_unavailable，不逐条误报）
  - 回执 result 与任务 state 映射冲突 → flag state_mismatch
  - 任务已终态(completed/failed/cancelled)却无回执 → unreconciledTasks 明列
"""
import json
import os
from pathlib import Path

# 任务账本 state → 记分 result（终态才有对应 result，非终态为 None=还没到记分时）
TASK_STATE_TO_RESULT = {
    "completed": "done",
    "failed": "failed",
    "cancelled": "failed",
    "queued": None,
    "running": None,
    "waiting": None,
    "paused": None,
}
# 记分 result → 可接受的任务 state 集合
RESULT_TO_TASK_STATES = {
    "done": {"completed"},
    "partial": {"running", "waiting", "paused", "completed"},
    "failed": {"failed", "cancelled"},
    "rejected": {"running", "waiting", "paused", "failed"},
}
TERMINAL_STATES = {"completed", "failed", "cancelled"}


def ledger_key(task_id, seat):
    return f"{str(task_id or '').strip()}|{str(seat or '').strip()}"


def default_task_ledger_path():
    """任务账本落盘位置：env CHANNEL_TASKS_DB 优先（与 channel_tasks.py 同口径）。"""
    env = os.environ.get("CHANNEL_TASKS_DB")
    return Path(env) if env else None


def load_tasks(path):
    """读任务账本 → ({task_id: task}, 错误说明)。文件不存在/坏了返回 (None, why)。"""
    if path is None:
        return None, "未配置 CHANNEL_TASKS_DB，任务账本位置未知"
    p = Path(path)
    if not p.is_file():
        return None, f"任务账本不存在：{p}"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"任务账本读不了：{e}"
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, dict):
        return None, "任务账本形状不对：缺 tasks 对象"
    return tasks, ""


def reconcile(entries, tasks):
    """entries 原地补统一字段并对账；返回对账摘要 dict。

    每条 entry 补：ledgerKey、taskState（任务账本 state，查不到为 ""）、
    owner（任务账本 owner，查不到回退 seat）。
    tasks 为 None（账本不可用）时只补键并标 ledger_unavailable，不逐条误报。
    """
    summary = {"taskLedgerAvailable": tasks is not None,
               "matched": 0, "taskNotInLedger": 0, "stateMismatch": 0,
               "unreconciledTasks": []}
    receipt_task_ids = set()
    for e in entries:
        e["ledgerKey"] = ledger_key(e.get("task_id"), e.get("seat") or e.get("who"))
        e.setdefault("taskState", "")
        e.setdefault("owner", e.get("seat") or e.get("who") or "")
        if e.get("task_id"):
            receipt_task_ids.add(str(e["task_id"]))
        if tasks is None:
            if "ledger_unavailable" not in e["flags"]:
                e["flags"].append("ledger_unavailable")
            continue
        task = tasks.get(str(e.get("task_id") or ""))
        if task is None:
            # gate_violation 的 task_id 是任务书路径，不是任务账本 id，不算对不上
            if e.get("kind") == "receipt":
                e["flags"].append("task_not_in_ledger")
                summary["taskNotInLedger"] += 1
            continue
        summary["matched"] += 1
        e["taskState"] = str(task.get("state") or "")
        e["owner"] = str(task.get("owner") or e["owner"])
        result = e.get("result") or ""
        acceptable = RESULT_TO_TASK_STATES.get(result)
        if acceptable is not None and e["taskState"] not in acceptable:
            e["flags"].append("state_mismatch")
            summary["stateMismatch"] += 1
    if tasks is not None:
        for tid, task in sorted(tasks.items()):
            if task.get("state") in TERMINAL_STATES and tid not in receipt_task_ids:
                summary["unreconciledTasks"].append({
                    "task_id": tid, "owner": str(task.get("owner") or ""),
                    "state": str(task.get("state") or ""),
                    "ledgerKey": ledger_key(tid, task.get("owner")),
                    "why": "任务已终态但无回执，未记分",
                })
    summary["unreconciledCount"] = len(summary["unreconciledTasks"])
    return summary
