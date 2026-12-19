"""Trusted local operator configuration for the existing resource runtime.

No network, credential handling, authentication service or second task ledger.
All cooperating config readers/writers share organization.json's existing lock.
A revision fences concurrent edits; it does not revoke already-started calls.

判定单源为 Rust ``console-core resource-config-check --stdin``
(backend/core-rust/src/resource_config.rs, 加速Rust14-A):
binding_problem / validate_routes / pool_config 三件判定都在
Rust, validate_routes/pool_config 内的 validate_bindings 复用
org.rs 同一判定函数在同一 spawn 内完成 (不另 spawn org-check、
不双重判定造假等价)。本模块只做事实提取 (index 只送 platform/
models/effortOrder/adapter 判定字段, quotaPool/funding/
capabilities 等额外字段过滤不入 stdin; bindings 额外键以占位保
键集不等语义、键名与值不入 stdin) 与结果组装 (validate_routes/
pool_config 返回原对象恒等)。revision 不迁 (Python json.dumps
浮点 repr/大整数/非 str 键/Inf-NaN/孤代理与 Rust 逐字等价风险
高, 是并发围栏哈希非判定, 留 Python 单源); status 组装不整迁
(route_states 的 binding_problem 已走本核, observed 依赖
revision 与多次 now() 时序、cooldown 依赖文件 IO 异常分类, 剩余
状态优先组装留 Python); change/read_locked/snapshot 的 IO/锁/
atomic 留 Python。子进程 env 仅 PATH, stdin 无 secret。
结构护栏只覆盖廉价必抛/必假/回声类别 (index/binding 形状必抛、
source 缺失/平台不符必为 source_missing_or_changed、model 缺失
必为 model_not_authorized、pool 形状必抛、validate 非 list 必抛
等); effort bounds/agy cap/重复 binding 等需重演全判定的语义级
假 ok (假 None/假 true) 属二进制信任边界, guard 不重演全判定,
不宣称假 ok 全拦 (与 Rust9/Rust10/Rust13 同口径)。fail-closed:
二进制缺失/超时/畸形/护栏拒绝时 binding_problem 返回
check_unavailable 问题串 (调用方按问题处理不造绿)、
validate_routes/pool_config 抛 ValueError unavailable 并记
LAST_RUST_ERROR, 绝不回落 Python 造绿。回滚只许显式
RESOURCE_CONFIG_RUST_CHECK=0: 纯 Python 原判定 (_*_python,
其中 validate_bindings 走 org 公共名保持 org 单判定), 降级运行
非等价明标, 只许限时应急, 恢复后立即切回 (先 cargo build
--release)。全量矩阵 scripts/matrix-resource-config.py
(CI 跑 --quick)。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import organization as org
import bot_continuity as continuity


def revision(sources, registry):
    raw = json.dumps([sources, registry], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def read_locked(root, runtime):
    source_path, org_path = root / "model-sources.json", root / "organization.json"
    sources = json.loads(source_path.read_text()) if source_path.exists() else {"version": 1, "sources": []}
    registry = org.reconcile(json.loads(org_path.read_text()) if org_path.exists() else {"version": 1, "seats": {}})
    index = runtime.source_index(sources)
    registry["agentPool"] = pool_config(registry.get("agentPool", {"maxConcurrent": 0, "bindings": []}))
    return sources, registry, index


def snapshot(root, runtime):
    root = Path(root)
    with runtime.lock(root / ".organization.lock"):
        sources, registry, index = read_locked(root, runtime)
        return sources, registry, index, revision(sources, registry)


def _binding_problem_python(binding, index):
    source = index.get(binding["sourceId"])
    if not source or source["platform"] != binding["platform"]:
        return "source_missing_or_changed"
    model = source["models"].get(binding["model"])
    if model is None:
        return "model_not_authorized"
    order = model["effortOrder"]
    lo, hi = binding["minEffort"], binding["maxEffort"]
    if lo not in order or hi not in order or order.index(lo) > order.index(hi):
        return "invalid_effort_bounds"
    # Standing ruling: Antigravity thinking tier must not exceed high.
    # effortOrder still lists every native level (bind verifies set
    # equality with the ACP options); the cap lives on the binding.
    if source["adapter"] == "agy" and (
            "high" not in order or order.index(hi) > order.index("high")):
        return "agy_effort_above_high"
    return None


def _validate_routes_python(bindings, index, _validate=None):
    # oracle 默认走 org 纯 Python validate (矩阵不自比); 回滚路径
    # 传 org.validate_bindings 保持 org 单判定 (见 validate_routes)。
    for binding in (_validate or org._validate_bindings_python)(bindings):
        problem = _binding_problem_python(binding, index)
        if problem:
            raise ValueError(problem)
    return bindings


def _pool_config_python(raw, _validate=None):
    if (not isinstance(raw, dict) or set(raw) != {"maxConcurrent", "bindings"}
            or type(raw["maxConcurrent"]) is not int or not 0 <= raw["maxConcurrent"] <= 50):
        raise ValueError("invalid agent pool configuration")
    (_validate or org._validate_bindings_python)(raw["bindings"])
    return raw


# ---- Rust 单判定薄壳（加速Rust14-A，工部施工） ----
# 判定唯一来源 console-core resource-config-check；本段只提取事实：
# 值按 org enc 保类型编码（与 org-check 同口径复用 org._encode/
# _shape_placeholder/_bindings_fact/_console_core_bin，保证同一 enc
# 不漂移），额外字段过滤不入 stdin。编码残余同 org 核：子类与基类
# 不可区分、__other_type 值不保真、孤立代理不可往返、nan 同一对象
# 恒等捷径不保真；生产输入为 JSON 域。编码层异常收敛
# check_unavailable/unavailable 并记 LAST_RUST_ERROR。
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2
_PROBLEMS = {"source_missing_or_changed", "model_not_authorized",
             "invalid_effort_bounds", "agy_effort_above_high"}
_EXC_TYPES = {"ValueError": ValueError, "TypeError": TypeError,
              "AttributeError": AttributeError, "KeyError": KeyError}


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("RESOURCE_CONFIG_RUST_CHECK", "").strip() == "0"


def _truthy_placeholder(v):
    """保真值同型占位：非 dict source/model 原判定只看真值与下标
    类型错，值本身不入 stdin；占位须保真值（org 占位 list->[] 会
    翻真值，此处非空容器留一元素）。标量原样（无正文）。"""
    if isinstance(v, str):
        return "x" if v else ""
    if isinstance(v, list):
        return [None] if v else []
    if isinstance(v, tuple):
        return (None,) if v else ()
    if isinstance(v, (set, frozenset)):
        return type(v)({None}) if v else type(v)()
    if isinstance(v, dict):
        return {}
    return v


def _model_fact(model):
    """model 只送 effortOrder；额外字段过滤，额外键存在以占位保
    真值/缺键 KeyError 语义（model={extra} 不得变 falsy/None）。"""
    if isinstance(model, dict):
        fact = {k: v for k, v in model.items() if k == "effortOrder"}
        if set(model) - {"effortOrder"}:
            fact["__extra__"] = None
        return fact
    return _truthy_placeholder(model)


def _source_fact(source):
    """source 只送 platform/models/adapter；models 只送 model 键与
    各 model 的 effortOrder。quotaPool/funding/capabilities 等额外
    字段值不入 stdin；额外键以占位保真值语义。"""
    if isinstance(source, dict):
        fact = {}
        for k in ("platform", "adapter"):
            if k in source:
                fact[k] = source[k]
        if "models" in source:
            models = source["models"]
            if isinstance(models, dict):
                fact["models"] = {mid: _model_fact(m)
                                  for mid, m in models.items()}
            else:
                fact["models"] = _truthy_placeholder(models)
        if set(source) - {"platform", "models", "adapter"}:
            fact["__extra__"] = None
        return fact
    return _truthy_placeholder(source)


def _index_fact(index):
    """index 只送判定字段：dict 逐条 source 过滤（键为 opaque
    sourceId 判定字段）；非 dict 以同型占位保 AttributeError
    get 语义，值不入 stdin。"""
    if isinstance(index, dict):
        return {sid: _source_fact(s) for sid, s in index.items()}
    return org._shape_placeholder(index)


def _pool_fact(raw):
    """pool 只送 maxConcurrent/bindings（bindings 再过滤）；额外键
    以单个占位保键集不等语义、键名与值不入 stdin；非 dict 同型
    占位保 isinstance 必抛语义。"""
    if isinstance(raw, dict):
        fact = {}
        if "maxConcurrent" in raw:
            fact["maxConcurrent"] = raw["maxConcurrent"]
        if "bindings" in raw:
            fact["bindings"] = org._bindings_fact(raw["bindings"])
        if set(raw) - {"maxConcurrent", "bindings"}:
            fact["__extra__"] = None
        return fact
    return org._shape_placeholder(raw)


def _judge(case, validate):
    """单 case spawn Rust 判定；语义异常原类型抛，故障抛
    _RustUnavailable（调用方按件收敛 fail-closed）。validate(value)
    结构护栏：形状/必抛类别不对抛 _RustUnavailable 不采信假 ok。"""
    binp = org._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        proc = subprocess.run(
            [str(binp), "resource-config-check", "--stdin"],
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
        msg = result["error"]
        if exc_type is KeyError and len(msg) >= 2 and msg[0] == "'" and msg[-1] == "'":
            msg = msg[1:-1]  # Rust 传 str(KeyError) 口径，还原键名免双重引号
        raise exc_type(msg)
    if result.get("status") != "ok" or "value" not in result:
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    value = result["value"]
    validate(value)
    return value


def _unavailable(exc):
    global LAST_RUST_ERROR
    LAST_RUST_ERROR = str(exc)
    return ValueError(f"resource config check unavailable: {exc}")


def _route_echo_guard(binding, index, value, *, ok_value):
    """必抛/必假/回声类别护栏（不重演 effort/agy 全判定）：
    index/binding 形状必抛、source 缺失或平台不符必为
    source_missing_or_changed、model 缺失必为 model_not_authorized
    时，假 ok（binding_problem 的 None/异类问题串、validate_routes
    的 true）拒绝。ok_value 为该件的放行值（None/True）。"""
    def reject(why):
        raise _RustUnavailable(f"malformed_result: {why} value {value!r}")
    if value is not ok_value and ok_value is True:
        reject("validate value not true")
    if not isinstance(index, dict) or not isinstance(binding, dict) \
            or "sourceId" not in binding:
        reject("ok for shape that must raise")
    try:
        source = index.get(binding["sourceId"])
    except TypeError:
        reject("ok for unhashable sourceId")
    if not source:
        if value != "source_missing_or_changed":
            reject("ok for missing source")
        return
    if not isinstance(source, dict) or "platform" not in source \
            or "platform" not in binding:
        reject("ok for shape that must raise")
    if source["platform"] != binding["platform"]:
        if value != "source_missing_or_changed":
            reject("ok for platform mismatch")
        return
    if "models" not in source or not isinstance(source["models"], dict) \
            or "model" not in binding:
        reject("ok for shape that must raise")
    try:
        model = source["models"].get(binding["model"])
    except TypeError:
        reject("ok for unhashable model")
    if model is None:
        if value != "model_not_authorized":
            reject("ok for unauthorized model")
        return
    if not isinstance(model, dict) or "effortOrder" not in model \
            or "minEffort" not in binding or "maxEffort" not in binding:
        reject("ok for shape that must raise")
    # effort bounds/agy cap/adapter 缺失等语义级假 ok 属二进制
    # 信任边界（adapter 只在 bounds 通过后读，廉价类别不覆盖）。


def binding_problem(binding, index):
    """Rust 单判定；返回 None 或问题串。判定故障 fail-closed 返回
    check_unavailable 问题串（调用方按问题处理，不造绿、不崩
    status 组装）。回滚 RESOURCE_CONFIG_RUST_CHECK=0 纯 Python
    降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _binding_problem_python(binding, index)
    try:
        case = {"kind": "binding_problem",
                "binding": org._encode(org._binding_fact(binding)),
                "index": org._encode(_index_fact(index))}
    except (RecursionError, ValueError) as exc:
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        return "check_unavailable"
    def guard(value):
        if value is not None and value not in _PROBLEMS:
            raise _RustUnavailable(f"malformed_result: problem value {value!r}")
        _route_echo_guard(binding, index, value, ok_value=None)
    try:
        value = _judge(case, guard)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        return "check_unavailable"
    LAST_RUST_ERROR = None
    return value


def validate_routes(bindings, index):
    """Rust 单判定（validate_bindings 同 spawn 复用 org 判定）；
    通过返回原 bindings 恒等，语义异常原类型/文案抛，判定故障
    fail-closed 抛 ValueError unavailable。回滚
    RESOURCE_CONFIG_RUST_CHECK=0 纯 Python 降级非等价（其中
    validate_bindings 仍走 org 公共名单判定）。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _validate_routes_python(bindings, index,
                                       _validate=org.validate_bindings)
    try:
        case = {"kind": "validate_routes",
                "bindings": org._encode(org._bindings_fact(bindings)),
                "index": org._encode(_index_fact(index))}
    except (RecursionError, ValueError) as exc:
        raise _unavailable(f"encode_error: {type(exc).__name__}: {exc}")
    def guard(value):
        if value is not True or not isinstance(bindings, list):
            raise _RustUnavailable(f"malformed_result: validate value {value!r}")
        for binding in bindings:
            _route_echo_guard(binding, index, value, ok_value=True)
    try:
        _judge(case, guard)
    except _RustUnavailable as exc:
        raise _unavailable(exc)
    LAST_RUST_ERROR = None
    return bindings


def pool_config(raw):
    """Rust 单判定（validate_bindings 同 spawn 复用 org 判定）；
    通过返回原 raw 恒等，语义异常原类型/文案抛，判定故障
    fail-closed 抛 ValueError unavailable。回滚
    RESOURCE_CONFIG_RUST_CHECK=0 纯 Python 降级非等价（其中
    validate_bindings 仍走 org 公共名单判定）。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _pool_config_python(raw, _validate=org.validate_bindings)
    try:
        case = {"kind": "pool_config", "raw": org._encode(_pool_fact(raw))}
    except (RecursionError, ValueError) as exc:
        raise _unavailable(f"encode_error: {type(exc).__name__}: {exc}")
    def guard(value):
        # 必抛类别：raw 非 dict/键集不符/maxConcurrent 类型或范围
        # 不符/bindings 非 list 时原判定必抛，假 true 拒绝（只查
        # 形状不重演 bindings 全判定）。
        if value is not True or not isinstance(raw, dict) \
                or set(raw) != {"maxConcurrent", "bindings"} \
                or type(raw["maxConcurrent"]) is not int \
                or not 0 <= raw["maxConcurrent"] <= 50 \
                or not isinstance(raw["bindings"], list):
            raise _RustUnavailable(f"malformed_result: pool value {value!r}")
    try:
        _judge(case, guard)
    except _RustUnavailable as exc:
        raise _unavailable(exc)
    LAST_RUST_ERROR = None
    return raw


def change(root, runtime, expected, *, seat=None, bindings=None, sources=None, agent_pool=None, emergency_revoke=False):
    """Compare-and-swap a single authoritative file, preserving other fields."""
    root = Path(root)
    if sum(v is not None for v in (sources, bindings, agent_pool)) != 1:
        raise ValueError("choose one configuration change")
    org.load_or_initialize(root)
    with runtime.lock(root / ".organization.lock"):
        old_sources, registry, index = read_locked(root, runtime)
        if revision(old_sources, registry) != expected:
            raise ValueError("configuration_conflict: reload and retry")
        if emergency_revoke and bindings != []:
            raise ValueError("emergency revocation only accepts empty bindings")
        checked_at = time.time()
        before = continuity.coverage(root, runtime, registry, index, lambda: checked_at)
        if sources is not None:
            index = runtime.source_index(sources)
            # Never silently unbind seats when a source or model is removed.
            for record in registry["seats"].values():
                validate_routes(record["bindings"], index)
            validate_routes(registry["agentPool"]["bindings"], index)
            continuity.protect(before, continuity.coverage(root, runtime, registry, index, lambda: checked_at))
            runtime.atomic_json(root / "model-sources.json", sources)
        elif agent_pool is not None:
            pool = pool_config(agent_pool)
            validate_routes(pool["bindings"], index)
            registry["agentPool"] = pool
            runtime.atomic_json(root / "organization.json", registry)
            sources = old_sources
        else:
            if seat not in org.SEATS:
                raise ValueError("unknown seat")
            registry["seats"][seat]["bindings"] = validate_routes(bindings, index)
            registry = org.reconcile(registry)
            if not emergency_revoke:
                continuity.protect(before, continuity.coverage(root, runtime, registry, index, lambda: checked_at))
            runtime.atomic_json(root / "organization.json", registry)
            sources = old_sources
        return revision(sources, registry)


def status(root, runtime, *, now=time.time, configuration=None):
    """Read local evidence only. A configured or cooled-down source is not online."""
    root = Path(root)
    sources, registry, index, rev = configuration if configuration is not None else snapshot(root, runtime)
    try:
        discovery = json.loads((root / "model-resources-live.json").read_text())
        if not isinstance(discovery, dict):
            discovery = {}
    except (OSError, ValueError):
        discovery = {}
    source_rev = revision(sources, {})
    checked = discovery.get("generatedAt")
    observed = (discovery.get("schema") == "console-model-resources/v1" and
                discovery.get("sourceRevision") == source_rev and
                (discovery.get("scope") != "bound" or discovery.get("bindingRevision") == rev) and
                type(checked) in (int, float) and 0 <= now() - checked <= 900)
    discovered = {row.get("sourceId"): row for row in discovery.get("sources", [])
                  if isinstance(row, dict) and isinstance(row.get("sourceId"), str)} if observed and isinstance(discovery.get("sources"), list) else {}
    pools = {}
    for source in index.values():
        pool = source["quotaPool"]
        if pool in pools:
            continue
        path = root / "resource-pools" / (pool + ".json")
        try:
            cooling = json.loads(path.read_text())
            until = cooling["until"]
            if type(until) not in (int, float) or not 0 <= until < float("inf"):
                raise ValueError("invalid cooldown")
            pools[pool] = {"status": "cooling" if until > now() else "unverified", "until": until}
        except FileNotFoundError:
            pools[pool] = {"status": "unverified", "until": None}
        except (OSError, ValueError, KeyError, TypeError):
            pools[pool] = {"status": "unknown", "until": None}
    def route_states(bindings):
        routes = []
        for binding in bindings:
            source = index.get(binding["sourceId"])
            problem = binding_problem(binding, index)
            state = problem or "unverified"
            if not problem:
                cooling = pools[source["quotaPool"]]["status"]
                if cooling in ("cooling", "unknown"):
                    state = cooling
                elif source["funding"] == "metered":
                    state = "metered_disabled"
                else:
                    row = discovered.get(source["id"], {})
                    models = row.get("models")
                    if isinstance(models, list) and any(isinstance(m, dict) and m.get("id") == binding["model"] and m.get("effortOrderVerified") is True for m in models):
                        state = "configuration_read"
            routes.append({"platform": binding["platform"], "model": binding["model"],
                           "minEffort": binding["minEffort"], "maxEffort": binding["maxEffort"], "status": state})
        return routes
    seats = [{"id": sid, "role": record["role"], "displayName": record["displayName"],
              "routes": route_states(record["bindings"])} for sid, record in registry["seats"].items()]
    pool = registry["agentPool"]
    return {"schema": "console-resource-status/v1", "generatedAt": now(), "revision": rev,
            "duties": continuity.duty_status(root, runtime, registry, index, now),
            "coverage": continuity.coverage(root, runtime, registry, index, now), "seatCount": len(seats), "sourceCount": len(index), "poolCount": len(pools),
            "coolingPoolCount": sum(p["status"] == "cooling" for p in pools.values()),
            "catalogFresh": bool(observed), "billingVerified": False, "promptVerified": False, "seats": seats,
            "agentPool": {"maxConcurrent": pool["maxConcurrent"], "routes": route_states(pool["bindings"])}}
