"""Authorized immutable text-goal contracts in the existing channel ledger.

Planning is supplied by the trusted host (Muse/operator); these checks are
execution rules, not a template for how a model must think. Version one only.

纯判定 validate/allows_subscription/accepted/repair_due/manual_repair_due
为 Rust 单判定 console-core goal-contract-check（加速Rust4集成；GLM额度
429耗尽后主体由工部补写、明标降级非GLM）：本模块只提取事实（permits
允许对、保类型编码 enc），判定唯一来源 Rust。digest 与依赖 store 的
函数（active_plan_children/plan_snapshot/frozen_step/*_blocker/
step_context/launch_blocker）留 Python 不迁。二进制缺失/超时/畸形
fail-closed：validate 抛 ValueError、其余返回 False，不回落造绿；
Rust 返回的语义异常（KeyError/AttributeError/TypeError）按原类型抛出。
回滚 GOAL_CONTRACT_RUST_CHECK=0 纯 Python 原判定降级非等价明标
（_validate_python 等仅供回滚与矩阵 oracle），只许限时应急。
批量入口 judge_batch（加速Rust12）：多条判定一次 spawn 走
console-core batch-check（判定源与单条共用 Rust check_case，
信封逻辑共用 backend/batch_check.py），结果按序处理与逐条
单判定等价（validate 抛 ValueError、bool 件故障返回 False、
语义异常原类型抛、首错后条不处理）；真实面 step_context
多依赖 accepted 合批。回滚 BATCH_RUST_CHECK=0 逐条单 spawn
性能降级明标（判定等价矩阵守）；子进程 env 仅 PATH。
"""
import hashlib
import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

# Text output only: no tool execution, publication or metered authorization.
TEXT_ACTIONS = frozenset({"strategy", "plan", "decompose", "research", "document", "communicate", "skills", "budget", "patrol", "risk_report", "operations_report"})
KEY = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _validate_python(contract, permits):
    fields = {"requestId", "authorizationRef", "originalInput", "objective", "boundaries",
              "acceptance", "expiresAt", "maxDispatches", "retryDelaySec", "steps"}
    if not isinstance(contract, dict) or not fields <= set(contract) <= fields | {"allowSubscription", "contextFiles", "images", "imageScope"}:
        raise ValueError("invalid goal contract fields")
    files = contract.get("contextFiles", {})
    if (not isinstance(files, dict) or len(files) > 16 or
            any(not isinstance(k, str) or not re.fullmatch(r"[a-z_]+(?:[.][1-9][0-9]*)?/[A-Za-z0-9_-]+[.](md|txt)", k)
                or not isinstance(v, str) for k,v in files.items())
            or sum(len(v.encode()) for v in files.values()) > 65536):
        raise ValueError("invalid scoped text context")
    images = contract.get("images", [])
    if (not isinstance(images, list) or len(images) > 4
            or any(not isinstance(i, dict) or set(i) != {"id","sha256","mimeType","bytes","width","height"}
                   or not isinstance(i.get("id"), str) or not re.fullmatch(r"[0-9a-f]{32}", i["id"])
                   or not isinstance(i.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", i["sha256"])
                   or i.get("mimeType") not in ("image/png","image/jpeg")
                   or type(i.get("bytes")) is not int or not 1 <= i["bytes"] <= 4*1024*1024
                   or type(i.get("width")) is not int or not 1 <= i["width"] <= 8192
                   or type(i.get("height")) is not int or not 1 <= i["height"] <= 8192
                   or i["width"] * i["height"] > 20_000_000 for i in images)
            or sum(i.get("bytes", 0) for i in images if isinstance(i, dict)) > 8*1024*1024):
        raise ValueError("invalid image references")
    if len({image["id"] for image in images}) != len(images):
        raise ValueError("duplicate image references")
    if ((images and (not isinstance(contract.get("imageScope"), str)
                     or not re.fullmatch(r"[0-9a-f]{64}", contract["imageScope"])))
            or (not images and "imageScope" in contract)):
        raise ValueError("missing image authorization scope")
    if "allowSubscription" in contract and type(contract["allowSubscription"]) is not bool:
        raise ValueError("explicit boolean subscription authorization required")
    if not isinstance(contract["requestId"], str) or not KEY.fullmatch(contract["requestId"]):
        raise ValueError("invalid request ID")
    for k in ("authorizationRef", "originalInput", "objective", "boundaries", "acceptance"):
        if not isinstance(contract[k], str) or not contract[k].strip():
            raise ValueError("missing goal field: " + k)
    if (type(contract["expiresAt"]) not in (int, float) or not math.isfinite(contract["expiresAt"])
            or type(contract["maxDispatches"]) is not int or not 1 <= contract["maxDispatches"] <= 10000
            or type(contract["retryDelaySec"]) is not int or not 30 <= contract["retryDelaySec"] <= 86400):
        raise ValueError("invalid bounded execution policy")
    steps = contract["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise ValueError("expected 1–100 explicit text steps")
    by_key = {}
    for s in steps:
        if not isinstance(s, dict) or set(s) != {"key", "seat", "action", "instruction", "effort", "dependsOn"}:
            raise ValueError("invalid step fields")
        if any(not isinstance(s[k], str) or not s[k].strip() for k in ("key", "seat", "action", "instruction", "effort")):
            raise ValueError("invalid step text")
        if not KEY.fullmatch(s["key"]) or s["key"] in by_key:
            raise ValueError("duplicate or invalid step key")
        if s["action"] not in TEXT_ACTIONS or not permits(s["seat"], s["action"]):
            raise ValueError("step is outside bounded text role")
        deps = s["dependsOn"]
        if not isinstance(deps, list) or any(not isinstance(k, str) for k in deps) or len(set(deps)) != len(deps):
            raise ValueError("invalid dependencies")
        by_key[s["key"]] = s
    if any(k not in by_key for s in steps for k in s["dependsOn"]):
        raise ValueError("dependency outside this goal")
    remaining = set(by_key)
    while remaining:
        ready = {k for k in remaining if not remaining.intersection(by_key[k]["dependsOn"])}
        if not ready:
            raise ValueError("dependency cycle")
        remaining -= ready
    if contract["maxDispatches"] < len(steps):
        raise ValueError("dispatch cap below minimum step count")


def _allows_subscription_python(contract):
    """Legacy contracts are free-only; no implicit authority from route config."""
    return contract.get("allowSubscription") is True


def _accepted_python(task):
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    output = task.get("result")
    return (task["state"] == "completed" and run.get("status") == "accepted"
            and isinstance(output, str) and bool(output.strip())
            and hashlib.sha256(output.encode()).hexdigest() == run.get("outputDigest")
            and review.get("approved") is True and review.get("outputDigest") == run.get("outputDigest"))


def active_plan_children(store, root):
    """The active plan and explicitly retired unstarted history share one tree."""
    goal = root["goalContract"]
    ids, retired = goal.get("stepIds"), goal.get("retiredStepIds", [])
    if (not isinstance(ids, dict) or set(ids) != {s["key"] for s in goal["contract"]["steps"]}
            or not isinstance(retired, list) or len(set(retired)) != len(retired)
            or len(set(ids.values())) != len(ids) or set(ids.values()) & set(retired)):
        raise ValueError("invalid active/retired goal plan")
    children = store.children_of(root["id"])
    if set(ids.values()) | set(retired) != {t["id"] for t in children}:
        raise ValueError("goal children differ from authorized plan")
    by_id = {t["id"]: t for t in children}
    for tid in retired:
        row = by_id[tid]
        if row["state"] != "cancelled" or row.get("textExecution") is not None or row.get("goalStep", {}).get("retired") is not True:
            raise ValueError("retired step must have no execution and remain cancelled")
    return [t for t in children if t["id"] in ids.values()]


def plan_snapshot(store, root):
    """Fence changes to any child or decision, not only the root revision."""
    children = store.children_of(root["id"])
    ids = {root["id"], *(t["id"] for t in children)}
    decisions = [a for a in store._data["attention"].values() if a.get("task_id") in ids]
    return digest([root, children, store.get_channel(root["channel_id"]), decisions])


def frozen_step(store, task):
    """Only untouched queued/cancelled steps can be replaced or retired."""
    return (task.get("textExecution") is not None or bool(task.get("textAttemptHistory")) or task["state"] not in ("queued", "cancelled")
            or bool(store._open_attention_for(task["id"])))


def _repair_due_python(task, limit):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    evidence = review.get("modelEvidence") or {}
    marker = run.get("autoReview") or {}
    return (task.get("goalStep") is not None and task["state"] == "paused"
            and run.get("status") == "review_rejected" and run.get("repairRevision") == task["revision"]
            and review.get("approved") is False and review.get("outputDigest") == run.get("outputDigest")
            and evidence.get("decision") in ("conditional", "reject") and marker.get("status") == "recorded"
            and marker.get("invocation") == evidence.get("invocation")
            and len(task.get("textAttemptHistory", [])) < limit)


def repair_blocker(store, task, limit):
    if not repair_due(task, limit):
        return "repair_not_authorized_or_exhausted"
    blocker = launch_blocker(store, task)
    if blocker:
        return blocker
    if store._open_attention_for(task["id"]) or store._decision_pending(task["root"]):
        return "repair_attention_pending"
    root = store._task_ref(task["root"])
    goal = root["goalContract"]
    needed = 1 + sum(1 for node in active_plan_children(store, root)
                     if node["id"] != task["id"] and node["state"] not in ("completed", "cancelled")
                     and (not node.get("textExecution") or node["textExecution"].get("status") == "resource_waiting"))
    if goal["dispatchCount"] + needed > goal["contract"]["maxDispatches"]:
        return "insufficient_remaining_dispatches"
    return None


def _manual_repair_due_python(task, limit):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    method = review.get("method", "model" if review.get("modelEvidence") else "operator")
    return (task.get("goalStep") is not None and task["state"] == "paused"
            and run.get("status") == "review_rejected" and run.get("repairRevision") == task["revision"]
            and review.get("approved") is False and review.get("outputDigest") == run.get("outputDigest")
            and method == "operator" and not review.get("modelEvidence")
            and isinstance(review.get("reviewer"), str) and isinstance(review.get("evidence"), str)
            and bool(review["evidence"].strip()) and len(task.get("textAttemptHistory", [])) < limit)


def manual_repair_blocker(store, task, limit):
    if not manual_repair_due(task, limit):
        return "manual_repair_not_authorized_or_exhausted"
    blocker = launch_blocker(store, task)
    if blocker:
        return blocker
    if store._open_attention_for(task["id"]) or store._decision_pending(task["root"]):
        return "repair_attention_pending"
    root = store._task_ref(task["root"])
    goal = root["goalContract"]
    needed = 1 + sum(1 for node in active_plan_children(store, root)
                     if node["id"] != task["id"] and node["state"] not in ("completed", "cancelled")
                     and (not node.get("textExecution") or node["textExecution"].get("status") == "resource_waiting"))
    if goal["dispatchCount"] + needed > goal["contract"]["maxDispatches"]:
        return "insufficient_remaining_dispatches"
    return None


def step_context(store, task):
    step = task.get("goalStep")
    if step is None:
        return None
    root = store._task_ref(task["root"])
    goal = root.get("goalContract") or {}
    contract = goal.get("contract") or {}
    if (goal.get("version") != step.get("goalVersion") or goal.get("digest") != digest(contract)
            or goal.get("channelBriefDigest") != digest(store._channel_ref(root["channel_id"])["instructions"])
            or root["id"] != task["parent"] or goal.get("stepIds", {}).get(step.get("key")) != task["id"]):
        raise ValueError("goal contract mismatch")
    plan = next((s for s in contract["steps"] if s["key"] == step["key"]), None)
    if (plan is None or step.get("action") != plan["action"] or step.get("effort") != plan["effort"]
            or task["owner"] != plan["seat"] or task["instruction"] != plan["instruction"]
            or step.get("dependencyIds") != [goal["stepIds"][k] for k in plan["dependsOn"]]):
        raise ValueError("step authorization changed")
    dependencies = []
    dep_tasks = [store._task_ref(tid) for tid in step["dependencyIds"]]
    # 多依赖 accepted 合批一次 spawn（加速Rust12 真实面）；全部
    # 依赖先查后判的序差明标：后条查找/判定先于前条 root/
    # accepted 检查抛出（同为 ValueError/KeyError 拒绝方向，
    # launch_blocker 收敛同一 blocker），逐条检查文案与顺序
    # 本身不变。单依赖走原单判定，零依赖不 spawn。
    if len(dep_tasks) >= 2:
        accepted_values = judge_batch(
            [("accepted", dep) for dep in dep_tasks])
    else:
        accepted_values = [accepted(dep) for dep in dep_tasks]
    for tid, dep, dep_accepted in zip(
            step["dependencyIds"], dep_tasks, accepted_values):
        if dep["root"] != root["id"] or not dep_accepted:
            raise ValueError("dependency not accepted: " + tid)
        dependencies.append({"taskId": tid, "instruction": dep["instruction"], "output": dep["result"]})
    department = task["owner"].split(".")[0]
    files = {k:v for k,v in contract.get("contextFiles", {}).items()
             if k.split("/")[0] in (department, task["owner"], "shared")}
    return root, goal, {**({"contextFiles": files} if files else {}),
                         "version": goal["version"], "originalInput": contract["originalInput"],
                         "objective": contract["objective"], "boundaries": contract["boundaries"],
                         "acceptance": contract["acceptance"], "dependencies": dependencies,
                         **({"images": contract["images"]} if contract.get("images") else {})}


def launch_blocker(store, task, *, now=None, claiming=True):
    if task.get("goalContract") is not None:
        return "goal_root_not_executable"
    if task.get("goalStep") is None:
        return None
    try:
        root, goal, _ = step_context(store, task)
        if root["state"] not in ("queued", "waiting"):
            return "goal_not_active"
        now = time.time() if now is None else now
        if now >= goal["contract"]["expiresAt"]:
            return "goal_expired"
        if claiming and goal["dispatchCount"] >= goal["contract"]["maxDispatches"]:
            return "goal_dispatch_limit"
        run = task.get("textExecution") or {}
        if claiming and run.get("status") == "resource_waiting" and now < run.get("retryAfter", 0):
            return "resource_backoff"
    except (KeyError, TypeError, ValueError):
        return "goal_or_dependency_unverified"
    return None


# ---- Rust 单判定薄壳（加速Rust4集成，工部补写） ----
# 判定唯一来源 console-core goal-contract-check；本段只提取事实：
# permits 回调展开为允许的 [seat, action] 对（仅 steps 中 seat/action
# 为 str 且 action 在 TEXT_ACTIONS 内的对，回调异常按不允许 fail-closed；
# 生产 permits 为纯查表、无副作用，预查询不改变可观察行为）、值按矩阵
# enc 保类型编码（int/float 带 __pnum、tuple/dict 带标记、bool 不算 int）。
# 编码残余同矩阵：子类实例与基类不可区分、__other_type 值不保真、
# 孤立代理字符不可往返；生产输入为 JSON 域。validate 的 ok 值恒为
# true，false 按 malformed fail-closed；超 digit 上限大整数分块保真，
# 编码层 ValueError/RecursionError 收敛 unavailable/False 并记因
# （刑部审加速Rust4条件1返工）。
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("GOAL_CONTRACT_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "core-rust" / "target" / "release" / "console-core"


def _int_repr(v):
    """int 十进制 repr；超 Python digit 上限（默认 4300 位）时分块保真。

    str(v) 对 5000 位整数抛 digit-limit ValueError（刑部审加速Rust4
    条件1）；分块进制转换保真大整数，Rust 端按原判定口径收敛
    （expiresAt 超限 OverflowError、坏 limit 短路 False），不泄漏
    digit-limit 原文、也不降级 unavailable。
    """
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
    """保类型编码，与 scripts/matrix-goal-contract.py enc 逐字同口径。"""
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
    if isinstance(v, dict):
        return {"__dict": [[_encode(k), _encode(x)] for k, x in v.items()]}
    return {"__other_type": type(v).__name__}


def _permits_pairs(contract, permits):
    pairs, seen = [], set()
    steps = contract.get("steps") if isinstance(contract, dict) else None
    if not isinstance(steps, list):
        return pairs
    for step in steps:
        if not isinstance(step, dict):
            continue
        seat, action = step.get("seat"), step.get("action")
        if not isinstance(seat, str) or not isinstance(action, str):
            continue
        if action not in TEXT_ACTIONS or (seat, action) in seen:
            continue
        seen.add((seat, action))
        try:
            allowed = permits(seat, action)
        except Exception:
            allowed = False  # 回调异常 fail-closed 按不允许，不造绿
        if allowed:
            pairs.append([seat, action])
    return pairs


class _RustUnavailable(Exception):
    pass


def _rust_subprocess_env():
    """子进程最小 env：纯判定不需要任何 env，只留 PATH（加速
    Rust12 批量段同口径，单条一并收紧；密钥类键不继承）。"""
    path = os.environ.get("PATH")
    return {"PATH": path} if path else {}


def _run_goal_contract_rust(case, malformed_as_result=False):
    # malformed_as_result 仅 judge_batch 回滚路 opt-in：单条结构
    # 畸形 exit 2 还原为与 batch-check 逐条 malformed 同形
    # {status:malformed,error:<e>}（同 check_case Err，仅剥单条
    # 信封前缀），交共用逐条处理收敛，check_case 层畸形两路
    # 文案逐字一致；默认 False 单条调用方口径不变。
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    try:
        proc = subprocess.run(
            [str(binp), "goal-contract-check", "--stdin"],
            input=json.dumps({"cases": [case]}, ensure_ascii=False),
            capture_output=True, text=True, timeout=_RUST_TIMEOUT_SEC,
            env=_rust_subprocess_env())
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {exc}")
    except UnicodeDecodeError as exc:
        raise _RustUnavailable(f"malformed_output: invalid_utf8: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (malformed_as_result and proc.returncode == 2
            and isinstance(doc, dict) and doc.get("ok") is False
            and doc.get("code") == "malformed"
            and isinstance(doc.get("error"), str)
            and doc["error"].startswith("输入畸形: ")):
        return {"status": "malformed",
                "error": doc["error"][len("输入畸形: "):]}
    if proc.returncode != 0 or not isinstance(doc, dict) or doc.get("ok") is not True \
            or not isinstance(doc.get("results"), list) or len(doc["results"]) != 1:
        raise _RustUnavailable(f"rc={proc.returncode}: {str(doc)[:200]}")
    result = doc["results"][0]
    if not isinstance(result, dict) or result.get("status") not in ("ok", "error"):
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    if result["status"] == "ok" and type(result.get("value")) is not bool:
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    if result["status"] == "error" and (
            result.get("errorType") not in ("ValueError", "KeyError", "AttributeError", "TypeError", "OverflowError")
            or not isinstance(result.get("error"), str)):
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    return result


def _judge(case):
    """返回 Rust 判定 bool；语义异常按原类型抛出，通道故障抛 _RustUnavailable。"""
    global LAST_RUST_ERROR
    try:
        result = _run_goal_contract_rust(case)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise
    LAST_RUST_ERROR = None
    if result["status"] == "ok":
        return result["value"]
    msg = result["error"]
    exc_type = {"ValueError": ValueError, "KeyError": KeyError,
                "AttributeError": AttributeError, "TypeError": TypeError,
                "OverflowError": OverflowError}[result["errorType"]]
    if exc_type is KeyError and len(msg) >= 2 and msg[0] == "'" and msg[-1] == "'":
        msg = msg[1:-1]  # Rust 传 str(KeyError) 口径，还原键名免双重引号
    raise exc_type(msg)


def validate(contract, permits):
    """Rust 单判定；二进制故障/畸形 fail-closed 抛 ValueError，不回落造绿。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _validate_python(contract, permits)
    try:
        case = {"kind": "validate", "contract": _encode(contract),
                "permits": _permits_pairs(contract, permits)}
    except (RecursionError, ValueError) as exc:
        # 编码异常（循环结构/子类 digit-limit 等残余）收敛 unavailable，
        # 不泄漏编码层原文（刑部审加速Rust4条件1）
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        raise ValueError(f"goal contract check unavailable: {LAST_RUST_ERROR}")
    try:
        value = _judge(case)
        if value is not True:
            # validate 协议 ok 值恒为 true；false 是畸形结果，按
            # malformed 收敛不放行（刑部审加速Rust4条件1）
            raise _RustUnavailable(f"malformed_result: validate value is not true: {value!r}")
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise ValueError(f"goal contract check unavailable: {exc}")
    except (KeyError, AttributeError, TypeError) as exc:
        # validate 语义只应抛 ValueError；其余按 fail-closed 收敛
        raise ValueError(f"goal contract check unavailable: {type(exc).__name__}: {exc}")


def _bool_judge(case_factory, python_fn, *args):
    global LAST_RUST_ERROR
    if _rust_disabled():
        return python_fn(*args)
    try:
        case = case_factory()
    except (RecursionError, ValueError) as exc:
        # 编码异常收敛 False 并记因，不抛编码层原文（同 validate 口径）
        LAST_RUST_ERROR = f"encode_error: {type(exc).__name__}: {exc}"
        return False
    try:
        return _judge(case)
    except _RustUnavailable:
        return False


def allows_subscription(contract):
    """Rust 单判定；二进制故障 fail-closed 返回 False（不隐含订阅授权）。"""
    return _bool_judge(
        lambda: {"kind": "allows_subscription", "contract": _encode(contract)},
        _allows_subscription_python, contract)


def accepted(task):
    """Rust 单判定；二进制故障 fail-closed 返回 False。"""
    return _bool_judge(
        lambda: {"kind": "accepted", "task": _encode(task)},
        _accepted_python, task)


def repair_due(task, limit):
    """Rust 单判定；二进制故障 fail-closed 返回 False。"""
    return _bool_judge(
        lambda: {"kind": "repair_due", "task": _encode(task), "limit": _encode(limit)},
        _repair_due_python, task, limit)


def manual_repair_due(task, limit):
    """Rust 单判定；二进制故障 fail-closed 返回 False。"""
    return _bool_judge(
        lambda: {"kind": "manual_repair_due", "task": _encode(task), "limit": _encode(limit)},
        _manual_repair_due_python, task, limit)


# ---- 批量判定入口（加速Rust12，工部施工；GLM 周额度 0% 明标
# 降级零调用）----
# judge_batch(calls)：calls=[(kind, *args)]，kind 为五件判定名
# （validate(contract,permits)/allows_subscription(contract)/
# accepted(task)/repair_due(task,limit)/manual_repair_due(task,
# limit)），返回等长同序 value 列表（validate 的 value 恒 True，
# 同 Rust ok 值）。一次 spawn 走 console-core batch-check，判定
# 源与单条子命令共用 Rust goal_contract::check_case，信封/等长/
# 逐条形状校验共用 backend/batch_check.py（与 channel_tasks/
# issue_event 同一份，不复制三份）；信封篡改整批 fail-closed
# 不部分采信，逐条按本面模式收敛：validate 故障/畸形/假 ok
# （value 非 true）抛 ValueError unavailable，bool 四件故障/
# 畸形/假 ok（value 非 bool）返回 False 继续后条，语义异常按
# 原类型抛且首错后条不处理（validate 的非 ValueError 语义
# 异常按单条口径收敛 ValueError unavailable）——与逐条单判定
# 顺序等价。序差明标：全部 case 先建后 spawn（后条 encode 错
# 先于前条判定被发现，但按序处理时才收敛/抛出，位置不提前；
# permits 预查询同单条口径）。回滚：BATCH_RUST_CHECK=0 逐条
# 单 spawn 交错处理（性能降级明标，判定等价矩阵守，首错后条
# 不 spawn）；GOAL_CONTRACT_RUST_CHECK=0 纯 Python 逐条原判定
# 非等价降级明标。空批/超 512/未知 kind/参数个数错为编程
# 错误，spawn 前抛 ValueError 拒绝（空批不返回 []）。子进程
# env 仅 PATH、stdin 无 secret。真实面：step_context 多依赖
# accepted 合批（见该函数序差明标）；其余生产调用点多为单件
# 或短路依赖（盘点见施工报告），不硬批。
_BATCH_ERROR_TYPES = ("ValueError", "KeyError", "AttributeError",
                      "TypeError", "OverflowError")


def _load_batch_check():
    """按文件路径加载 backend/batch_check.py 共用信封 helper；
    加载失败返回 None，批量入口 fail-closed、单条不受影响。"""
    import importlib.util
    import sys
    name = "console_batch_check"
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    try:
        path = Path(__file__).resolve().parents[1] / "batch_check.py"
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        sys.modules.pop(name, None)
        return None


_batch_check = _load_batch_check()


def _batch_disabled():
    """批量回滚开关动态读 env；=0 时逐条单 spawn 性能降级明标。
    helper 缺失/损坏时直读 env（与 channel_tasks/issue_event 同型，
    加速Rust12刑部条件1返工）：部署缺 batch_check.py 时
    BATCH_RUST_CHECK=0 仍逐条单 spawn 等价回滚，未设回滚则整批
    fail-closed 不变。"""
    if _batch_check is not None:
        return _batch_check.batch_disabled()
    return os.environ.get("BATCH_RUST_CHECK", "").strip() == "0"


def _batch_spec(call):
    """(kind,*args) -> (mode, case_factory, python_fn)；编程错误
    抛 ValueError（spawn 前拒绝）。"""
    if not isinstance(call, (tuple, list)) or not call:
        raise ValueError(f"unknown_batch_kind: {call!r}")
    kind, args = call[0], tuple(call[1:])
    if kind == "validate" and len(args) == 2:
        contract, permits = args
        return ("validate",
                lambda: {"kind": "validate",
                         "contract": _encode(contract),
                         "permits": _permits_pairs(contract, permits)},
                lambda: (_validate_python(contract, permits), True)[1])
    if kind == "allows_subscription" and len(args) == 1:
        return ("bool",
                lambda: {"kind": kind, "contract": _encode(args[0])},
                lambda: _allows_subscription_python(args[0]))
    if kind == "accepted" and len(args) == 1:
        return ("bool",
                lambda: {"kind": kind, "task": _encode(args[0])},
                lambda: _accepted_python(args[0]))
    if kind in ("repair_due", "manual_repair_due") and len(args) == 2:
        python_fn = (_repair_due_python if kind == "repair_due"
                     else _manual_repair_due_python)
        return ("bool",
                lambda: {"kind": kind, "task": _encode(args[0]),
                         "limit": _encode(args[1])},
                lambda: python_fn(args[0], args[1]))
    raise ValueError(f"unknown_batch_kind: {kind!r}")


def _process_batch_outcome(mode, outcome):
    """逐条结果处理（批量/回滚共用）：outcome 为
    ("result",result)/("unavailable",msg)/("encode",msg)，
    按 validate/bool 模式收敛，语义异常原类型抛。"""
    global LAST_RUST_ERROR
    tag, payload = outcome
    if tag != "result":
        LAST_RUST_ERROR = payload
        if mode == "validate":
            raise ValueError(
                f"goal contract check unavailable: {payload}")
        return False
    result = payload
    if result["status"] == "malformed":
        LAST_RUST_ERROR = f"malformed_case: {result['error']}"[:200]
        if mode == "validate":
            raise ValueError(
                f"goal contract check unavailable: {LAST_RUST_ERROR}")
        return False
    if result["status"] == "error":
        LAST_RUST_ERROR = None
        msg = result["error"]
        exc_type = {"ValueError": ValueError, "KeyError": KeyError,
                    "AttributeError": AttributeError,
                    "TypeError": TypeError,
                    "OverflowError": OverflowError}[result["errorType"]]
        if mode == "validate" and exc_type is not ValueError:
            raise ValueError(
                "goal contract check unavailable: "
                f"{exc_type.__name__}: {msg}")
        if exc_type is KeyError and len(msg) >= 2 \
                and msg[0] == "'" and msg[-1] == "'":
            msg = msg[1:-1]
        raise exc_type(msg)
    value = result["value"]
    if type(value) is not bool or (mode == "validate"
                                   and value is not True):
        # 假 ok 造绿护栏：validate 的 ok 值恒 true、bool 件恒
        # bool，形状不符按 malformed 收敛不放行（同单条口径）
        LAST_RUST_ERROR = f"malformed_result: value {value!r}"[:200]
        if mode == "validate":
            raise ValueError(
                f"goal contract check unavailable: {LAST_RUST_ERROR}")
        return False
    LAST_RUST_ERROR = None
    return value


def judge_batch(calls):
    """批量判定入口，口径见上方批量段注释。"""
    global LAST_RUST_ERROR
    calls = list(calls)
    if not calls or len(calls) > 512:
        LAST_RUST_ERROR = f"batch_size_out_of_range: {len(calls)}"
        raise ValueError(
            f"goal contract check unavailable: {LAST_RUST_ERROR}")
    specs = [_batch_spec(call) for call in calls]
    if _rust_disabled():
        return [python_fn() for _mode, _factory, python_fn in specs]
    # 全部 case 先建（encode 错记为该条 outcome 按序收敛，
    # 不提前抛出、不污染他条）；其余条目一次 spawn 或回滚
    # 逐条交错 spawn 后立即处理。
    outcomes = [None] * len(specs)
    entries = []
    entry_index = []
    for i, (_mode, factory, _python_fn) in enumerate(specs):
        try:
            entries.append(("goal-contract", factory()))
            entry_index.append(i)
        except (RecursionError, ValueError) as exc:
            outcomes[i] = ("encode",
                           f"encode_error: {type(exc).__name__}: {exc}")
    values = [None] * len(specs)
    case_by_index = {i: case for i, (_check, case)
                     in zip(entry_index, entries)}
    if _batch_disabled():
        for i, (mode, _factory, _python_fn) in enumerate(specs):
            if outcomes[i] is not None:
                values[i] = _process_batch_outcome(mode, outcomes[i])
                continue
            case = case_by_index[i]
            try:
                result = _run_goal_contract_rust(
                    case, malformed_as_result=True)
                outcome = ("result", result)
            except _RustUnavailable as exc:
                outcome = ("unavailable", str(exc))
            values[i] = _process_batch_outcome(mode, outcome)
        return values
    if entries:
        if _batch_check is None:
            batch_outcome = ("unavailable", "batch_helper_missing")
            for i in entry_index:
                outcomes[i] = batch_outcome
        else:
            try:
                results = _batch_check.run_batch(
                    _console_core_bin(), entries, {"goal-contract"},
                    _BATCH_ERROR_TYPES, _RUST_TIMEOUT_SEC)
                for i, result in zip(entry_index, results):
                    outcomes[i] = ("result", result)
            except _batch_check.BatchUnavailable as exc:
                for i in entry_index:
                    outcomes[i] = ("unavailable", str(exc))
    for i, (mode, _factory, _python_fn) in enumerate(specs):
        values[i] = _process_batch_outcome(mode, outcomes[i])
    return values
