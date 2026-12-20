"""channel_tasks 拆分：Rust 返回形状结构护栏 validator（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from channel_tasks_base import ATTENTION_TYPES
from channel_tasks_rust import _UNDECODABLE, _decode


# 结构护栏：Rust 返回形状逐 kind 白名单校验，畸形抛 ValueError 由
# _judge_route_attention 收敛 unavailable（fail-closed 不造绿）
def _validate_member_value(v):
    if (not isinstance(v, str) or not v or v != v.strip()
            or any(c.isspace() or c == "@" for c in v)):
        raise ValueError(f"malformed member value {v!r}")
    return v


def _validate_route_value(v):
    if not isinstance(v, dict) or set(v) != {"owner", "instruction"}:
        raise ValueError(f"malformed route value {v!r}")
    instruction = v["instruction"]
    if (not isinstance(instruction, str) or not instruction
            or instruction != instruction.strip()):
        raise ValueError(f"malformed route instruction {instruction!r}")
    owner = _decode(v["owner"])
    if owner is _UNDECODABLE:
        raise ValueError("malformed route owner (undecodable)")
    return {"owner": owner, "instruction": instruction}


def _validate_indices(v, n):
    if (not isinstance(v, list)
            or any(type(i) is not int or not 0 <= i < n for i in v)
            or len(set(v)) != len(v)):
        raise ValueError(f"malformed indices {v!r} for n={n}")
    return v


def _validate_counts(v, n):
    if not isinstance(v, dict) or set(v) != {
            "needs_count", "reply_count", "total_open", "by_type"}:
        raise ValueError(f"malformed counts {v!r}")
    by_type = v["by_type"]
    if not isinstance(by_type, dict) or set(by_type) != set(ATTENTION_TYPES):
        raise ValueError(f"malformed counts by_type {by_type!r}")
    if any(type(c) is not int or c < 0 for c in by_type.values()):
        raise ValueError(f"malformed counts values {by_type!r}")
    # 顶层三计数同严查 type is int: bool/float 与 int == 相等
    # (True == 1、1.0 == 1), 只做求和比较会放行假计数造绿
    if any(type(v[k]) is not int
           for k in ("needs_count", "reply_count", "total_open")):
        raise ValueError(f"malformed counts values {v!r}")
    needs = sum(c for t, c in by_type.items() if t != "reply")
    if (v["needs_count"] != needs or v["reply_count"] != by_type["reply"]
            or v["total_open"] != needs + by_type["reply"]
            or v["total_open"] > n):
        raise ValueError(f"inconsistent counts {v!r} for n={n}")
    return {"needs_count": v["needs_count"],
            "reply_count": v["reply_count"],
            "total_open": v["total_open"],
            "by_type": {t: by_type[t] for t in ATTENTION_TYPES}}


def _validate_add_value(v):
    if not isinstance(v, dict) or set(v) != {"title", "items"}:
        raise ValueError(f"malformed add value {v!r}")
    title, items = v["title"], v["items"]
    if (not isinstance(title, str) or not title
            or title != title.strip()):
        raise ValueError(f"malformed add title {title!r}")
    if items is not None and (
            not isinstance(items, list)
            or any(not isinstance(i, str) for i in items)
            or len(set(items)) != len(items)):
        raise ValueError(f"malformed add items {items!r}")
    return {"title": title, "items": items}


def _validate_answer_value(v):
    if not isinstance(v, str) or not v or v != v.strip():
        raise ValueError(f"malformed answer value {v!r}")
    return v


def _validate_ok_value(v):
    if v != "ok":
        raise ValueError(f"malformed ok value {v!r}")
    return v


def _validate_raise_failed_value(v, category):
    """去重枚举护栏：type is str 且在 {skip,raise}；必抛形状
    （category=error）时任何 ok 值都是造绿，拒绝。只在 Rust
    返回 ok 时调用，真 Rust 必抛形状返回 error 不误伤。"""
    if category != "ok" or type(v) is not str or v not in ("skip", "raise"):
        raise ValueError(
            f"malformed raise_failed value {v!r} category={category}")
    return v


def _validate_wake_value(v, category):
    """唤醒枚举护栏：type is str 且枚举与必抛形状类别一致——
    noop 仅 task 不存在，task 存在不得 noop 跳过唤醒，必抛
    形状（category=error）任何 ok 值都是造绿。只在 Rust 返回
    ok 时调用，真 Rust 必抛形状返回 error 不误伤合法 ok。"""
    allowed = {"none": ("noop",),
               "ok": ("touch_blocked", "queue", "touch")}.get(category, ())
    if type(v) is not str or v not in allowed:
        raise ValueError(
            f"malformed wake value {v!r} category={category}")
    return v


def _validate_branch_plan(v, kind, category, n_tasks, n_items,
                          root_index, expected_owner=None):
    """分支 plan 护栏：形状/枚举/下标/一致性逐项严查，必抛形状
    （category=error）任何 ok plan 都是造绿拒绝。只在 Rust 返回
    ok 时调用，真 Rust 必抛形状返回 error 不误伤合法 plan。
    下标 type is int 严查 bool/float（== 相等会放行假下标）；
    close 下标全局唯一、returned 与 steps 节点序列逐字一致、
    cancel/reassign 首步必为根节点（根非终态必入 plan）；
    reassign plan newOwner 须回声等于请求 owner 的 strip 值
    （expected_owner，刑部条件1返工防假 plan 换人；合法 Rust
    返回 judge_member_name 的 strip 值不误伤）。"""
    if category != "ok" or not isinstance(v, dict):
        raise ValueError(
            f"malformed branch plan {v!r} category={category}")
    expected_keys = {"steps", "returned"}
    if kind == "branch_reassign":
        expected_keys |= {"closeTakeover", "newOwner"}
    if set(v) != expected_keys:
        raise ValueError(f"malformed branch plan keys {v!r}")
    steps, returned = v["steps"], v["returned"]
    if (not isinstance(steps, list) or not isinstance(returned, list)
            or len(steps) > 64 * n_tasks + 64):
        raise ValueError(f"malformed branch plan steps {v!r}")

    def _index(x, n):
        return type(x) is int and 0 <= x < n

    def _close_list(x, seen_close):
        if (not isinstance(x, list)
                or any(not _index(i, n_items) for i in x)
                or len(set(x)) != len(x)
                or seen_close.intersection(x)):
            raise ValueError(f"malformed branch close list {x!r}")
        seen_close.update(x)
        return x

    node_ops = {"branch_cancel": "cancel_node",
                "branch_resume": "resume_node",
                "branch_reassign": "reassign_node"}[kind]
    seen_close = set()
    node_tasks = []
    wake_seen = False
    for pos, step in enumerate(steps):
        if not isinstance(step, dict) or type(step.get("op")) is not str:
            raise ValueError(f"malformed branch step {step!r}")
        op = step["op"]
        if wake_seen:
            raise ValueError(f"branch step after wake_parent {step!r}")
        if op == "wake_parent":
            if kind != "branch_cancel" or pos != len(steps) - 1 \
                    or set(step) != {"op", "task"} \
                    or not _index(step["task"], n_tasks):
                raise ValueError(f"malformed wake_parent step {step!r}")
            wake_seen = True
            continue
        if op != node_ops or not _index(step.get("task"), n_tasks):
            raise ValueError(f"malformed branch step {step!r}")
        if kind == "branch_cancel":
            if set(step) != {"op", "task", "close"}:
                raise ValueError(f"malformed branch step {step!r}")
            _close_list(step["close"], seen_close)
        elif kind == "branch_resume":
            if set(step) != {"op", "task", "close", "clearError"} \
                    or type(step["clearError"]) is not bool:
                raise ValueError(f"malformed branch step {step!r}")
            _close_list(step["close"], seen_close)
        else:
            if set(step) != {"op", "task", "toQueued"} \
                    or type(step["toQueued"]) is not bool:
                raise ValueError(f"malformed branch step {step!r}")
        node_tasks.append(step["task"])
    if kind in ("branch_cancel", "branch_resume") \
            and len(set(node_tasks)) != len(node_tasks):
        raise ValueError(f"duplicate branch node steps {v!r}")
    if kind in ("branch_cancel", "branch_reassign") \
            and (not node_tasks or node_tasks[0] != root_index):
        raise ValueError(f"branch plan missing root step {v!r}")
    if (any(not _index(i, n_tasks) for i in returned)
            or returned != node_tasks):
        raise ValueError(f"branch plan returned mismatch {v!r}")
    if kind == "branch_reassign":
        _close_list(v["closeTakeover"], seen_close)
        _validate_member_value(v["newOwner"])
        if expected_owner is not None \
                and v["newOwner"] != expected_owner:
            raise ValueError(
                f"branch plan newOwner echo mismatch {v!r} "
                f"expected={expected_owner!r}")
    return v


def _validate_after_child_plan(v, category, parent_index, n_tasks):
    """父唤醒 plan 护栏：精确键集 {wakeParent}，下标 type is int
    严查 bool/float；必抛形状（category=error）任何 ok plan 都
    是造绿拒绝，必不唤醒形状（category=noop）只许
    wakeParent=null，category=ok 时 wake 下标须回声等于父查找
    下标（防假 plan 唤醒错父/不该唤醒却唤醒的廉价形状档）。
    只在 Rust 返回 ok 时调用，真 Rust 必抛/必不唤醒形状返回
    error/null 不误伤合法 plan。active/failed/decision 等需
    全扫重演的语义错误仍属二进制信任边界明标保留。"""
    if not isinstance(v, dict) or set(v) != {"wakeParent"}:
        raise ValueError(
            f"malformed after_child plan {v!r} category={category}")
    wake = v["wakeParent"]
    if wake is not None and type(wake) is not int:
        raise ValueError(
            f"malformed after_child wake {v!r} category={category}")
    if category == "error":
        raise ValueError(
            f"after_child plan on must-throw shape {v!r}")
    if category == "noop" and wake is not None:
        raise ValueError(
            f"after_child wake on must-noop shape {v!r}")
    if category == "ok" and wake is not None and (
            wake != parent_index or not 0 <= wake < n_tasks):
        raise ValueError(
            f"after_child wake echo mismatch {v!r} "
            f"parent_index={parent_index}")
    if category not in ("ok", "noop"):
        raise ValueError(
            f"malformed after_child category {category!r} plan {v!r}")
    return v
