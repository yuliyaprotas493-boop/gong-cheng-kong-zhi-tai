"""Opt-in, bounded automatic revision proposals for a verified broken DAG.

Never infer authority from a timeout, resource wait, failed review or pause.
Only the existing planner may generate a proposal; applying it is separate.

判定单源为 Rust ``console-core goal-replan-check --stdin``
(backend/core-rust/src/goal_replan.rs, 加速Rust15-A): due() 全部
判定 (limit/state/expires/dispatch、digest 比对、records fence、
逐 child 字段比对与分类、cancelled/queued 非空与 decision、DAG
传递阻塞) 都在 Rust 分阶段 stage 判定。本模块只做事实提取与
回调惰性调用: 回调 (ancestry/digest/attention/accepted/
decision_pending) 可能抛且短路顺序敏感, 留 Python 在 stage 之间
按 oracle 顺序调用——早期 False 时后续回调不被调用, 回调异常
原样传播; 条件访问 (缺键/错类型等) 以 deferred exception 事实
送 Rust, 在对应短路点重抛并按 excId 还原原异常对象。额外字段
过滤不入 stdin (root/goal/children/records 只送判定字段,
instructions 正文不入 stdin 只送 digest 结果, channel_id 不送);
key 构造 (root id + planRevision) 与 records 成员/goalId 提取为
事实提取, fence 判定在 Rust。spawn 口径: head/digest/fence/
final 各 1 次 + 逐 child compare/classify 各 1 次, 早期 False
更少, 不双判定。原判定留 _due_python 作 oracle/回滚 (显式
GOAL_REPLAN_RUST_CHECK=0 纯 Python 降级非等价明标, 只许限时
应急, 恢复后立即切回, 先 cargo build --release)。fail-closed:
二进制缺失/超时/畸形/编码失败/假 ok 护栏拒绝时 due 返回 False
并记 LAST_RUST_ERROR, 绝不回落 Python 造绿 (不触发 replan
提议为安全方向)。结构护栏按可达性覆盖廉价必假/必抛/必
proceed 类别, 只拒与已提取 deferred 异常/单事实矛盾的
verdict, 真二进制 error 状态不经 guard 不误杀 (刑部条件1
返工逐 stage 列明): head——limit 非法必 false、limit 合法
且 state deferred 异常任何 ok 拒、state 不合法必 false (不
看 expires)、state 合法且 expires 异常任何 ok 拒、now/
expires 一数值一非数值必抛 TypeError 任何 ok 拒、数值已
过期必 false (不看 dispatch)、未过期已证且 dispatch/max
异常或一数值一非数值任何 ok 拒、数值 dispatch 类别必
false/proceed、proceed 且任一 head deferred 异常拒;
digest——brief deferred 异常任何 ok 拒、字符串相等类别必
proceed/false; fence——pending key 缺失/used>limit 必
false (used 超限时 reason 异常短路不抛, false 合法)、
pending 且 used<=limit 时 reason 异常任何 ok 拒/reason
不符必 false、proceed 且 reason 异常或不符拒、非 pending
key 在或 used>=limit 必 false (used 以已提取 goalIds/
rootId 计数, exotic goalId __eq__ 计数失败时 used 类别
跳过明标残余); child_compare——首项 ids deferred 异常
任何 ok 拒、need_attention 且任一 compare deferred 异常
拒 (false 可合法: 早期不符短路 later 缺键不抛);
child_classify——attention 真必 false、accepted 真必
accepted (缺 state/text 不误杀)、state deferred 异常任何
ok 拒、state 不在 queued/cancelled 必 false (不看 text)、
state 合法后 textExecution/history deferred 异常任何 ok
拒、text/history 真值必 false、双假必回 state 类别;
final——cancelled/queued 空或 decision 真必 false (不遍历
DAG)、可达遍历时 traversal 异常或任一 child id deferred
异常任何 ok 拒、queued child dependencyIds deferred 异常
任何 ok 拒、true 且 traversal/id 异常拒。语义级假 verdict
(字段比对假 need_attention、DAG 假 true 等需重演全判定者)
属二进制信任边界, guard 不重演全判定, 不宣称假 ok 全拦
(与 Rust13/Rust14 同口径)。子进程 env 仅 PATH,
stdin 无 secret。编码残余同 org 核: __other_type 值不保真、
子类与基类不可区分 (limit type is int 对 int 子类)、孤立代理
不可往返 (编码层 fail-closed)、nan 同一对象恒等捷径不保真;
生产输入为 JSON 域。now=None 时薄壳在 head 事实提取时取
time.time() (oracle 在 state 合法后才取, 仅时刻差); children
为一次性迭代器时 final 遍历按 oracle 语义为空, 自定义可重迭代
对象每轮遍历差异不保真。全量矩阵 scripts/matrix-goal-replan.py
(CI 跑 --quick)。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REASON = "Verified unattempted cancelled dependency blocks the remaining goal steps; propose a replacement plan without reactivating cancelled work."


def _due_python(store, root, goal, children, limit, gc, *, pending=False, now=None):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    if root["state"] not in ("queued", "waiting") or (time.time() if now is None else now) >= goal["contract"]["expiresAt"]:
        return False
    if goal["dispatchCount"] >= goal["contract"]["maxDispatches"]:
        return False
    store._require_unblocked_ancestry(root)
    if gc.digest(store.get_channel(root["channel_id"])["instructions"]) != goal["channelBriefDigest"]:
        return False
    records = store._data.get("goalReplanning", {})
    key = root["id"] + ":" + str(goal.get("planRevision", 1))
    used = sum(r.get("goalId") == root["id"] for r in records.values())
    if pending:
        if key not in records or used > limit or records[key].get("replanContext", {}).get("reason") != REASON:
            return False
    elif key in records or used >= limit:
        return False
    cancelled, queued, accepted = set(), set(), set()
    plans = {s["key"]: s for s in goal["contract"]["steps"]}
    ids = goal["stepIds"]
    for task in children:
        step = task["goalStep"]
        plan = plans[step["key"]]
        tid = task["id"]
        if (ids[step["key"]] != tid or task["root"] != root["id"] or task["parent"] != root["id"]
                or task["owner"] != plan["seat"] or task["instruction"] != plan["instruction"]
                or step["goalVersion"] != goal["version"] or step["action"] != plan["action"]
                or step["effort"] != plan["effort"] or step["dependencyIds"] != [ids[k] for k in plan["dependsOn"]]
                or store._open_attention_for(tid)):
            return False
        if gc.accepted(task):
            accepted.add(tid)
        elif task["state"] in ("queued", "cancelled") and not task.get("textExecution") and not task.get("textAttemptHistory"):
            (cancelled if task["state"] == "cancelled" else queued).add(tid)
        else:
            return False
    if not cancelled or not queued or store._decision_pending(root["id"]):
        return False
    # Every remaining step must be blocked by a verified cancellation, not
    # merely waiting for ordinary work. Traverse the actual authorized DAG.
    blocked = set(cancelled)
    while True:
        new = {t["id"] for t in children if t["id"] in queued and blocked.intersection(t["goalStep"]["dependencyIds"])}
        if new <= blocked:
            break
        blocked |= new
    return queued <= blocked


# ---- Rust 单判定薄壳（加速Rust15-A，工部施工） ----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2
_EXC_TYPES = {"ValueError": ValueError, "TypeError": TypeError,
              "AttributeError": AttributeError, "KeyError": KeyError,
              "IndexError": IndexError, "RuntimeError": RuntimeError}
_org = None


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("GOAL_REPLAN_RUST_CHECK", "").strip() == "0"


def _org_module():
    """复用 organization.py 的 _encode/_console_core_bin（同 enc
    口径不漂移）；goal_replan_policy 在 backend/orca、organization
    在 backend/collector，惰性导入并补路径，不改变本模块导入面。"""
    global _org
    if _org is None:
        try:
            import organization as org
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
            import organization as org
        _org = org
    return _org


class _Facts:
    """事实编码 + deferred exception 注册表（excId 还原原异常）。"""

    def __init__(self, org):
        self.org = org
        self.registry = []

    def value(self, v):
        try:
            return {"v": self.org._encode(v)}
        except (RecursionError, ValueError) as exc:
            raise _RustUnavailable(
                f"encode_error: {type(exc).__name__}: {exc}")

    def encode_list(self, items):
        try:
            return [self.org._encode(x) for x in items]
        except (RecursionError, ValueError) as exc:
            raise _RustUnavailable(
                f"encode_error: {type(exc).__name__}: {exc}")

    def deferred(self, fn):
        """条件访问: 成功送值, 抛 Exception 送 deferred 事实并
        返回 (fact, value, exc) 三元组供护栏类别判断。"""
        try:
            v = fn()
        except Exception as exc:  # noqa: BLE001 - 原样登记待重抛
            self.registry.append(exc)
            return ({"excId": len(self.registry) - 1,
                     "excType": type(exc).__name__, "excMsg": str(exc)},
                    None, exc)
        return self.value(v), v, None


def _judge(org, facts, case, guard):
    """单 stage spawn Rust 判定；语义异常原对象/原类型抛，故障抛
    _RustUnavailable（due 收敛 False fail-closed）。guard(value)
    结构护栏：必假/必抛/必 proceed 类别不对抛 _RustUnavailable
    不采信假 verdict。"""
    binp = org._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "goal-replan-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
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
        exc_id = result.get("excId")
        if type(exc_id) is int and 0 <= exc_id < len(facts.registry):
            raise facts.registry[exc_id]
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
    guard(value)
    return value


def _guard_must(value, expected, why):
    if value != expected:
        raise _RustUnavailable(
            f"malformed_result: {why} verdict {value!r} != {expected!r}")


def _numeric(v):
    return type(v) in (int, float, bool)


def _reject(why):
    raise _RustUnavailable(f"malformed_result: {why}")


def _truthy_or_none(v):
    try:
        return bool(v)
    except Exception:  # noqa: BLE001 - exotic __bool__ 类别未知
        return None


def _eq_or_none(a, b):
    try:
        return bool(a == b)
    except Exception:  # noqa: BLE001 - exotic __eq__ 类别未知
        return None


def due(store, root, goal, children, limit, gc, *, pending=False, now=None):
    """Rust 分阶段单判定；回调按 oracle 顺序惰性调用，语义异常
    原样传播，判定故障 fail-closed 返回 False。回滚
    GOAL_REPLAN_RUST_CHECK=0 纯 Python 降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _due_python(store, root, goal, children, limit, gc,
                           pending=pending, now=now)
    try:
        org = _org_module()
    except Exception as exc:  # noqa: BLE001 - 导入故障 fail-closed
        LAST_RUST_ERROR = f"org_import_error: {type(exc).__name__}: {exc}"
        return False
    facts = _Facts(org)
    try:
        result = _due_rust(org, facts, store, root, goal, children,
                           limit, gc, pending=pending, now=now)
    except _RustUnavailable as exc:
        # 编码层异常已在 _Facts/_judge 内收敛为 _RustUnavailable；
        # 回调/deferred 的语义异常（含 ValueError）不在此捕获，
        # 原样传播与 oracle 一致。
        LAST_RUST_ERROR = str(exc)
        return False
    LAST_RUST_ERROR = None
    return result


def _due_rust(org, facts, store, root, goal, children, limit, gc,
              *, pending, now):
    # ---- head: limit/state/expires/dispatch（无回调） ----
    state_fact, state_val, state_exc = facts.deferred(lambda: root["state"])
    now_val = time.time() if now is None else now
    expires_fact, expires_val, expires_exc = facts.deferred(
        lambda: goal["contract"]["expiresAt"])
    dispatch_fact, dispatch_val, dispatch_exc = facts.deferred(
        lambda: goal["dispatchCount"])
    max_fact, max_val, max_exc = facts.deferred(
        lambda: goal["contract"]["maxDispatches"])

    def head_guard(value):
        # 按 oracle 可达性: limit 非法不看 state; state 不合法
        # 不看 expires; 已过期不看 dispatch。已达访问点的
        # deferred 异常/必抛类型类别与任何 ok verdict 矛盾。
        if value not in ("false", "proceed"):
            raise _RustUnavailable(f"malformed_result: head verdict {value!r}")
        if type(limit) is not int or not 1 <= limit <= 3:
            _guard_must(value, "false", "invalid limit must false")
            return
        if state_exc is not None:
            _reject("root state deferred exc must raise")
        if state_val not in ("queued", "waiting"):
            _guard_must(value, "false", "bad root state must false")
            return
        if expires_exc is not None:
            _reject("expires deferred exc must raise")
        if _numeric(now_val) != _numeric(expires_val):
            _reject("now/expires numeric mismatch must raise TypeError")
        if _numeric(now_val) and _numeric(expires_val):
            if now_val >= expires_val:
                _guard_must(value, "false", "expired must false")
                return
            # 未过期已证 (含 NaN 比较为假): dispatch 访问可达
            if dispatch_exc is not None or max_exc is not None:
                _reject("dispatch/max deferred exc must raise")
            if _numeric(dispatch_val) != _numeric(max_val):
                _reject("dispatch/max numeric mismatch must raise TypeError")
            if _numeric(dispatch_val) and _numeric(max_val):
                _guard_must(
                    value,
                    "false" if dispatch_val >= max_val else "proceed",
                    "numeric dispatch category")
                return
        if value == "proceed" and (state_exc is not None
                                   or expires_exc is not None
                                   or dispatch_exc is not None
                                   or max_exc is not None):
            _reject("proceed with head deferred exc")

    verdict = _judge(org, facts, {
        "kind": "due_stage", "stage": "head",
        "limit": facts.value(limit), "rootState": state_fact,
        "now": facts.value(now_val), "expiresAt": expires_fact,
        "dispatchCount": dispatch_fact, "maxDispatches": max_fact,
    }, head_guard)
    if verdict == "false":
        return False

    # ---- ancestry 回调（可能抛，原样传播） ----
    store._require_unblocked_ancestry(root)

    # ---- digest 回调链 + brief 比对 ----
    digest_val = gc.digest(store.get_channel(root["channel_id"])["instructions"])
    brief_fact, brief_val, brief_exc = facts.deferred(
        lambda: goal["channelBriefDigest"])

    def digest_guard(value):
        if value not in ("false", "proceed"):
            raise _RustUnavailable(f"malformed_result: digest verdict {value!r}")
        if brief_exc is not None:
            _reject("brief deferred exc must raise")
        if isinstance(digest_val, str) and isinstance(brief_val, str):
            _guard_must(value, "proceed" if digest_val == brief_val else "false",
                        "digest string category")

    verdict = _judge(org, facts, {
        "kind": "due_stage", "stage": "digest",
        "digest": facts.value(digest_val), "briefDigest": brief_fact,
    }, digest_guard)
    if verdict == "false":
        return False

    # ---- records fence ----
    records = store._data.get("goalReplanning", {})
    root_id_val = root["id"]
    key = root_id_val + ":" + str(goal.get("planRevision", 1))
    goal_ids = [r.get("goalId") for r in records.values()]
    key_in = key in records
    record_keys = list(records.keys())
    pending_bool = bool(pending)
    try:
        used_val = sum(1 for g in goal_ids if g == root_id_val)
    except Exception:  # noqa: BLE001 - exotic goalId __eq__ 残余
        used_val = None
    if pending and key_in:
        reason_fact, reason_val, reason_exc = facts.deferred(
            lambda: records[key].get("replanContext", {}).get("reason"))
    else:
        reason_fact, reason_val, reason_exc = facts.value(None), None, None

    def fence_guard(value):
        # pending: key 缺失/used>limit 短路不看 reason (false
        # 合法); used<=limit 已证时 reason 访问可达, 异常必抛
        # /不符必 false。used 计数失败 (exotic __eq__) 时只守
        # proceed 与 reason 异常/不符矛盾, 不误杀 false。
        if value not in ("false", "proceed"):
            raise _RustUnavailable(f"malformed_result: fence verdict {value!r}")
        if pending_bool:
            if not key_in:
                _guard_must(value, "false", "pending key absent must false")
            elif used_val is not None and used_val > limit:
                _guard_must(value, "false", "pending used over limit must false")
            elif reason_exc is not None:
                if used_val is not None:
                    _reject("pending reason deferred exc must raise")
                if value == "proceed":
                    _reject("proceed with pending reason deferred exc")
            elif _eq_or_none(reason_val, REASON) is False:
                _guard_must(value, "false", "pending reason mismatch must false")
        else:
            if key_in:
                _guard_must(value, "false", "nonpending key present must false")
            elif used_val is not None and used_val >= limit:
                _guard_must(value, "false",
                            "nonpending used at/over limit must false")
        if value == "proceed" and reason_exc is not None:
            _reject("proceed with reason deferred exc")

    verdict = _judge(org, facts, {
        "kind": "due_stage", "stage": "fence",
        "pending": facts.value(pending), "limit": facts.value(limit),
        "rootId": facts.value(root["id"]),
        "goalIds": facts.encode_list(goal_ids),
        "recordKeys": facts.encode_list(record_keys),
        "key": facts.value(key), "reason": reason_fact,
    }, fence_guard)
    if verdict == "false":
        return False

    # ---- 逐 child 比对/分类（attention/accepted 回调惰性） ----
    cancelled, queued, accepted = set(), set(), set()
    plans = {s["key"]: s for s in goal["contract"]["steps"]}
    ids = goal["stepIds"]
    for task in children:
        step = task["goalStep"]
        plan = plans[step["key"]]
        tid = task["id"]
        step_key = step["key"]
        ids_fact, _, ids_exc = facts.deferred(lambda: ids[step_key])
        compare_excs = [ids_exc] if ids_exc is not None else []

        def cfact(fn):
            fact, _, exc = facts.deferred(fn)
            if exc is not None:
                compare_excs.append(exc)
            return fact

        compare_case = {
            "kind": "due_stage", "stage": "child_compare",
            "idsStepKey": ids_fact, "tid": facts.value(tid),
            "taskRoot": cfact(lambda: task["root"]),
            "rootId": cfact(lambda: root["id"]),
            "taskParent": cfact(lambda: task["parent"]),
            "taskOwner": cfact(lambda: task["owner"]),
            "planSeat": cfact(lambda: plan["seat"]),
            "taskInstruction": cfact(lambda: task["instruction"]),
            "planInstruction": cfact(lambda: plan["instruction"]),
            "stepGoalVersion": cfact(lambda: step["goalVersion"]),
            "goalVersion": cfact(lambda: goal["version"]),
            "stepAction": cfact(lambda: step["action"]),
            "planAction": cfact(lambda: plan["action"]),
            "stepEffort": cfact(lambda: step["effort"]),
            "planEffort": cfact(lambda: plan["effort"]),
            "stepDependencyIds": cfact(lambda: step["dependencyIds"]),
            "planDependencyIds": cfact(
                lambda: [ids[k] for k in plan["dependsOn"]]),
        }

        def compare_guard(value, ids_exc=ids_exc,
                          compare_excs=tuple(compare_excs)):
            # need_attention 声称九项全等已达 attention, 任一
            # deferred 异常与之矛盾; false 可为早期不符短路
            # (later 缺键不抛) 不误杀, 唯首项 ids 必抛。
            if value not in ("false", "need_attention"):
                raise _RustUnavailable(
                    f"malformed_result: compare verdict {value!r}")
            if ids_exc is not None:
                _reject("first deferred exc must raise")
            if value == "need_attention" and compare_excs:
                _reject("need_attention with compare deferred exc")

        verdict = _judge(org, facts, compare_case, compare_guard)
        if verdict == "false":
            return False

        attention_val = store._open_attention_for(tid)
        if attention_val:
            classify_case = {
                "kind": "due_stage", "stage": "child_classify",
                "attention": facts.value(attention_val),
                "accepted": facts.value(None), "state": facts.value(None),
                "textExecution": facts.value(None),
                "textAttemptHistory": facts.value(None),
            }
            accepted_val = None
            state_val_c, state_exc_c = None, None
            text_val_c, text_exc_c = None, None
            hist_val_c, hist_exc_c = None, None
        else:
            accepted_val = gc.accepted(task)
            state_fact_c, state_val_c, state_exc_c = facts.deferred(
                lambda: task["state"])
            text_fact_c, text_val_c, text_exc_c = facts.deferred(
                lambda: task.get("textExecution"))
            hist_fact_c, hist_val_c, hist_exc_c = facts.deferred(
                lambda: task.get("textAttemptHistory"))
            classify_case = {
                "kind": "due_stage", "stage": "child_classify",
                "attention": facts.value(attention_val),
                "accepted": facts.value(accepted_val),
                "state": state_fact_c,
                "textExecution": text_fact_c,
                "textAttemptHistory": hist_fact_c,
            }

        def classify_guard(value, attention_val=attention_val,
                           accepted_val=accepted_val,
                           state_val_c=state_val_c, state_exc_c=state_exc_c,
                           text_val_c=text_val_c, text_exc_c=text_exc_c,
                           hist_val_c=hist_val_c, hist_exc_c=hist_exc_c):
            # attention/accepted 短路不看 state/text (缺键不
            # 误杀); 其后 state 访问可达必抛, state 合法后
            # text 访问可达, text 假后 history 访问可达。
            if value not in ("false", "accepted", "queued", "cancelled"):
                raise _RustUnavailable(
                    f"malformed_result: classify verdict {value!r}")
            if attention_val:
                _guard_must(value, "false", "attention must false")
                return
            if accepted_val:
                _guard_must(value, "accepted", "accepted must accepted")
                return
            if state_exc_c is not None:
                _reject("child state deferred exc must raise")
            if state_val_c not in ("queued", "cancelled"):
                _guard_must(value, "false", "bad child state must false")
                return
            if text_exc_c is not None:
                _reject("textExecution deferred exc must raise")
            text_truthy = _truthy_or_none(text_val_c)
            if text_truthy is None:
                _reject("textExecution truthiness must raise")
            if text_truthy:
                _guard_must(value, "false", "textExecution truthy must false")
                return
            if hist_exc_c is not None:
                _reject("textAttemptHistory deferred exc must raise")
            hist_truthy = _truthy_or_none(hist_val_c)
            if hist_truthy is None:
                _reject("textAttemptHistory truthiness must raise")
            if hist_truthy:
                _guard_must(value, "false",
                            "textAttemptHistory truthy must false")
                return
            _guard_must(value, state_val_c, "clean classify must state")

        verdict = _judge(org, facts, classify_case, classify_guard)
        if verdict == "false":
            return False
        if verdict == "accepted":
            accepted.add(tid)
        elif verdict == "cancelled":
            cancelled.add(tid)
        else:
            queued.add(tid)

    # ---- final: 非空/decision 回调/DAG 传递阻塞 ----
    if cancelled and queued:
        decision_val = store._decision_pending(root["id"])
    else:
        decision_val = None
    try:
        traversal = list(children)
        traversal_exc = None
    except Exception as exc:  # noqa: BLE001 - deferred 到遍历点
        traversal, traversal_exc = None, exc
    if traversal_exc is not None:
        facts.registry.append(traversal_exc)
        child_facts = [{
            "id": {"excId": len(facts.registry) - 1,
                   "excType": type(traversal_exc).__name__,
                   "excMsg": str(traversal_exc)},
            "dependencyIds": facts.value([]),
        }]
        final_child_excs = []
    else:
        child_facts = []
        final_child_excs = []
        for t in traversal:
            id_fact, id_val, id_exc = facts.deferred(lambda t=t: t["id"])
            dep_fact, _, dep_exc = facts.deferred(
                lambda t=t: t["goalStep"]["dependencyIds"])
            child_facts.append({"id": id_fact, "dependencyIds": dep_fact})
            final_child_excs.append((id_val, id_exc, dep_exc))

    def final_guard(value):
        # 空集/decision 短路不遍历 DAG (traversal/id 异常
        # false 合法); 可达遍历时 traversal/child id 访问
        # 必抛, queued child 的 dependencyIds 访问必抛。
        if value not in ("true", "false"):
            raise _RustUnavailable(f"malformed_result: final verdict {value!r}")
        if not cancelled or not queued:
            _guard_must(value, "false", "empty cancelled/queued must false")
            return
        if decision_val:
            _guard_must(value, "false", "decision pending must false")
            return
        if traversal_exc is not None:
            _reject("final traversal exc must raise")
        for id_val, id_exc, dep_exc in final_child_excs:
            if id_exc is not None:
                _reject("final child id deferred exc must raise")
            if dep_exc is not None:
                try:
                    id_queued = id_val in queued
                except Exception:  # noqa: BLE001 - exotic id 类别未知
                    id_queued = False
                if id_queued:
                    _reject("queued child dependencyIds deferred exc "
                            "must raise")
        if value == "true" and (traversal_exc is not None or any(
                id_exc is not None
                for _, id_exc, _ in final_child_excs)):
            _reject("true with final traversal/id deferred exc")

    verdict = _judge(org, facts, {
        "kind": "due_stage", "stage": "final",
        "cancelled": facts.encode_list(cancelled),
        "queued": facts.encode_list(queued),
        "decisionPending": facts.value(decision_val),
        "children": child_facts,
    }, final_guard)
    return verdict == "true"
