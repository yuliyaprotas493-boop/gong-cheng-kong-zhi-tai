"""channel_tasks 拆分：branch/after_child Rust 事实提取（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

from channel_tasks_base import TERMINAL_STATES, _check_member_name_python
from channel_tasks_route_cases import (
    _attention_values, _child_fact, _entries_must_throw, _field_r,
    _item_fact, _task_values, _value_field_r,
)
from channel_tasks_rust import _capture, _field, _value_field


def _branch_task_fact(task, identity):
    is_dict = isinstance(task, dict)
    return {"isDict": is_dict,
            "typeName": type(task).__name__,
            "identity": identity,
            "id": _field(task, "id"),
            "parent": _field(task, "parent"),
            "state": _field(task, "state"),
            # goal 守卫只传是否非空事实，不传合同正文（stdin 无 secret）
            "goalContractNotNone": bool(
                is_dict and task.get("goalContract") is not None),
            "goalStepNotNone": bool(
                is_dict and task.get("goalStep") is not None)}


def _branch_case(store, kind, task_id, root, new_owner=None):
    """分支 plan 判定事实 + 护栏类别 + apply 下标表（加速Rust9）。

    只提取事实：任务 id/parent/state、goal 是否非空（不传合同
    正文）、attention 条目字段（branch 判定不用的 items 选项
    文本与 created_at 置 absent 事实不传 stdin，数据最小化）、
    同对象 identity（别名模拟）、容器/channel/父查找与
    truthiness 首错捕获；instruction/title/body 等正文不传
    stdin。Rust 按原短路顺序模拟判定，提取不提前抛语义异常。
    类别 error=必抛形状（根非 dict/缺 state/state 不可哈希/
    根终态（三 op 通用，刑部条件1返工补廉价必抛）、容器错、
    任务非 dict/缺 parent、根缺 id、条目非 dict/缺 task_id，
    及各 op 专属必抛形状，含 reassign 非成员），任何 ok plan
    即造绿拒绝；类别只覆盖必抛形状、非全部语义错误，goal/
    blocked 等需分支重演的语义错误与其余短路相关形状仍属
    二进制信任边界明标保留（同 Rust8 口径）。"""
    task_values, tasks_error = _task_values(store)
    item_values, container_error = _attention_values(store)
    task_ids = {}
    task_facts = []
    for value in task_values:
        task_ids.setdefault(id(value), len(task_ids))
        task_facts.append(_branch_task_fact(value, task_ids[id(value)]))
    root_identity = task_ids.setdefault(id(root), len(task_ids))
    root_index = next((i for i, v in enumerate(task_values)
                       if v is root), -1)
    item_ids = {}
    item_facts = []
    absent = {"present": False, "value": None, "text": None,
              "textError": None}
    for value in item_values:
        item_ids.setdefault(id(value), len(item_ids))
        fact = _item_fact(value)
        # branch judge 不用 items/created_at: 置 absent 不传 stdin
        # (刑部条件2返工, 数据最小化; Rust parse 兼容 absent)
        fact["items"] = dict(absent)
        fact["created_at"] = dict(absent)
        fact["identity"] = item_ids[id(value)]
        item_facts.append(fact)
    case = {"kind": kind,
            "taskId": _value_field(task_id),
            "root": _branch_task_fact(root, root_identity),
            "rootIndex": root_index,
            "tasksError": tasks_error,
            "tasks": task_facts,
            "containerError": container_error,
            "items": item_facts}
    category = "ok"
    if (not isinstance(root, dict) or "state" not in root
            or "id" not in root
            or tasks_error is not None or container_error is not None
            or any(not isinstance(v, dict) or "parent" not in v
                   for v in task_values)
            or _entries_must_throw(item_values)):
        category = "error"
    if isinstance(root, dict) and "state" in root:
        try:
            # 终态根三 op 必抛 InvalidTransitionError (廉价必抛,
            # 刑部条件1返工); state 可哈希才入终态集, 不可哈希
            # 走下方原口径 (set 在 frozenset 成员判定特殊路径)
            if root["state"] in TERMINAL_STATES:
                category = "error"
        except TypeError:
            if not isinstance(root["state"], set):
                category = "error"
    if kind == "branch_cancel":
        lookup = {"status": "skipped", "error": None, "index": None,
                  "truthyError": None, "parentTruthy": None}
        if isinstance(root, dict) and "parent" in root:
            parent_id = root["parent"]
            try:
                truthy = bool(parent_id)
            except Exception as exc:
                lookup["truthyError"] = _capture(exc)
                category = "error"
            else:
                lookup["parentTruthy"] = truthy
                if truthy:
                    try:
                        parent = store._data["tasks"].get(parent_id)
                    except Exception as exc:
                        lookup["status"] = "error"
                        lookup["error"] = _capture(exc)
                        category = "error"
                    else:
                        if parent is None:
                            lookup["status"] = "none"
                        else:
                            lookup["status"] = "ok"
                            lookup["index"] = next(
                                (i for i, v in enumerate(task_values)
                                 if v is parent), -1)
        case["parentLookup"] = lookup
    elif kind == "branch_reassign":
        channel, channel_error = {}, None
        if isinstance(root, dict) and "channel_id" in root:
            try:
                channel = store._channel_ref(root["channel_id"])
            except Exception as exc:
                channel, channel_error = {}, _capture(exc)
        case["newOwner"] = _value_field_r(new_owner)
        case["rootChannelId"] = _field_r(root, "channel_id")
        case["channelError"] = channel_error
        case["channelIsDict"] = isinstance(channel, dict)
        case["channelTypeName"] = type(channel).__name__
        case["members"] = _field(channel, "members")
        stripped_owner = None
        try:
            stripped_owner = _check_member_name_python(new_owner)
        except Exception:
            category = "error"
        if (not isinstance(root, dict) or "channel_id" not in root
                or channel_error is not None
                or not isinstance(channel, dict)
                or "members" not in channel):
            category = "error"
        elif stripped_owner is not None:
            # 非成员必抛 (廉价必抛, 刑部条件1返工): 与 oracle
            # _require_member_python 同语义复刻包含判定 (members
            # 为 str 子串/dict 键/list 元素均同口径, 不误伤合法
            # plan); goal 先抛仍是 error, validator 只在 ok 时
            # 调用。包含判定抛错 (members 非容器等) 同必抛。
            try:
                if stripped_owner not in channel["members"]:
                    category = "error"
            except Exception:
                category = "error"
    return case, category, task_values, item_values, root_index


def _after_child_case(store, child):
    """父唤醒 plan 判定事实 + 护栏类别 + apply 下标表（加速Rust10）。

    只提取事实：child parent、父查找与 truthiness 首错捕获、
    任务 parent/state、attention 条目 task_id/state/type
    （title/body/items/created_at/id 置 absent 不传 stdin，数据
    最小化）；instruction 等正文不传。Rust 按原短路顺序模拟
    active/siblings/failed/decision，提取不提前抛语义异常。
    类别 error=必抛形状（child 非 dict/缺 parent、truthiness/
    查找错、父非 dict/缺 state，及父 waiting 时 active 全扫必
    抛形状：任务容器错、条目非 dict/缺 parent、同父条目缺
    state 或 state 不可哈希非 set），任何 ok plan 即造绿拒绝；
    类别 noop=必不唤醒形状（parent_id 为假、父不存在、父 state
    非 waiting），只许 wakeParent=null；类别 ok 时 wake 下标
    须回声等于父查找下标（validator 守，防假 plan 唤醒错父）。
    类别只覆盖必抛/必不唤醒形状、非全部语义错误，active/
    failed/decision 等需全扫重演的语义错误（假唤醒/假不唤醒）
    仍属二进制信任边界明标保留（同 Rust8/9 口径）。"""
    task_values, tasks_error = _task_values(store)
    item_values, container_error = _attention_values(store)
    absent = {"present": False, "value": None, "text": None,
              "textError": None}
    lookup = {"status": "skipped", "error": None, "index": None,
              "isDict": False, "typeName": "NoneType",
              "id": dict(absent), "state": dict(absent)}
    truthy_error = None
    parent_truthy = None
    parent = None
    parent_id = None
    category = "error"
    if isinstance(child, dict) and "parent" in child:
        parent_id = child["parent"]
        try:
            truthy = bool(parent_id)
        except Exception as exc:
            truthy = False
            truthy_error = _capture(exc)
        else:
            parent_truthy = truthy
            if not truthy:
                category = "noop"
            else:
                try:
                    parent = store._data["tasks"].get(parent_id)
                except Exception as exc:
                    lookup = {**lookup, "status": "error",
                              "error": _capture(exc)}
                else:
                    if parent is None:
                        lookup = {**lookup, "status": "none"}
                        category = "noop"
                    else:
                        lookup = {
                            "status": "ok", "error": None,
                            "index": next(
                                (i for i, v in enumerate(task_values)
                                 if v is parent), -1),
                            "isDict": isinstance(parent, dict),
                            "typeName": type(parent).__name__,
                            "id": _field(parent, "id"),
                            "state": _field(parent, "state")}
                        category = "found"
    if category == "found":
        if not isinstance(parent, dict) or "state" not in parent:
            category = "error"
        else:
            try:
                waiting = parent["state"] == "waiting"
            except Exception:
                waiting = None
            if waiting is None:
                category = "error"
            elif not waiting:
                category = "noop"
            elif tasks_error is not None or any(
                    not isinstance(v, dict) or "parent" not in v
                    for v in task_values):
                category = "error"
            else:
                # active 全扫必抛形状: 同父条目 state 访问与
                # in ACTIVE_STATES 成员判定 (set 特殊路径不抛)
                category = "ok"
                try:
                    for value in task_values:
                        if value["parent"] == parent_id:
                            if "state" not in value:
                                category = "error"
                                break
                            try:
                                hash(value["state"])
                            except TypeError:
                                if not isinstance(value["state"],
                                                  set):
                                    category = "error"
                                    break
                except Exception:
                    category = "error"
    # Rust checks the parent before touching either collection. For a
    # non-waiting parent neither collection can affect its verdict. For a
    # waiting parent, project only unambiguous JSON relations. Keep all
    # malformed or exotic shapes on the original error-preserving path.
    if category == "noop":
        item_values = []
    elif (category == "ok" and type(parent_id) is str
            and all(type(v) is dict and (v["parent"] is None or type(v["parent"]) is str)
                    for v in task_values)):
        task_values = [v for v in task_values if v is parent or v["parent"] == parent_id]
        lookup["index"] = next((i for i, v in enumerate(task_values) if v is parent), -1)
    item_facts = []
    for value in item_values:
        fact = _item_fact(value)
        # decision 判定不用 items/created_at/id: 置 absent 不传
        # stdin (数据最小化; Rust parse 兼容 absent)
        fact["items"] = dict(absent)
        fact["created_at"] = dict(absent)
        fact["id"] = dict(absent)
        item_facts.append(fact)
    case = {"kind": "after_child_terminal",
            "childIsDict": isinstance(child, dict),
            "childTypeName": type(child).__name__,
            "childParent": _field(child, "parent"),
            "parentTruthyError": truthy_error,
            "parentTruthy": parent_truthy,
            "lookup": lookup,
            "tasksError": tasks_error,
            "tasks": [] if category == "noop" else [_child_fact(v) for v in task_values],
            "containerError": container_error,
            "items": item_facts}
    parent_index = lookup["index"] if lookup["status"] == "ok" else -1
    return case, category, task_values, parent_index
