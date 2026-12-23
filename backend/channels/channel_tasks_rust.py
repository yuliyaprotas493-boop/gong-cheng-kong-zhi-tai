"""channel_tasks 拆分：Rust channel-task-check 事实提取与保类型编码（原样切片）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent))

import math
import os
from pathlib import Path

from channel_tasks_base import (
    TERMINAL_STATES, UNDISMISSABLE_TYPES, BlockedError, ChannelTaskError,
    InvalidTransitionError, NotFoundError, PartialApprovalError,
    RevisionConflictError, StoreCorruptError, ValidationError,
)


# ----------------------------------------------------------------------
# Rust 单判定薄壳（加速Rust6，工部施工；GLM 额度耗尽明标降级不调用）
# 判定唯一来源 console-core channel-task-check；本段只提取事实：
# 任务字段（present/value 保类型 enc/text=str(value)）、祖先链节点、
# decision/unsettled 扫描结果。扫描首错按原类型/文案捕获为事实，
# Rust 按原短路顺序决定何时抛出，提取不提前抛、不漏报。编码残余
# 同前批：__other_type 值不保真、子类与基类不可区分、孤立代理不可
# 往返、自定义 __eq__/__bool__/__str__ 副作用不复刻；生产 JSON 域。
# ----------------------------------------------------------------------
# LAST_RUST_ERROR 定义在 channel_tasks_judge（四个写入函数同模块，shim 动态转发）
_RUST_TIMEOUT_SEC = 2

_ERROR_TYPES = {
    "InvalidTransitionError": InvalidTransitionError,
    "BlockedError": BlockedError,
    "StoreCorruptError": StoreCorruptError,
    "NotFoundError": NotFoundError,
    "RevisionConflictError": RevisionConflictError,
    "ValidationError": ValidationError,
    "PartialApprovalError": PartialApprovalError,
    "ChannelTaskError": ChannelTaskError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "ValueError": ValueError,
    "AttributeError": AttributeError,
    "IndexError": IndexError,
    "RuntimeError": RuntimeError,
    "RecursionError": RecursionError,
    "ZeroDivisionError": ZeroDivisionError,
    "OverflowError": OverflowError,
    "LookupError": LookupError,
    "ArithmeticError": ArithmeticError,
    "NameError": NameError,
    "StopIteration": StopIteration,
    "Exception": Exception,
}


class _RustUnavailable(ChannelTaskError):
    """二进制缺失/超时/畸形：fail-closed 专用标记，不与语义异常混。"""


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("CHANNEL_TASK_RUST_CHECK", "").strip() == "0"


_DEFAULT_CORE = Path(__file__).resolve().parents[1] / "core-rust" / "target" / "release" / "console-core"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return _DEFAULT_CORE


def _int_repr(v):
    """int 十进制 repr；超 digit 上限时分块保真（同 goal_contract）。"""
    try:
        return str(v)
    except ValueError:
        n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000)
        chunks.append(rem)
    return sign + str(chunks.pop()) + "".join(
        f"{c:01000d}" for c in reversed(chunks))


def _encode(v):
    """保类型编码，与矩阵 enc 同口径（bool 不算 int）。"""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return {"__pnum": True, "kind": "int", "repr": _int_repr(v)}
    if isinstance(v, float):
        d = {"__pnum": True, "kind": "float", "repr": str(v)}
        if math.isfinite(v):
            d["value"] = v
        else:
            d["value"] = 0
            d["special"] = ("nan" if math.isnan(v)
                            else ("inf" if v > 0 else "-inf"))
        return d
    if isinstance(v, list):
        return [_encode(x) for x in v]
    if isinstance(v, tuple):
        return {"__tuple": [_encode(x) for x in v]}
    if isinstance(v, dict):
        return {"__dict": [[_encode(k), _encode(x)]
                           for k, x in v.items()]}
    return {"__other_type": type(v).__name__}


def _decode(v):
    """enc 还原 Python 值（KeyError 键用）；other_type 不可还原返回
    哨兵 _UNDECODABLE，调用方按残余口径处理。"""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, list):
        return [_decode(x) for x in v]
    if isinstance(v, dict):
        if v.get("__pnum") is True:
            if v.get("kind") == "int":
                return int(v["repr"])
            if v.get("special") == "nan":
                return float("nan")
            if v.get("special") == "inf":
                return float("inf")
            if v.get("special") == "-inf":
                return float("-inf")
            return float(v["value"])
        if "__tuple" in v:
            return tuple(_decode(x) for x in v["__tuple"])
        if "__dict" in v:
            return {_decode(k): _decode(x) for k, x in v["__dict"]}
    return _UNDECODABLE


class _Undecodable:
    pass


_UNDECODABLE = _Undecodable()


def _capture(exc):
    """异常捕获为事实：原类型/文案，KeyError 附键 enc。"""
    fact = {"errorType": type(exc).__name__, "error": str(exc),
            "errorKey": None, "hasErrorKey": False}
    if fact["errorType"] not in _ERROR_TYPES:
        fact = {"errorType": "RuntimeError",
                "error": f"{type(exc).__name__}: {exc}",
                "errorKey": None, "hasErrorKey": False}
    elif isinstance(exc, KeyError) and exc.args:
        try:
            fact["errorKey"] = _encode(exc.args[0])
            fact["hasErrorKey"] = True
        except (RecursionError, ValueError):
            # The error is still reportable even when its key cannot be encoded.
            return fact
    return fact


def _field(task, name):
    """字段事实：present/value enc/text=str(value)（异常捕获）。"""
    if not isinstance(task, dict) or name not in task:
        return {"present": False, "value": None, "text": None,
                "textError": None}
    return _value_field(task[name])


def _value_field(value):
    fact = {"present": True, "value": _encode(value),
            "text": None, "textError": None}
    try:
        fact["text"] = str(value)
    except Exception as exc:  # 自定义 __str__ 异常：Rust 按需抛出
        fact["textError"] = _capture(exc)
    return fact


def _transition_case(task, new_state):
    return {"kind": "transition",
            "isDict": isinstance(task, dict),
            "typeName": type(task).__name__,
            "id": _field(task, "id"),
            "state": _field(task, "state"),
            "newState": _value_field(new_state)}


def _revision_case(task, expected_revision):
    return {"kind": "revision",
            "isDict": isinstance(task, dict),
            "typeName": type(task).__name__,
            "id": _field(task, "id"),
            "revision": _field(task, "revision"),
            "expected": _value_field(expected_revision)}


def _decision_fact(store, tid):
    """decision_pending 扫描事实：先全扫 open 项（首错捕获），再
    any(type in UNDISMISSABLE) 短路，同原判定求值顺序。"""
    try:
        open_items = [a for a in store._data["attention"].values()
                      if a["task_id"] == tid and a["state"] == "open"]
    except Exception as exc:
        return {"status": "error", **_capture(exc)}
    for item in open_items:
        try:
            if item["type"] in UNDISMISSABLE_TYPES:
                return {"status": "ok", "value": True}
        except Exception as exc:
            return {"status": "error", **_capture(exc)}
    return {"status": "ok", "value": False}


def _ancestry_facts(store, task):
    """祖先链事实：逐节点 id/state/decision + 终局（end/cycle/
    missing/parent 缺失/不可哈希/捕获异常）。走链有界（seen 去重），
    提取不抛语义异常，Rust 按原顺序判定。"""
    if task is None:
        # 原判定 while node is not None：根为 None 直接放行
        return [], {"kind": "end"}
    nodes = []
    seen = set()
    node = task
    while True:
        if not isinstance(node, dict):
            nodes.append({"subscriptType": type(node).__name__,
                          "id": _field(node, "id"), "idUnhashable": None,
                          "state": _field(node, "state"),
                          "decision": {"status": "ok", "value": False}})
            return nodes, {"kind": "stop"}
        id_field = _field(node, "id")
        state_field = _field(node, "state")
        if "id" not in node:
            nodes.append({"subscriptType": None, "id": id_field,
                          "idUnhashable": None, "state": state_field,
                          "decision": {"status": "ok", "value": False}})
            return nodes, {"kind": "stop"}
        tid = node["id"]
        try:
            hash(tid)
        except TypeError:
            nodes.append({"subscriptType": None, "id": id_field,
                          "idUnhashable": type(tid).__name__,
                          "state": state_field,
                          "decision": {"status": "ok", "value": False}})
            return nodes, {"kind": "stop"}
        if tid in seen:
            return nodes, {"kind": "cycle"}
        seen.add(tid)
        nodes.append({"subscriptType": None, "id": id_field,
                      "idUnhashable": None, "state": state_field,
                      "decision": _decision_fact(store, tid)})
        if "parent" not in node:
            return nodes, {"kind": "key_error_parent"}
        parent = node["parent"]
        try:
            truthy = bool(parent)
        except Exception as exc:
            return nodes, {"kind": "error", **_capture(exc)}
        if not truthy:
            return nodes, {"kind": "end"}
        try:
            hash(parent)
        except TypeError:
            return nodes, {"kind": "unhashable_parent",
                           "type": type(parent).__name__}
        try:
            nxt = store._data["tasks"].get(parent)
        except Exception as exc:
            return nodes, {"kind": "error", **_capture(exc)}
        if nxt is None:
            return nodes, {"kind": "missing",
                           "parent": _value_field(parent)}
        node = nxt


def _ancestry_case(store, task):
    nodes, terminal = _ancestry_facts(store, task)
    return {"kind": "ancestry", "nodes": nodes, "terminal": terminal}


def _unsettled_fact(store, task_id):
    """unsettled 扫描事实：全扫（list comp 口径，首错捕获不提前抛）。"""
    found = False
    try:
        for item in store._data["tasks"].values():
            if (item["parent"] == task_id
                    and item["state"] not in TERMINAL_STATES):
                found = True
    except Exception as exc:
        return {"status": "error", **_capture(exc)}
    return {"status": "ok", "value": found}


def _dispatch_case(store, task, task_id, claimed):
    nodes, terminal = _ancestry_facts(store, task)
    is_dict = isinstance(task, dict)
    return {"kind": "dispatch_blocker",
            "isDict": is_dict,
            "typeName": type(task).__name__,
            "managedGoal": bool(is_dict and (
                task.get("goalContract") is not None
                or task.get("goalStep") is not None)),
            "managedText": bool(is_dict
                                and task.get("textExecution") is not None),
            "state": _field(task, "state"),
            "claimed": _encode(claimed),
            "ancestry": {"nodes": nodes, "terminal": terminal},
            "unsettled": _unsettled_fact(store, task_id)}
