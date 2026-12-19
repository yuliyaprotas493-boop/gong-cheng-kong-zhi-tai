"""Canonical organization contract and local roster reconciliation.

Reconciliation is deliberately local: it never starts a model, changes a host
conversation, or claims that an unbound seat is online. Model credentials
remain in the host's secure store; bindings contain opaque source IDs only.

判定单源为 Rust ``console-core org-check --stdin``
(backend/core-rust/src/org.rs, 加速Rust13-A; 刑部有条件通过 2 条
返工补假 ok 护栏类别与畸形形状事实过滤): validate_bindings /
permits / select_binding / reconcile 四件判定都在 Rust; 本模块只做
事实提取 (保类型 enc 编码) 与结果组装 (select 按 plan 下标取原
binding、reconcile 按 plan 逐席组装保留既有字段), 落盘/锁/备份与
public_roster 组装留 Python。stdin 只收 opaque sourceId/platform/
model/effort 与席位档案字段, 不收 secret (bindings 额外键如 apiKey
按原判定拒绝); 额外字段值/键名与畸形主字段 (raw 字符串、version
dict、seats list、已知席非 dict、inventory dict 键名等) 以保语义
同型占位不入 stdin。子进程 env 仅 PATH。结构护栏只覆盖廉价
必抛/必假/回声类别 (validate 非 list 假 true、permits 未知席位/
审类自审或无作者假 true、reconcile 逐席 displayName/profileRef
回声、select quotaPool/allowedEfforts 须同出 inventory 一条目且
非 blocked/未授权付费); 语义级假 ok (validate 重复/异形 binding
假 true、select 用 inventory 真 pool 名假选等需重演全判定者) 属
二进制信任边界, guard 不重演全判定, 不宣称假 ok 全拦 (与
Rust9/Rust10 同口径)。fail-closed: 二进制缺失/超时/畸形/护栏
拒绝时 validate/reconcile 抛 ValueError unavailable、permits 返回
False、select_binding 返回 None 并记 LAST_RUST_ERROR, 绝不回落
Python 造绿。回滚只许显式 ORG_RUST_CHECK=0: 纯 Python 原判定
(_*_python), 降级运行非等价明标, 只许限时应急, 恢复后立即切回
(先 cargo build --release)。全量矩阵 scripts/matrix-org.py
(CI 跑 --quick)。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
import fcntl
from pathlib import Path

VERSION = 1
# Stable IDs are independent of display name, platform, model and session.
GROUPS = (
    ("muse", "Muse", 1, ("strategy", "delegate", "coordinate")),
    ("prince", "太子", 1, ("communicate", "triage")),
    ("zhongshu", "中书", 2, ("plan", "decompose")),
    ("menxia", "门下", 1, ("review", "reject")),
    ("shangshu", "尚书", 1, ("dispatch", "patrol", "coordinate")),
    ("li_personnel", "吏部", 1, ("roster", "skills")),
    ("hu", "户部", 1, ("budget", "quota")),
    ("li_ritual", "礼部", 1, ("document", "communicate")),
    ("bing", "兵部", 2, ("implement", "research")),
    ("xing", "刑部", 1, ("verify", "compliance", "risk_report")),
    ("gong", "工部", 2, ("implement", "build", "deploy", "operations_report")),
)
SEATS = {f"{key}.{i}": (label, actions) for key, label, count, actions in GROUPS
         for i in range(1, count + 1)}


def _string(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_bindings_python(bindings):
    """Ordered primary and fallback routes; effort labels are provider-native."""
    if not isinstance(bindings, list):
        raise ValueError("bindings must be a list")
    seen = set()
    for b in bindings:
        keys = {"sourceId", "platform", "model", "minEffort", "maxEffort"}
        if not isinstance(b, dict) or set(b) != keys or not all(_string(b[k]) for k in keys):
            raise ValueError("invalid binding: source/platform/model/effort bounds required")
        identity = (b["sourceId"], b["platform"], b["model"])
        if identity in seen:
            raise ValueError("duplicate model route")
        seen.add(identity)
    return bindings


def _reconcile_python(raw):
    """Add missing seats; reject unknown seats/future schemas without data loss."""
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        raise ValueError("unsupported organization schema; explicit migration required")
    old = raw.get("seats")
    if not isinstance(old, dict) or set(old) - SEATS.keys():
        raise ValueError("unknown seat or invalid roster; resolve before proceeding")
    seats = {}
    for sid, (label, actions) in SEATS.items():
        existing = old.get(sid, {})
        if not isinstance(existing, dict):
            raise ValueError("invalid seat record")
        profile = existing.get("profileRef", sid)
        name = existing.get("displayName", f"{label}·{sid.rsplit('.', 1)[1]}")
        if not _string(name) or not _string(profile):
            raise ValueError("invalid seat profile")
        seats[sid] = {**existing, "id": sid, "role": label,
                      "actions": list(actions), "displayName": name,
                      "profileRef": profile,
                      "bindings": _validate_bindings_python(existing.get("bindings", []))}
    return {**raw, "version": VERSION, "seats": seats}


def backup_before_upgrade(root, raw, new):
    """Keep the original bytes once, under the organization lock."""
    if json.loads(raw) == new:
        return
    target = root / ("organization.before-" + hashlib.sha256(raw).hexdigest() + ".json")
    if target.is_symlink():
        raise ValueError("unsafe backup path")
    if target.exists():
        if target.read_bytes() != raw:
            raise ValueError("invalid organization backup")
        return
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".backup-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_or_initialize(data_dir):
    """Locked atomic reconciliation. Malformed existing data is never overwritten."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "organization.json"
    fd = os.open(root / ".organization.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("unsafe organization path")
        raw = path.read_bytes() if path.exists() else None
        old = json.loads(raw) if raw is not None else {"version": VERSION, "seats": {}}
        new = reconcile(old)  # 生产走 Rust 单判定 reconcile
        if raw is not None and old != new:
            backup_before_upgrade(root, raw, new)
        if raw is None or old != new:
            fd, temp = tempfile.mkstemp(dir=root, prefix=".organization-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(new, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        return new


def _permits_python(seat_id, action, *, author_seat=None):
    """Role policy check; caller must authenticate the actor and enforce this result."""
    if seat_id not in SEATS or action not in SEATS[seat_id][1]:
        return False
    if action in {"review", "reject", "verify", "compliance"}:
        return bool(author_seat) and author_seat != seat_id
    return True


def _select_binding_python(bindings, inventory, *, blocked_pools=(), required=(), allow_paid=False):
    """Select from an ordered authorized chain against caller-verified inventory.

    Inventory is supplied by the execution adapter, not a proof of connectivity
    by itself. No model is invoked here. Each adapter must order native effort
    levels from lowest to highest; unknown availability or cost fails closed.
    """
    for binding in _validate_bindings_python(bindings):
        matches = [m for m in inventory if all(m.get(k) == binding[k] for k in ("sourceId", "platform", "model"))]
        if len(matches) != 1:
            continue
        m = matches[0]
        if (m.get("status") != "ready" or not _string(m.get("quotaPool"))
                or m["quotaPool"] in blocked_pools
                or m.get("paid") not in (True, False)
                or (m["paid"] and not allow_paid)
                or not set(required) <= set(m.get("capabilities") or [])):
            continue
        levels = m.get("effortLevels")
        if not isinstance(levels, list) or not all(_string(x) for x in levels) or len(set(levels)) != len(levels):
            continue
        if binding["minEffort"] not in levels or binding["maxEffort"] not in levels:
            continue
        lo, hi = levels.index(binding["minEffort"]), levels.index(binding["maxEffort"])
        if lo <= hi:
            return {**binding, "quotaPool": m["quotaPool"], "allowedEfforts": levels[lo:hi+1]}
    return None


def public_roster(registry):
    """Only public organization data; configured does not mean connected."""
    seats = [{"id": sid, "role": v["role"], "displayName": v["displayName"],
              "actions": v["actions"], "bindingCount": len(v["bindings"]),
              "status": "unverified" if v["bindings"] else "unbound"}
             for sid, v in registry["seats"].items()]
    return {"version": VERSION, "seatCount": len(seats), "seats": seats,
            "readyCount": 0, "verified": False}


# ---- Rust 单判定薄壳（加速Rust13-A，工部施工） ----
# 判定唯一来源 console-core org-check；本段只提取事实：值按 enc
# 保类型编码（int/float 带 __pnum、tuple/set/frozenset/dict 带标记、
# bool 不算 int），结果按 plan 组装。编码残余同矩阵：子类实例与
# 基类不可区分、__other_type 值不保真（生成器/bytes 等非 JSON 域）、
# 孤立代理字符不可往返；生产输入为 JSON 域。编码层异常收敛
# unavailable/False/None 并记 LAST_RUST_ERROR，不泄漏编码层原文。
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2
_EXC_TYPES = {"ValueError": ValueError, "TypeError": TypeError,
              "AttributeError": AttributeError, "KeyError": KeyError}


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("ORG_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parents[1] / "core-rust" / "target"
            / "release" / "console-core")


def _int_repr(v):
    """int 十进制 repr；超 digit 上限时分块保真（同 goal_contract）。"""
    try:
        return str(v)
    except ValueError:
        pass
    n = int(v)
    if n == 0:
        return "0"
    sign = "-" if n < 0 else ""
    n = abs(n)
    chunks = []
    while n:
        n, rem = divmod(n, 10 ** 1000)
        chunks.append(rem)
    head = str(chunks.pop())
    return sign + head + "".join(f"{c:01000d}" for c in reversed(chunks))


def _encode(v):
    """保类型编码，与 scripts/matrix-org.py enc 逐字同口径。"""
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
            d["special"] = "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf")
        return d
    if isinstance(v, list):
        return [_encode(x) for x in v]
    if isinstance(v, tuple):
        return {"__tuple": [_encode(x) for x in v]}
    if isinstance(v, (set, frozenset)):
        tag = "__set" if type(v) is set else "__frozenset"
        return {tag: [_encode(x) for x in v]}
    if isinstance(v, dict):
        return {"__dict": [[_encode(k), _encode(x)] for k, x in v.items()]}
    return {"__other_type": type(v).__name__}


_BINDING_KEYS = {"sourceId", "platform", "model", "minEffort", "maxEffort"}
_INVENTORY_KEYS = _BINDING_KEYS | {"status", "quotaPool", "paid",
                                  "capabilities", "effortLevels"}


def _shape_placeholder(v):
    """保语义同型空占位: 畸形主字段原判定只看类型/空非空即抛或
    跳过, 值本身不入 stdin (刑部条件2: raw 字符串/version dict/
    seats list/已知席非 dict 等畸形形状 marker 不入 stdin)。
    标量 (None/bool/int/float) 无正文原样送以保跨类型相等语义;
    其余类型 enc 只送类型名不送值。"""
    if isinstance(v, str):
        return "x" if v else ""
    if isinstance(v, list):
        return []
    if isinstance(v, tuple):
        return ()
    if isinstance(v, (set, frozenset)):
        return type(v)()
    if isinstance(v, dict):
        return {}
    return v


def _binding_fact(b):
    """事实过滤: dict binding 只送五判定字段值, 额外键 (如误填的
    apiKey) 键名与值都不入 stdin, 以单个占位额外键保键集不等
    语义; 非 dict 以同型占位保 invalid binding 语义。"""
    if isinstance(b, dict):
        fact = {k: v for k, v in b.items() if k in _BINDING_KEYS}
        if set(b) - _BINDING_KEYS:
            fact["__extra__"] = None
        return fact
    return _shape_placeholder(b)


def _bindings_fact(bindings):
    if isinstance(bindings, list):
        return [_binding_fact(b) for b in bindings]
    # 非 list 原判定只看类型即抛, 值不入 stdin 只留同型空占位
    return _shape_placeholder(bindings)


def _key_placeholder(k):
    """dict 键名占位保类型: inventory 为 dict 时原判定迭代键后
    m.get 抛 AttributeError, 文案含键类型名, 占位须同类型;
    键名本身 (可能含 marker) 不入 stdin。"""
    if isinstance(k, str):
        return "x"
    if isinstance(k, bool):
        return True
    if isinstance(k, int):
        return 0
    if isinstance(k, float):
        return 0.0
    if isinstance(k, tuple):
        return ()
    if isinstance(k, frozenset):
        return frozenset()
    return k  # None/bytes/自定义可哈希: enc 只送类型名或标量本身


def _inventory_fact(inventory):
    """事实过滤: 容器内 dict 条目只送判定读取字段, 其余字段值
    不入 stdin; 非 dict 条目/非容器/dict 键名以保语义占位送,
    保留原异常类型与文案 (矩阵等价守)。"""
    if isinstance(inventory, (list, tuple, set, frozenset)):
        items = [{k: v for k, v in m.items() if k in _INVENTORY_KEYS}
                 if isinstance(m, dict) else _shape_placeholder(m)
                 for m in inventory]
        return type(inventory)(items) if not isinstance(inventory, list) else items
    if isinstance(inventory, dict):
        return {_key_placeholder(k): None for k in inventory}
    return _shape_placeholder(inventory)


def _reconcile_fact(raw):
    """事实过滤: 只送 version/seats 与逐席 profileRef/displayName/
    bindings(再过滤), 既有额外字段值不入 stdin, 组装时 Python
    从原 raw 保留。畸形形状 (raw 非 dict、version 非标量、seats
    非 dict、已知席 existing 非 dict、未知席键名) 以保语义占位
    送, 原异常类型与文案不变 (矩阵 capture 五形状守)。"""
    if not isinstance(raw, dict):
        return _shape_placeholder(raw)
    fact = {}
    if "version" in raw:
        # 标量保跨类型相等 (True/1.0 == VERSION 合法), 非标量占位
        fact["version"] = _shape_placeholder(raw["version"])
    if "seats" in raw:
        seats = raw["seats"]
        if isinstance(seats, dict):
            fact_seats = {}
            for sid, existing in seats.items():
                if sid not in SEATS:
                    # 未知席键名不入 stdin, 单占位保未知席必抛语义
                    fact_seats["__unknown_seat__"] = None
                elif isinstance(existing, dict):
                    fact_seats[sid] = {
                        k: (_bindings_fact(v) if k == "bindings" else v)
                        for k, v in existing.items()
                        if k in ("profileRef", "displayName", "bindings")}
                else:
                    fact_seats[sid] = _shape_placeholder(existing)
            fact["seats"] = fact_seats
        else:
            fact["seats"] = _shape_placeholder(seats)
    return fact


def _judge(case, validate):
    """单 case spawn Rust 判定；语义异常原类型抛，故障抛
    _RustUnavailable（调用方按件收敛 fail-closed）。validate(value)
    结构护栏：形状/必抛类别不对抛 _RustUnavailable 不采信假 ok。"""
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        proc = subprocess.run(
            [str(binp), "org-check", "--stdin"],
            input=json.dumps({"cases": [case]}, ensure_ascii=False),
            capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    result = doc["results"][0]
    if result.get("status") == "error":
        exc_type = _EXC_TYPES.get(result.get("errorType"))
        if exc_type is None or not isinstance(result.get("error"), str):
            raise _RustUnavailable(f"malformed_error_result: {str(result)[:200]}")
        raise exc_type(result["error"])
    if result.get("status") != "ok" or "value" not in result:
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    value = result["value"]
    validate(value)
    return value


def _unavailable(exc):
    global LAST_RUST_ERROR
    LAST_RUST_ERROR = str(exc)
    return ValueError(f"organization check unavailable: {exc}")


def validate_bindings(bindings):
    """Ordered primary and fallback routes; effort labels are provider-native.

    Rust 单判定；判定通过返回原 bindings 对象（同原实现恒等），
    语义异常原类型/文案抛，判定故障 fail-closed 抛 ValueError
    unavailable。回滚 ORG_RUST_CHECK=0 纯 Python 降级非等价。
    """
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _validate_bindings_python(bindings)
    try:
        case = {"kind": "validate_bindings",
                "bindings": _encode(_bindings_fact(bindings))}
    except (RecursionError, ValueError) as exc:
        raise _unavailable(f"encode_error: {type(exc).__name__}: {exc}")
    def guard(value):
        # ok 值恒为 true；false/异形按 malformed 收敛不放行。
        # 必抛类别：bindings 非 list 原判定必抛，假 ok 拒绝。
        if value is not True or not isinstance(bindings, list):
            raise _RustUnavailable(f"malformed_result: validate value {value!r}")
    try:
        _judge(case, guard)
    except _RustUnavailable as exc:
        raise _unavailable(exc)
    LAST_RUST_ERROR = None
    return bindings


def permits(seat_id, action, *, author_seat=None):
    """Role policy check; caller must authenticate the actor and enforce this result.

    Rust 单判定；判定故障 fail-closed 返回 False。回滚
    ORG_RUST_CHECK=0 纯 Python 降级非等价。
    """
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _permits_python(seat_id, action, author_seat=author_seat)
    try:
        case = {"kind": "permits", "seat": _encode(seat_id),
                "action": _encode(action), "author": _encode(author_seat)}
    except (RecursionError, ValueError) as exc:
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        return False
    def guard(value):
        if type(value) is not bool:
            raise _RustUnavailable(f"malformed_result: permits value {value!r}")
        # 必假类别：seat 非已知席位、action 不在该席动作内、或审类
        # 动作 (review/reject/verify/compliance) author 为空/自审,
        # 原判定必 False, 假 True 拒绝 (刑部条件1; 类别只覆盖查表
        # 必假形状, 不重演判定)。
        if value and (not isinstance(seat_id, str) or seat_id not in SEATS
                      or action not in SEATS[seat_id][1]
                      or (isinstance(action, str)
                          and action in {"review", "reject", "verify",
                                         "compliance"}
                          and (not author_seat
                               or author_seat == seat_id))):
            raise _RustUnavailable("malformed_result: permits true for unknown seat/action/self-review")
    try:
        value = _judge(case, guard)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return False
    LAST_RUST_ERROR = None
    return value


def select_binding(bindings, inventory, *, blocked_pools=(), required=(), allow_paid=False):
    """Select from an ordered authorized chain against caller-verified inventory.

    Rust 单判定返回 plan（下标/quotaPool/allowedEfforts），本壳按
    下标取原 binding 组装；判定故障 fail-closed 返回 None。回滚
    ORG_RUST_CHECK=0 纯 Python 降级非等价。
    """
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _select_binding_python(bindings, inventory,
                                      blocked_pools=blocked_pools,
                                      required=required, allow_paid=allow_paid)
    try:
        case = {"kind": "select_binding", "bindings": _encode(_bindings_fact(bindings)),
                "inventory": _encode(_inventory_fact(inventory)),
                "blocked": _encode(blocked_pools),
                "required": _encode(required),
                "allowPaid": _encode(allow_paid)}
    except (RecursionError, ValueError) as exc:
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        return None
    def guard(value):
        if value is None:
            return
        if (not isinstance(value, dict)
                or set(value) != {"index", "quotaPool", "allowedEfforts"}
                or type(value["index"]) is not int
                or not isinstance(bindings, list)
                or not 0 <= value["index"] < len(bindings)
                or not _string(value["quotaPool"])
                or not isinstance(value["allowedEfforts"], list)
                or not value["allowedEfforts"]
                or not all(_string(x) for x in value["allowedEfforts"])
                or len(set(value["allowedEfforts"]))
                != len(value["allowedEfforts"])):
            raise _RustUnavailable(f"malformed_result: select plan {value!r}")
        # 回声/必假类别 (刑部条件1): quotaPool 须出自 inventory
        # 条目池集合、allowedEfforts 须为同一条目 effortLevels
        # 子集, 且该条目非 blocked、非未授权付费; 假 plan
        # (EVILPOOL/max 类) 拒绝。只查表回声不重演选路判定
        # (真 pool 名假选属二进制信任边界明标)。
        try:
            blocked = value["quotaPool"] in blocked_pools
        except TypeError:
            blocked = True  # blocked 不可迭代时原判定必抛, plan 必假
        entries = inventory if isinstance(
            inventory, (list, tuple, set, frozenset)) else ()
        echo = any(
            isinstance(m, dict)
            and m.get("quotaPool") == value["quotaPool"]
            and isinstance(m.get("effortLevels"), list)
            and all(x in m["effortLevels"]
                    for x in value["allowedEfforts"])
            and not (m.get("paid") and not allow_paid)
            for m in entries)
        if blocked or not echo:
            raise _RustUnavailable(
                f"malformed_result: select plan not echoed by inventory {value!r}")
    try:
        plan = _judge(case, guard)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return None
    LAST_RUST_ERROR = None
    if plan is None:
        return None
    return {**bindings[plan["index"]], "quotaPool": plan["quotaPool"],
            "allowedEfforts": plan["allowedEfforts"]}


def reconcile(raw):
    """Add missing seats; reject unknown seats/future schemas without data loss.

    Rust 单判定返回逐席 plan（id/displayName/profileRef），本壳按
    plan 组装保留既有字段与原 bindings 对象；判定故障 fail-closed
    抛 ValueError unavailable。回滚 ORG_RUST_CHECK=0 纯 Python
    降级非等价。
    """
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _reconcile_python(raw)
    try:
        case = {"kind": "reconcile", "raw": _encode(_reconcile_fact(raw))}
    except (RecursionError, ValueError) as exc:
        raise _unavailable(f"encode_error: {type(exc).__name__}: {exc}")
    def guard(value):
        if (not isinstance(value, dict) or set(value) != {"seats"}
                or not isinstance(value["seats"], list)
                or len(value["seats"]) != len(SEATS)):
            raise _RustUnavailable(f"malformed_result: reconcile plan {value!r}")
        # 回声/必抛类别 (刑部条件1): raw 形状必抛时任何 ok plan
        # 拒绝; displayName/profileRef 是纯回声/默认值 (existing
        # 值或 label·序号/sid), 逐席核对不采信假名落组装。
        old = raw.get("seats") if isinstance(raw, dict) else None
        if (not isinstance(raw, dict) or raw.get("version") != VERSION
                or not isinstance(old, dict) or set(old) - SEATS.keys()):
            raise _RustUnavailable(
                "malformed_result: reconcile ok for invalid raw shape")
        for entry, (sid, (label, _actions)) in zip(value["seats"],
                                                   SEATS.items()):
            existing = old.get(sid, {})
            if not isinstance(existing, dict):
                raise _RustUnavailable(
                    "malformed_result: reconcile ok for invalid seat record")
            expected_name = existing.get(
                "displayName", f"{label}·{sid.rsplit('.', 1)[1]}")
            expected_profile = existing.get("profileRef", sid)
            if (not isinstance(entry, dict)
                    or set(entry) != {"id", "displayName", "profileRef"}
                    or entry["id"] != sid
                    or not _string(expected_name)
                    or not _string(expected_profile)
                    or entry["displayName"] != expected_name
                    or entry["profileRef"] != expected_profile):
                raise _RustUnavailable(
                    f"malformed_result: reconcile seat plan {entry!r}")
    try:
        plan = _judge(case, guard)
    except _RustUnavailable as exc:
        raise _unavailable(exc)
    LAST_RUST_ERROR = None
    old = raw.get("seats") if isinstance(raw, dict) else {}
    seats = {}
    for entry, (sid, (label, actions)) in zip(plan["seats"], SEATS.items()):
        existing = old.get(sid, {}) if isinstance(old, dict) else {}
        seats[sid] = {**existing, "id": sid, "role": label,
                      "actions": list(actions),
                      "displayName": entry["displayName"],
                      "profileRef": entry["profileRef"],
                      "bindings": existing.get("bindings", [])}
    return {**raw, "version": VERSION, "seats": seats}
