"""channel_tasks 拆分：route/attention Rust 事实提取（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import os

from channel_tasks_base import _check_member_name_python
from channel_tasks_judge import _judge_route_attention
from channel_tasks_rust import _capture, _encode, _field, _value_field
from channel_tasks_validators import _validate_member_value




# ----------------------------------------------------------------------
# route/attention Rust 单判定薄壳（加速Rust7/8/9，工部施工；GLM 周
# 额度耗尽明标降级不调用）判定唯一来源 console-core
# route-attention-check；本段只提取事实：字段 enc/text/repr、条目
# 字段、items 转换与 task/channel 查找结果（含首错捕获，Rust 按
# 原短路顺序抛）。加速Rust8 增 raise_failed（去重 skip/raise）/
# wake_after_attention（选路 noop/touch_blocked/queue/touch）两
# kind：事实含 task/item 字段、task 查找与 truthiness 首错捕获、
# children parent/state。加速Rust9 增 branch_cancel/branch_resume/
# branch_reassign 三 kind（分支全量 plan：任务 id/parent/state、
# goal 是否非空、条目字段、identity、容器/channel/父查找首错
# 捕获，正文不传 stdin；判定异常零变更、apply 按原顺序执行）。
# 加速Rust10 增 after_child_terminal kind（父唤醒全量 plan：
# child parent、父查找/truthiness 首错捕获、任务 parent/state、
# 条目 task_id/state/type，title/body/items/created_at/id 不传
# stdin；wake 下标回声等于父查找下标，必抛/必不唤醒类别护栏，
# active/failed/decision 语义错误属二进制信任边界）。
# 结构护栏逐 kind 校验 Rust 返回形状
# （空集合/非法枚举/求和不一致/下标越界重复/枚举与必抛形状
# 类别不一致一律 fail-closed 不造绿；类别只覆盖必抛形状、
# 非全部语义错误，缺 type/state 等短路相关形状属二进制信任
# 边界，validator 只在 Rust 返回 ok 时调用不误伤合法 ok）。
# 编码残余同 channel-task 段；
# 生产 JSON 域。
# ----------------------------------------------------------------------
def _route_attention_disabled():
    """回滚开关动态读 env；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("ROUTE_ATTENTION_RUST_CHECK", "").strip() == "0"


def _value_field_r(value):
    """字段事实 + repr 事实（异常捕获，Rust 按需抛出）。"""
    fact = _value_field(value)
    fact["repr"] = None
    fact["reprError"] = None
    try:
        fact["repr"] = repr(value)
    except Exception as exc:
        fact["reprError"] = _capture(exc)
    return fact


def _field_r(obj, name):
    if not isinstance(obj, dict) or name not in obj:
        return {"present": False, "value": None, "text": None,
                "textError": None, "repr": None, "reprError": None}
    return _value_field_r(obj[name])


def _route_case(channel, text):
    return {"kind": "route",
            "text": _value_field_r(text),
            "channelIsDict": isinstance(channel, dict),
            "channelTypeName": type(channel).__name__,
            "members": _field(channel, "members"),
            "channelId": _field_r(channel, "id"),
            "lead": _field(channel, "lead")}


def _require_member_case(store, channel_id, owner):
    channel_error = None
    try:
        channel = store._channel_ref(channel_id)
    except Exception as exc:
        channel, channel_error = {}, _capture(exc)
    return {"kind": "require_member",
            "name": _value_field_r(owner),
            "channelId": _value_field_r(channel_id),
            "channelError": channel_error,
            "channelIsDict": isinstance(channel, dict),
            "channelTypeName": type(channel).__name__,
            "members": _field(channel, "members")}


def _item_fact(item):
    return {"isDict": isinstance(item, dict),
            "typeName": type(item).__name__,
            "state": _field(item, "state"),
            "type": _field(item, "type"),
            "created_at": _field(item, "created_at"),
            "id": _field(item, "id"),
            "task_id": _field(item, "task_id"),
            "items": _field(item, "items")}


def _attention_values(store):
    """条目容器事实：.values() 首错捕获不提前抛（Rust 按序抛）。"""
    try:
        return list(store._data["attention"].values()), None
    except Exception as exc:
        return [], _capture(exc)


def _items_case(kind, values, container_error, **extra):
    case = {"kind": kind, "containerError": container_error,
            "items": [_item_fact(v) for v in values]}
    case.update(extra)
    return case


def _items_fact(items):
    """items 转换事实：truthy 与 [str(i) for i in items] 首错捕获。"""
    fact = {"present": items is not None, "truthy": None,
            "truthyError": None, "named": None, "error": None}
    try:
        fact["truthy"] = bool(items)
    except Exception as exc:
        fact["truthyError"] = _capture(exc)
    if items is not None:
        try:
            fact["named"] = [str(i) for i in items]
        except Exception as exc:
            fact["error"] = _capture(exc)
    return fact


def _add_attention_case(store, type_, title, task_id, items):
    task = {"truthyError": None, "lookup": "none", "error": None,
            "state": {"present": False, "value": None, "text": None,
                      "textError": None}}
    try:
        truthy = bool(task_id)
    except Exception as exc:
        task["truthyError"] = _capture(exc)
        truthy = False
    if truthy:
        try:
            found = store._task_ref(task_id)
            task["lookup"] = "ok"
            task["state"] = _field(found, "state")
        except Exception as exc:
            task["lookup"] = "error"
            task["error"] = _capture(exc)
    return {"kind": "add_attention",
            "type": _value_field_r(type_),
            "title": _value_field(title),
            "items": _items_fact(items),
            "task": task}


def _decide_case(item, attention_id, approved, item_ids):
    items_fact = _items_fact(item_ids)
    named_repr = (repr(items_fact["named"])
                  if items_fact["named"] is not None else None)
    parts_repr = parts_error = parts_len_error = None
    parts_elements = parts_len = None
    if isinstance(item, dict) and "items" in item:
        parts = item["items"]
        try:
            parts_repr = repr(parts)
        except Exception:
            parts_repr = None
        try:
            elements = list(parts)
            set(elements)
            parts_elements = [_encode(e) for e in elements]
        except Exception as exc:
            parts_error = _capture(exc)
        try:
            parts_len = len(parts)
        except Exception as exc:
            parts_len_error = _capture(exc)
    return {"kind": "decide", "item": _item_fact(item),
            "attentionId": _value_field(attention_id),
            "approved": _value_field(approved),
            "itemIds": items_fact, "namedRepr": named_repr,
            "partsRepr": parts_repr, "partsError": parts_error,
            "partsElements": parts_elements, "partsLen": parts_len,
            "partsLenError": parts_len_error}


def _task_values(store):
    """任务容器事实：.values() 首错捕获不提前抛（Rust 按序抛）。"""
    try:
        return list(store._data["tasks"].values()), None
    except Exception as exc:
        return [], _capture(exc)


def _child_fact(task):
    return {"isDict": isinstance(task, dict),
            "typeName": type(task).__name__,
            "parent": _field(task, "parent"),
            "state": _field(task, "state")}


def _entries_must_throw(values):
    """open 全扫必抛形状：逐条无条件访问 a["task_id"]，任一条目
    非 dict 或缺 task_id 判定必抛（与 type/state 短路无关）。"""
    return any(not isinstance(v, dict) or "task_id" not in v
               for v in values)


def _raise_failed_case(store, task):
    """去重判定事实 + 护栏类别（error=必抛形状，ok 值即造绿）。

    类别覆盖必抛形状：task 非 dict/缺 id、attention 容器错、
    条目非 dict/缺 task_id；不重演判定，缺 type/state 等短路
    相关形状属二进制信任边界（类别非全部语义错误）。"""
    values, container_error = _attention_values(store)
    category = ("ok" if isinstance(task, dict) and "id" in task
                and container_error is None
                and not _entries_must_throw(values) else "error")
    case = {"kind": "raise_failed",
            "taskIsDict": isinstance(task, dict),
            "taskTypeName": type(task).__name__,
            "taskId": _field(task, "id"),
            "containerError": container_error,
            "items": [_item_fact(v) for v in values]}
    return case, category


def _wake_case(store, item):
    """唤醒选路事实 + 查得 task + 护栏类别（error/none/ok）。

    查找与 truthiness 在提取期执行、首错捕获为事实，Rust 按原
    短路顺序抛出；item 缺 task_id/truthiness 抛错时 lookup 明标
    skipped（Rust 先抛前错，不查查找）。类别覆盖必抛形状：
    task 存在但非 dict/缺 id、attention 容器错、条目非 dict/
    缺 task_id → error（task 不存在先 noop，不查容器/条目，
    类别 none 不收紧）；不重演判定，缺 type/state、children
    等短路相关形状属二进制信任边界（类别非全部语义错误）。"""
    absent = {"present": False, "value": None, "text": None,
              "textError": None}
    lookup = {"status": "skipped", "error": None, "isDict": False,
              "typeName": "NoneType", "id": absent, "state": absent}
    truthy_error = None
    task = None
    category = "error"
    if isinstance(item, dict) and "task_id" in item:
        raw = item["task_id"]
        try:
            truthy = bool(raw)
        except Exception as exc:
            truthy = False
            truthy_error = _capture(exc)
        if truthy_error is None:
            try:
                task = store._data["tasks"].get(raw if truthy else "")
            except Exception as exc:
                lookup = {**lookup, "status": "error",
                          "error": _capture(exc)}
            else:
                if task is None:
                    lookup = {**lookup, "status": "none"}
                    category = "none"
                else:
                    lookup = {"status": "ok", "error": None,
                              "isDict": isinstance(task, dict),
                              "typeName": type(task).__name__,
                              "id": _field(task, "id"),
                              "state": _field(task, "state")}
                    # category 待容器/条目事实齐后按必抛形状定
                    category = "found"
    values, container_error = _attention_values(store)
    if category == "found":
        category = ("ok" if isinstance(task, dict) and "id" in task
                    and container_error is None
                    and not _entries_must_throw(values) else "error")
    children, children_error = _task_values(store)
    case = {"kind": "wake_after_attention",
            "itemIsDict": isinstance(item, dict),
            "itemTypeName": type(item).__name__,
            "itemTaskId": _field(item, "task_id"),
            "taskIdTruthyError": truthy_error,
            "lookup": lookup,
            "containerError": container_error,
            "items": [_item_fact(v) for v in values],
            "childrenContainerError": children_error,
            "children": [_child_fact(v) for v in children]}
    return case, task, category


def _check_member_name(name) -> str:
    """Rust 单判定（route-attention-check member_name）。"""
    if _route_attention_disabled():
        return _check_member_name_python(name)
    return _judge_route_attention(
        lambda: {"kind": "member_name", "name": _value_field_r(name)},
        _validate_member_value)
