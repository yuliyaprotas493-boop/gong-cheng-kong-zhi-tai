#!/usr/bin/env python3
"""goal_replan_policy.due 判定矩阵: Rust goal-replan-check 分阶段
单判定 vs Python oracle（加速Rust15-A，工部施工；GLM 周额度 0%
明标降级零调用，MiniMax+DeepSeek 真派用例/审查核后集成，证据
见前端证据文件）。

背景: backend/orca/goal_replan_policy.py due() 判定核迁 Rust
console-core goal-replan-check --stdin 分阶段 stage 判定
(head/digest/fence/child_compare/child_classify/final)，回调
(ancestry/digest/attention/accepted/decision_pending) 留 Python
薄壳在 stage 之间按 oracle 顺序惰性调用，条件访问以 deferred
exception 事实在对应短路点重抛并还原原异常；原判定留
_due_python 作 oracle/回滚 (GOAL_REPLAN_RUST_CHECK=0 纯 Python
降级非等价明标)。本矩阵验:
1. 等价: 多形状 case 池 (limit bool/float/边界、root state、
   expires/dispatch 数值与不可比类型、ancestry/digest/attention/
   accepted/decision 回调抛错与短路、records fence pending/
   非 pending/used 边界/planRevision 形状/reason、逐 child 字段
   不符与缺键、accepted/queued/cancelled 分类与 textExecution、
   DAG 菱形/分叉/多根/孤立/自环/环/accepted 中间节点、畸形
   root/goal/children/records/steps) 公共名 (Rust) 与 oracle
   结果/异常类型/文案逐字一致，且回调调用日志序列逐字一致
   (早期 False 后续回调不得调用)。
2. 回滚: GOAL_REPLAN_RUST_CHECK=0 与 oracle 一致 (纯 Python
   降级非等价明标)。
3. fail-closed: 二进制缺失/假二进制畸形输出/假 verdict 造绿
   时 due 返回 False 不回落造绿且 LAST_RUST_ERROR 非空；假
   false 不造绿照 False。含智能假二进制档 (各 stage 造绿:
   head/digest/fence proceed、compare need_attention、
   classify 按 state 回 cancelled/queued、final true) 逐
   stage 必拒类别: root 缺 state/goal 缺 brief/child 缺
   owner (非首项)/plan 缺 seat/classify 缺 state/pending
   reason 异常或不符/pending used 超限/非 pending used
   达限或超限/textExecution/textAttemptHistory 真值或
   访问异常/expires 字符串/now 字符串/dispatch/max/expires
   缺键/dispatch 类型不符/final traversal 异常/child id
   缺失。合法短路不误杀档真二进制对照 oracle 且
   LAST_RUST_ERROR 为空: limit 非法+缺 state、state 不合
   法+缺 expires、expired+dispatch 缺键、compare 早期不符
   +later 缺键、accepted 缺 state (due True)、pending
   used 超限+reason 异常、decision 真/空 cancelled 时
   final traversal 异常。语义级假 verdict (字段比对假
   need_attention、DAG 假 true) 属二进制信任边界，本矩阵
   不宣称全拦。
4. capture: 子进程 env 仅 PATH；stdin 无额外字段 marker
   (root/goal/child/record 额外字段、instructions 正文、
   channel_id)，且判定结果与 oracle 一致。
5. 畸形 stdin 直连 goal-replan-check exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标: __other_type 值不保真 (bytes/生成器等非 JSON 域
不入池，children 生成器仅验 final 遍历为空语义)、子类与基类
不可区分、孤立代理不可往返、nan 同一对象恒等捷径不保真
(nan 数值比较入池、恒等不入池)。
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "collector"))
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import goal_replan_policy as policy

fails = []
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = Path(os.environ.get("CONSOLE_CORE_BIN", "").strip()).expanduser() \
    if os.environ.get("CONSOLE_CORE_BIN", "").strip() \
    else ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


class _TextExcDict(dict):
    """textExecution/history 访问抛错的 child (classify deferred)。"""

    def get(self, key, default=None):
        if key in ("textExecution", "textAttemptHistory"):
            raise RuntimeError("text boom")
        return super().get(key, default)


class _SecondIter:
    """首轮正常、次轮 (final 遍历) 换内容或抛错的 children。"""

    def __init__(self, first, second=None, exc=None):
        self.first, self.second, self.exc, self.count = first, second, exc, 0

    def __iter__(self):
        self.count += 1
        if self.count == 1:
            return iter(self.first)
        if self.exc is not None:
            raise self.exc
        return iter(self.second)


def check(label, expected, got):
    if expected != got:
        fails.append(label)
        if len(fails) <= 20:
            print("MISMATCH", label, "expected=", repr(expected)[:400],
                  "got=", repr(got)[:400])


def base():
    """合法基线: cancel 已取消阻塞 dep/tail 队列链，due=True。"""
    steps = [
        dict(key="cancel", seat="bing.1", instruction="cancel",
             action="research", effort="min", dependsOn=[]),
        dict(key="dep", seat="bing.1", instruction="dep",
             action="research", effort="min", dependsOn=["cancel"]),
        dict(key="tail", seat="bing.1", instruction="tail",
             action="research", effort="min", dependsOn=["dep"]),
    ]
    goal = {"version": 1, "channelBriefDigest": "brief", "dispatchCount": 0,
            "stepIds": {"cancel": "cancel", "dep": "dep", "tail": "tail"},
            "contract": {"expiresAt": 99999, "maxDispatches": 4,
                         "steps": steps}}
    root = {"id": "a", "channel_id": "c", "state": "waiting"}
    children = [
        dict(id="cancel", root="a", parent="a", owner="bing.1",
             instruction="cancel", state="cancelled",
             goalStep=dict(key="cancel", goalVersion=1, action="research",
                           effort="min", dependencyIds=[])),
        dict(id="dep", root="a", parent="a", owner="bing.1",
             instruction="dep", state="queued",
             goalStep=dict(key="dep", goalVersion=1, action="research",
                           effort="min", dependencyIds=["cancel"])),
        dict(id="tail", root="a", parent="a", owner="bing.1",
             instruction="tail", state="queued",
             goalStep=dict(key="tail", goalVersion=1, action="research",
                           effort="min", dependencyIds=["dep"])),
    ]
    return {"root": root, "goal": goal, "children": children, "limit": 1,
            "pending": False, "now": 1000, "records": {},
            "data": None, "ancestry_exc": None, "channel": {"instructions": "brief"},
            "channel_exc": None, "digest_exc": None, "digest_fn": None,
            "attention": {}, "attention_exc": None,
            "accepted_exc": None, "accepted_fn": None,
            "decision": False, "decision_exc": None,
            "store_missing": (), "gc_missing": ()}


def build(spec):
    """由 spec 造新鲜 (store, root, goal, children, limit, gc,
    pending, now, log)；回调写日志并按 spec 抛错/返回值。"""
    spec = copy.deepcopy(spec)
    log = []

    def ancestry(root):
        log.append(("ancestry", root.get("id") if isinstance(root, dict) else type(root).__name__))
        if spec["ancestry_exc"]:
            raise spec["ancestry_exc"]

    def get_channel(cid):
        log.append(("get_channel", repr(cid)))
        if spec["channel_exc"]:
            raise spec["channel_exc"]
        return spec["channel"]

    def digest(text):
        log.append(("digest", repr(text)[:60]))
        if spec["digest_exc"]:
            raise spec["digest_exc"]
        if spec["digest_fn"]:
            return spec["digest_fn"](text)
        return text

    def attention(tid):
        log.append(("attention", repr(tid)))
        if spec["attention_exc"]:
            raise spec["attention_exc"]
        return spec["attention"].get(tid, False)

    def accepted(task):
        log.append(("accepted", repr(task.get("id")) if isinstance(task, dict) else "?"))
        if spec["accepted_exc"]:
            raise spec["accepted_exc"]
        if spec["accepted_fn"]:
            return spec["accepted_fn"](task)
        return isinstance(task, dict) and task.get("state") == "completed"

    def decision(rid):
        log.append(("decision", repr(rid)))
        if spec["decision_exc"]:
            raise spec["decision_exc"]
        return spec["decision"]

    data = spec["data"] if spec["data"] is not None else {"goalReplanning": spec["records"]}
    store = SimpleNamespace(
        _data=data, _require_unblocked_ancestry=ancestry,
        get_channel=get_channel, _open_attention_for=attention,
        _decision_pending=decision)
    gc = SimpleNamespace(digest=digest, accepted=accepted)
    for name in spec["store_missing"]:
        delattr(store, name)
    for name in spec["gc_missing"]:
        delattr(gc, name)
    return (store, spec["root"], spec["goal"], spec["children"],
            spec["limit"], gc, spec["pending"], spec["now"], log)


def run(fn, spec):
    store, root, goal, children, limit, gc, pending, now, log = build(spec)
    try:
        return ("ok", fn(store, root, goal, children, limit, gc,
                         pending=pending, now=now), log)
    except Exception as e:  # noqa: BLE001 - 矩阵比对异常形状
        return ("exc", type(e).__name__, str(e), log)


def pool_cases():
    cases = []

    def add(label, mutate=None, **kw):
        spec = base()
        spec.update(kw)
        if mutate:
            mutate(spec)
        cases.append((label, spec))

    add("base-true")
    add("base-pending-no-record", pending=True)
    # limit 形状与边界
    for v in (0, 2, 3, 4, -1, True, False, 1.0, "1", None, [1], 10 ** 30):
        add(f"limit-{v!r}", limit=v)
    # root state / 形状
    for v in ("queued", "paused", "running", "failed", None, 1, ["queued"], ""):
        add(f"state-{v!r}", lambda s, v=v: s["root"].update(state=v))
    add("root-missing-state", lambda s: s["root"].pop("state"))
    add("root-list", root=["waiting"])
    add("root-none", root=None)
    add("root-str", root="waiting")
    add("root-missing-id", lambda s: s["root"].pop("id"))
    add("root-missing-channel", lambda s: s["root"].pop("channel_id"))
    add("root-id-int", lambda s: s["root"].update(id=7))
    # expires / now / dispatch
    for now, exp in ((99999, 99999), (100000, 99999), (0, 1), (1.5, 2),
                     (float("nan"), 99999), (1000, float("inf"))):
        add(f"expiry-{now}-{exp}",
            lambda s, e=exp: s["goal"]["contract"].update(expiresAt=e), now=now)
    for exp in ("99999", None, [99999], {"x": 1}, True):
        add(f"expires-type-{exp!r}",
            lambda s, e=exp: s["goal"]["contract"].update(expiresAt=e))
    add("now-str", now="1000")
    add("now-none-far-expiry", now=None,
        mutate=lambda s: s["goal"]["contract"].update(expiresAt=10 ** 12))
    for dc, mx in ((4, 4), (5, 4), (3, 4), (0, 0), (True, 4), (1.0, 4)):
        add(f"dispatch-{dc}-{mx}",
            lambda s, d=dc, m=mx: (s["goal"].update(dispatchCount=d),
                                    s["goal"]["contract"].update(maxDispatches=m)))
    for dc in ("0", None, [0]):
        add(f"dispatch-type-{dc!r}",
            lambda s, d=dc: s["goal"].update(dispatchCount=d))
    add("goal-missing-contract", lambda s: s["goal"].pop("contract"))
    add("goal-missing-dispatch", lambda s: s["goal"].pop("dispatchCount"))
    add("goal-missing-brief", lambda s: s["goal"].pop("channelBriefDigest"))
    add("goal-missing-version", lambda s: s["goal"].pop("version"))
    add("goal-missing-stepids", lambda s: s["goal"].pop("stepIds"))
    add("contract-list", lambda s: s["goal"].update(contract=[]))
    add("contract-missing-expires",
        lambda s: s["goal"]["contract"].pop("expiresAt"))
    add("contract-missing-max",
        lambda s: s["goal"]["contract"].pop("maxDispatches"))
    add("contract-missing-steps",
        lambda s: s["goal"]["contract"].pop("steps"))
    add("steps-dict", lambda s: s["goal"]["contract"].update(steps={}))
    add("step-non-dict",
        lambda s: s["goal"]["contract"]["steps"].__setitem__(0, "cancel"))
    add("step-missing-key",
        lambda s: s["goal"]["contract"]["steps"][0].pop("key"))
    # ancestry / channel / digest 回调
    add("ancestry-raises-value", ancestry_exc=ValueError("blocked ancestry"))
    add("ancestry-raises-runtime", ancestry_exc=RuntimeError("ancestry boom"))
    add("ancestry-missing", store_missing=("_require_unblocked_ancestry",))
    add("channel-raises", channel_exc=KeyError("c"))
    add("channel-missing-instructions", channel={})
    add("channel-non-dict", channel="brief")
    add("channel-none", channel=None)
    add("digest-raises", digest_exc=ValueError("digest boom"))
    add("digest-mismatch", channel={"instructions": "other"})
    add("digest-non-str-match",
        mutate=lambda s: s["goal"].update(channelBriefDigest=42),
        digest_fn=lambda text: 42)
    add("digest-non-str-mismatch", digest_fn=lambda text: 42)
    add("get-channel-missing", store_missing=("get_channel",))
    add("digest-missing", gc_missing=("digest",))
    # 早期 False 不得调用回调 (日志比对 + 回调抛错不触发)
    add("early-limit-no-callback", limit=0,
        ancestry_exc=ValueError("must not raise"))
    add("early-state-no-callback",
        mutate=lambda s: s["root"].update(state="paused"),
        ancestry_exc=ValueError("must not raise"))
    add("early-expired-no-callback", now=10 ** 9,
        ancestry_exc=ValueError("must not raise"))
    add("early-dispatch-no-callback",
        mutate=lambda s: s["goal"].update(dispatchCount=4),
        ancestry_exc=ValueError("must not raise"))
    add("digest-mismatch-no-attention", channel={"instructions": "x"},
        attention_exc=ValueError("must not raise"))
    # records fence
    add("records-key-present-nonpending",
        records={"a:1": {"goalId": "a", "replanContext": {"reason": policy.REASON}}})
    add("records-key-present-pending", pending=True,
        records={"a:1": {"goalId": "a", "replanContext": {"reason": policy.REASON}}})
    add("records-pending-reason-mismatch", pending=True,
        records={"a:1": {"goalId": "a", "replanContext": {"reason": "no"}}})
    add("records-pending-reason-missing", pending=True,
        records={"a:1": {"goalId": "a"}})
    add("records-pending-context-non-dict", pending=True,
        records={"a:1": {"goalId": "a", "replanContext": "x"}})
    add("records-pending-record-non-dict", pending=True,
        records={"a:1": "x"})
    add("records-used-eq-limit-nonpending", limit=1,
        records={"b:1": {"goalId": "a"}})
    add("records-used-eq-limit-pending-other-key", limit=1, pending=True,
        records={"b:1": {"goalId": "a"}})
    add("records-used-over-limit-pending", limit=1, pending=True,
        records={"a:1": {"goalId": "a", "replanContext": {"reason": policy.REASON}},
                 "b:1": {"goalId": "a"}})
    add("records-used-under-limit3", limit=3,
        records={"b:1": {"goalId": "a"}, "c:1": {"goalId": "a"}})
    add("records-other-goal-not-counted",
        records={"b:1": {"goalId": "b"}, "c:1": {"goalId": "c"}})
    add("records-goalid-missing", records={"b:1": {}})
    add("records-non-dict-list", records=[])
    add("records-non-dict-str", records="x")
    add("records-record-non-dict-used", records={"b:1": "x"})
    add("data-missing-replanning", data={})
    add("data-non-dict", data=[])
    add("data-none", data=None, records={})
    for rev in (2, "1", 1.0, True, None, [1], {"x": 1}):
        add(f"plan-revision-{rev!r}",
            lambda s, r=rev: s["goal"].update(planRevision=r),
            records={"a:1": {"goalId": "a",
                             "replanContext": {"reason": policy.REASON}}})
    add("plan-revision-2-key-match", pending=True,
        mutate=lambda s: s["goal"].update(planRevision=2),
        records={"a:2": {"goalId": "a",
                         "replanContext": {"reason": policy.REASON}}})
    # children 分类与 DAG
    add("children-empty", children=[])
    add("children-only-cancelled",
        mutate=lambda s: s.update(children=s["children"][:1]))
    add("children-no-cancelled",
        mutate=lambda s: s["children"][0].update(state="completed"))
    add("children-ready-queued-unblocked",
        mutate=lambda s: (s["goal"]["contract"]["steps"].append(
            dict(key="ready", seat="bing.1", instruction="ready",
                 action="research", effort="min", dependsOn=[])),
            s["goal"]["stepIds"].update(ready="ready"),
            s["children"].append(dict(
                id="ready", root="a", parent="a", owner="bing.1",
                instruction="ready", state="queued",
                goalStep=dict(key="ready", goalVersion=1, action="research",
                              effort="min", dependencyIds=[])))))
    add("child-state-paused",
        mutate=lambda s: s["children"][1].update(state="paused"))
    add("child-state-running",
        mutate=lambda s: s["children"][1].update(state="running"))
    add("child-state-waiting",
        mutate=lambda s: s["children"][1].update(state="waiting"))
    add("child-accepted-tail",
        mutate=lambda s: s["children"][2].update(state="completed"))
    add("child-accepted-middle-blocks-chain",
        mutate=lambda s: s["children"][1].update(state="completed"))
    add("child-text-execution",
        mutate=lambda s: s["children"][1].update(
            textExecution={"status": "reconciliation_required"}))
    add("child-text-execution-empty",
        mutate=lambda s: s["children"][1].update(textExecution={}))
    add("child-text-history",
        mutate=lambda s: s["children"][0].update(textAttemptHistory=[1]))
    add("child-text-history-empty",
        mutate=lambda s: s["children"][0].update(textAttemptHistory=[]))
    add("attention-true-dep", attention={"dep": True})
    add("attention-true-first", attention={"cancel": 1})
    add("attention-raises", attention_exc=ValueError("attention boom"))
    add("attention-missing", store_missing=("_open_attention_for",))
    add("accepted-raises", accepted_exc=RuntimeError("accepted boom"))
    add("accepted-missing", gc_missing=("accepted",))
    add("accepted-always-true", accepted_fn=lambda t: True)
    add("decision-true", decision=True)
    add("decision-truthy", decision=1)
    add("decision-raises", decision_exc=ValueError("decision boom"))
    add("decision-missing", store_missing=("_decision_pending",))
    # child 字段不符与缺键 (逐项)
    for field, value in (("root", "b"), ("parent", "b"), ("owner", "gong.1"),
                         ("instruction", "tampered"), ("id", "other")):
        add(f"child-mismatch-{field}",
            lambda s, f=field, v=value: s["children"][1].update({f: v}))
    for field in ("root", "parent", "owner", "instruction", "state", "id",
                  "goalStep"):
        add(f"child-missing-{field}",
            lambda s, f=field: s["children"][1].pop(f))
    for field, value in (("goalVersion", 2), ("action", "build"),
                         ("effort", "max"), ("dependencyIds", []),
                         ("dependencyIds", ("cancel",)),
                         ("dependencyIds", ["tail"])):
        add(f"step-mismatch-{field}-{value!r}",
            lambda s, f=field, v=value: s["children"][1]["goalStep"].update({f: v}))
    for field in ("key", "goalVersion", "action", "effort", "dependencyIds"):
        add(f"step-missing-{field}",
            lambda s, f=field: s["children"][1]["goalStep"].pop(f))
    add("step-key-unknown",
        lambda s: s["children"][1]["goalStep"].update(key="nope"))
    for field in ("seat", "instruction", "action", "effort", "dependsOn"):
        add(f"plan-missing-{field}",
            lambda s, f=field: s["goal"]["contract"]["steps"][1].pop(f))
    add("plan-depends-unknown",
        lambda s: s["goal"]["contract"]["steps"][1].update(dependsOn=["nope"]))
    add("plan-depends-str",
        lambda s: s["goal"]["contract"]["steps"][1].update(dependsOn="cancel"))
    add("ids-missing-dep", lambda s: s["goal"]["stepIds"].pop("dep"))
    add("ids-value-mismatch",
        lambda s: s["goal"]["stepIds"].update(dep="other"))
    add("ids-non-dict", lambda s: s["goal"].update(stepIds=[]))
    add("child-non-dict",
        mutate=lambda s: s["children"].__setitem__(1, "dep"))
    add("goalstep-non-dict",
        mutate=lambda s: s["children"][1].update(goalStep="dep"))
    add("children-tuple",
        mutate=lambda s: s.update(children=tuple(s["children"])))
    add("children-dict",
        mutate=lambda s: s.update(children={"cancel": 1}))
    # DAG 形状: 菱形/分叉/多根/自环/环 (改 steps+children 一致)
    def reshape(spec, steps_deps, states):
        spec["goal"]["contract"]["steps"] = [
            dict(key=k, seat="bing.1", instruction=k, action="research",
                 effort="min", dependsOn=list(deps))
            for k, deps in steps_deps]
        spec["goal"]["stepIds"] = {k: k for k, _ in steps_deps}
        spec["children"] = [
            dict(id=k, root="a", parent="a", owner="bing.1", instruction=k,
                 state=states[k],
                 goalStep=dict(key=k, goalVersion=1, action="research",
                               effort="min", dependencyIds=list(deps)))
            for k, deps in steps_deps]

    add("dag-diamond", mutate=lambda s: reshape(s,
        [("c", []), ("x", ["c"]), ("y", ["c"]), ("z", ["x", "y"])],
        {"c": "cancelled", "x": "queued", "y": "queued", "z": "queued"}))
    add("dag-fork-one-ready", mutate=lambda s: reshape(s,
        [("c", []), ("x", ["c"]), ("y", [])],
        {"c": "cancelled", "x": "queued", "y": "queued"}))
    add("dag-multi-root", mutate=lambda s: reshape(s,
        [("c1", []), ("c2", []), ("x", ["c1"]), ("y", ["c2"])],
        {"c1": "cancelled", "c2": "cancelled", "x": "queued", "y": "queued"}))
    add("dag-self-dep-queued", mutate=lambda s: reshape(s,
        [("c", []), ("x", ["c"]), ("y", ["y"])],
        {"c": "cancelled", "x": "queued", "y": "queued"}))
    add("dag-cycle-queued", mutate=lambda s: reshape(s,
        [("c", []), ("x", ["c"]), ("y", ["z"]), ("z", ["y"])],
        {"c": "cancelled", "x": "queued", "y": "queued", "z": "queued"}))
    add("dag-long-chain", mutate=lambda s: reshape(s,
        [("c", [])] + [(f"s{i}", ["c" if i == 0 else f"s{i-1}"])
                       for i in range(6)],
        {"c": "cancelled", **{f"s{i}": "queued" for i in range(6)}}))
    add("dag-cancelled-dep-on-queued", mutate=lambda s: reshape(s,
        [("x", []), ("c", ["x"])],
        {"x": "queued", "c": "cancelled"}))
    # 合法短路不误杀 (刑部条件1): 早期 False 时 later 缺键/
    # 异常不抛, accepted 缺 state 不抛, 与 oracle 逐字一致
    add("nomiskill-limit-invalid-missing-state", limit=0,
        mutate=lambda s: s["root"].pop("state"))
    add("nomiskill-state-bad-expires-missing",
        mutate=lambda s: (s["root"].update(state="paused"),
                          s["goal"]["contract"].pop("expiresAt")))
    add("nomiskill-expired-dispatch-missing", now=10 ** 9,
        mutate=lambda s: (s["goal"].pop("dispatchCount"),
                          s["goal"]["contract"].pop("maxDispatches")))
    add("nomiskill-compare-early-mismatch-later-missing",
        mutate=lambda s: (s["children"][1].update(root="b"),
                          s["children"][1].pop("owner")))
    add("nomiskill-pending-used-over-reason-exc", pending=True,
        records={"a:1": {"goalId": "a", "replanContext": "x"},
                 "b:1": {"goalId": "a"}})

    def accepted_missing_state(spec):
        reshape(spec, [("cancel", []), ("dep", ["cancel"]),
                       ("tail", ["cancel"])],
                {"cancel": "cancelled", "dep": "queued", "tail": "queued"})
        spec["children"][1].pop("state")

    add("nomiskill-accepted-missing-state",
        mutate=accepted_missing_state,
        accepted_fn=lambda t: t.get("id") == "dep")
    add("child-text-get-raises",
        mutate=lambda s: s["children"].__setitem__(
            1, _TextExcDict(s["children"][1])))
    # 跨类型相等 / 列表比较 / truthy pending
    add("goalversion-float-eq",
        mutate=lambda s: [c["goalStep"].update(goalVersion=1.0)
                          for c in s["children"]])
    add("version-bool-eq", mutate=lambda s: s["goal"].update(version=True))
    add("owner-seat-numeric-eq",
        mutate=lambda s: ([st.update(seat=1)
                           for st in s["goal"]["contract"]["steps"]],
                          [c.update(owner=True) for c in s["children"]]))
    add("instruction-list-eq",
        mutate=lambda s: ([st.update(instruction=["x"])
                           for st in s["goal"]["contract"]["steps"]],
                          [c.update(instruction=["x"]) for c in s["children"]]))
    add("effort-none-eq",
        mutate=lambda s: ([st.update(effort=None)
                           for st in s["goal"]["contract"]["steps"]],
                          [c["goalStep"].update(effort=None)
                           for c in s["children"]]))
    add("state-bytes", mutate=lambda s: s["root"].update(state=b"queued"))
    add("now-expires-list-ge", now=[2],
        mutate=lambda s: s["goal"]["contract"].update(expiresAt=[1]))
    add("now-expires-list-lt", now=[1],
        mutate=lambda s: s["goal"]["contract"].update(expiresAt=[2]))
    add("now-tuple-expires-list", now=(1,),
        mutate=lambda s: s["goal"]["contract"].update(expiresAt=[2]))
    add("dispatch-max-list",
        mutate=lambda s: (s["goal"].update(dispatchCount=[0]),
                          s["goal"]["contract"].update(maxDispatches=[4])))
    add("brief-list-eq",
        mutate=lambda s: s["goal"].update(channelBriefDigest=["brief"]),
        digest_fn=lambda text: ["brief"])
    add("pending-truthy-str", pending="yes",
        records={"a:1": {"goalId": "a",
                         "replanContext": {"reason": policy.REASON}}})
    add("pending-zero", pending=0,
        records={"a:1": {"goalId": "a",
                         "replanContext": {"reason": policy.REASON}}})
    add("records-numeric-keys", records={1: {"goalId": "b"},
                                         True: {"goalId": "b"}})
    add("dependencyids-dict",
        mutate=lambda s: s["children"][1]["goalStep"].update(
            dependencyIds={"cancel": 1}))
    add("text-execution-str",
        mutate=lambda s: s["children"][1].update(textExecution="running"))
    return cases


def fake_binary(tmp, body):
    path = Path(tmp) / "fake-core"
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(0o755)
    return str(path)


def main():
    if not BIN.is_file():
        print("SKIP goal-replan matrix: console-core binary missing "
              f"({BIN}); cargo build --release first")
        return 1
    cases = pool_cases()
    if QUICK:
        cases = [c for i, c in enumerate(cases) if i % 4 == 0]
    pool = 0
    for label, spec in cases:
        pool += 1
        check(label, run(policy._due_python, spec), run(policy.due, spec))
    # children 一次性迭代器: final 遍历为空, oracle/Rust 均 False
    for label, fn in (("gen-oracle", policy._due_python),
                      ("gen-rust", policy.due)):
        store, root, goal, children, limit, gc, pending, now, log = build(base())
        try:
            got = ("ok", fn(store, root, goal, iter(children), limit, gc,
                            pending=pending, now=now))
        except Exception as e:  # noqa: BLE001
            got = ("exc", type(e).__name__, str(e))
        check(label, ("ok", False), got)
        pool += 1
    # 回滚 env=0 与 oracle 一致 (抽样)
    os.environ["GOAL_REPLAN_RUST_CHECK"] = "0"
    try:
        for label, spec in pool_cases()[::17]:
            pool += 1
            check(f"rollback-{label}", run(policy._due_python, spec),
                  run(policy.due, spec))
    finally:
        del os.environ["GOAL_REPLAN_RUST_CHECK"]
    # 合法短路不误杀 targeted (真二进制): 结果与 oracle 一致
    # 且 LAST_RUST_ERROR 为空 (guard 拒绝会记 LAST, 与合法
    # False 区分)
    nomiskill = []
    s = base(); s["limit"] = 0; s["root"].pop("state")
    nomiskill.append(("nomiskill-limit-missing-state", s, False))
    s = base(); s["root"]["state"] = "paused"
    s["goal"]["contract"].pop("expiresAt")
    nomiskill.append(("nomiskill-state-bad-expires-missing", s, False))
    s = base(); s["now"] = 10 ** 9; s["goal"].pop("dispatchCount")
    nomiskill.append(("nomiskill-expired-dispatch-missing", s, False))
    s = base(); s["children"][1]["root"] = "b"; s["children"][1].pop("owner")
    nomiskill.append(("nomiskill-compare-early-later-missing", s, False))
    s = base(); s["pending"] = True
    s["records"] = {"a:1": {"goalId": "a", "replanContext": "x"},
                    "b:1": {"goalId": "a"}}
    nomiskill.append(("nomiskill-pending-used-over-reason-exc", s, False))
    s = base()
    s["goal"]["contract"]["steps"][2]["dependsOn"] = ["cancel"]
    s["children"][2]["goalStep"]["dependencyIds"] = ["cancel"]
    s["children"][1].pop("state")
    s["accepted_fn"] = lambda t: t.get("id") == "dep"
    nomiskill.append(("nomiskill-accepted-missing-state", s, True))
    for label, spec, expected in nomiskill:
        check(label, ("ok", expected), run(policy.due, spec)[:2])
        check(f"{label}-no-guard-reject", None, policy.LAST_RUST_ERROR)
        pool += 1
    # decision 真/空 cancelled 时 final traversal 异常不抛
    for label, spec in (("nomiskill-decision-traversal-exc",
                         {**base(), "decision": True}),
                        ("nomiskill-empty-cancelled-traversal-exc",
                         {**base(), "children": base()["children"][1:2]})):
        store, root, goal, children, limit, gc, pending, now, log = \
            build(spec)
        got = policy.due(store, root, goal,
                         _SecondIter(children, exc=RuntimeError("boom")),
                         limit, gc, pending=pending, now=now)
        check(label, False, got)
        check(f"{label}-no-guard-reject", None, policy.LAST_RUST_ERROR)
        pool += 1
    with tempfile.TemporaryDirectory() as tmp:
        # fail-closed: 二进制缺失
        os.environ["CONSOLE_CORE_BIN"] = str(Path(tmp) / "missing-core")
        try:
            check("missing-binary", ("ok", False),
                  run(policy.due, base())[:2])
            check("missing-binary-error-recorded", True,
                  policy.LAST_RUST_ERROR is not None)
            pool += 2
            # 假二进制畸形输出 / rc2 / ok 假
            for label, body in (
                    ("fake-malformed", "print('not json')\n"),
                    ("fake-rc2", "import sys; print('{\"ok\":false}'); sys.exit(2)\n"),
                    ("fake-wrong-results",
                     "print('{\"ok\":true,\"results\":[]}')\n"),
                    ("fake-bad-error-type",
                     "import json; print(json.dumps({'ok':True,'results':"
                     "[{'status':'error','errorType':'Nope','error':'x'}]}))\n")):
                os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
                check(label, ("ok", False), run(policy.due, base())[:2])
                pool += 1
            # 假 verdict 全 proceed/true: 必假类别护栏拒绝造绿
            always = (
                "import json,sys\n"
                "doc=json.load(sys.stdin); stage=doc['cases'][0]['stage']\n"
                "v={'head':'proceed','digest':'proceed','fence':'proceed',"
                "'child_compare':'need_attention','child_classify':'queued',"
                "'final':'true'}[stage]\n"
                "print(json.dumps({'ok':True,'results':[{'status':'ok','value':v}]}))\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, always)
            guard_cases = []
            s = base(); s["limit"] = 0; guard_cases.append(("guard-limit", s))
            s = base(); s["root"]["state"] = "paused"
            guard_cases.append(("guard-state", s))
            s = base(); s["now"] = 10 ** 9; guard_cases.append(("guard-expired", s))
            s = base(); s["channel"] = {"instructions": "other"}
            guard_cases.append(("guard-digest", s))
            s = base(); s["records"] = {"a:1": {"goalId": "a"}}
            guard_cases.append(("guard-fence", s))
            s = base(); s["attention"] = {"cancel": True}
            guard_cases.append(("guard-attention", s))
            s = base(); s["decision"] = True
            guard_cases.append(("guard-decision", s))
            for label, spec in guard_cases:
                check(label, ("ok", False), run(policy.due, spec)[:2])
                pool += 1
            # 智能假二进制 (刑部条件1): 各 stage 造绿、classify
            # 按 state 回 cancelled/queued、final 回 true;
            # 必抛/单事实必假类别全 False 且 LAST 非空
            smart = (
                "import json,sys\n"
                "doc=json.load(sys.stdin); case=doc['cases'][0]\n"
                "stage=case['stage']\n"
                "if stage=='child_classify':\n"
                "    st=(case.get('state') or {}).get('v')\n"
                "    v='cancelled' if st=='cancelled' else 'queued'\n"
                "else:\n"
                "    v={'head':'proceed','digest':'proceed',"
                "'fence':'proceed','child_compare':'need_attention',"
                "'final':'true'}[stage]\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, smart)
            smart_cases = []
            s = base(); s["root"].pop("state")
            smart_cases.append(("smart-root-missing-state", s))
            s = base(); s["goal"].pop("channelBriefDigest")
            smart_cases.append(("smart-goal-missing-brief", s))
            s = base(); s["children"][1].pop("owner")
            smart_cases.append(("smart-child-missing-owner", s))
            s = base(); s["goal"]["contract"]["steps"][1].pop("seat")
            smart_cases.append(("smart-plan-missing-seat", s))
            s = base(); s["children"][1].pop("state")
            smart_cases.append(("smart-classify-missing-state", s))
            s = base(); s["pending"] = True; s["limit"] = 2
            s["records"] = {"a:1": {"goalId": "a", "replanContext": "x"}}
            smart_cases.append(("smart-pending-reason-exc", s))
            s = base(); s["pending"] = True
            s["records"] = {"a:1": {"goalId": "a",
                                    "replanContext": {"reason": "no"}}}
            smart_cases.append(("smart-pending-reason-mismatch", s))
            s = base(); s["pending"] = True
            s["records"] = {
                "a:1": {"goalId": "a",
                        "replanContext": {"reason": policy.REASON}},
                "b:1": {"goalId": "a"}}
            smart_cases.append(("smart-pending-used-over", s))
            s = base(); s["records"] = {"b:1": {"goalId": "a"}}
            smart_cases.append(("smart-nonpending-used-eq", s))
            s = base()
            s["records"] = {"b:1": {"goalId": "a"}, "c:1": {"goalId": "a"}}
            smart_cases.append(("smart-nonpending-used-over", s))
            s = base(); s["children"][1]["textExecution"] = {"x": 1}
            smart_cases.append(("smart-text-execution-truthy", s))
            s = base(); s["children"][0]["textAttemptHistory"] = [1]
            smart_cases.append(("smart-text-history-truthy", s))
            s = base()
            s["children"][1] = _TextExcDict(s["children"][1])
            smart_cases.append(("smart-text-get-exc", s))
            s = base(); s["goal"]["contract"]["expiresAt"] = "99999"
            smart_cases.append(("smart-expires-str", s))
            s = base(); s["now"] = "1000"
            smart_cases.append(("smart-now-str", s))
            s = base(); s["goal"].pop("dispatchCount")
            smart_cases.append(("smart-dispatch-missing", s))
            s = base(); s["goal"]["contract"].pop("maxDispatches")
            smart_cases.append(("smart-max-missing", s))
            s = base(); s["goal"]["contract"].pop("expiresAt")
            smart_cases.append(("smart-expires-missing", s))
            s = base(); s["goal"]["dispatchCount"] = "0"
            smart_cases.append(("smart-dispatch-type-mismatch", s))
            for label, spec in smart_cases:
                check(label, ("ok", False), run(policy.due, spec)[:2])
                check(f"{label}-error-recorded", True,
                      bool(policy.LAST_RUST_ERROR))
                pool += 1
            # final traversal 异常/child id 缺失造绿 true 必拒
            for label, second, exc in (
                    ("smart-final-traversal-exc", None,
                     RuntimeError("boom")),
                    ("smart-final-child-id-missing",
                     [{"goalStep": {"dependencyIds": []}}], None)):
                store, root, goal, children, limit, gc, pending, now, \
                    log = build(base())
                got = policy.due(store, root, goal,
                                 _SecondIter(children, second, exc),
                                 limit, gc, pending=pending, now=now)
                check(label, False, got)
                check(f"{label}-error-recorded", True,
                      bool(policy.LAST_RUST_ERROR))
                pool += 1
            # 假 verdict 全 false: 不造绿
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(
                tmp, "import json; print(json.dumps({'ok':True,'results':"
                     "[{'status':'ok','value':'false'}]}))\n")
            check("fake-always-false", ("ok", False), run(policy.due, base())[:2])
            pool += 1
            # capture: env 仅 PATH, stdin 无 marker/正文/channel_id
            capture = Path(tmp) / "capture.jsonl"
            body = (
                "import json,os,subprocess,sys\n"
                f"real={str(BIN)!r}; cap={str(capture)!r}\n"
                "data=sys.stdin.read()\n"
                "open(cap,'a').write(json.dumps("
                "{'env':dict(os.environ),'stdin':data})+'\\n')\n"
                "p=subprocess.run([real,'goal-replan-check','--stdin'],"
                "input=data,capture_output=True,text=True)\n"
                "sys.stdout.write(p.stdout); sys.exit(p.returncode)\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
            spec = base()
            spec["root"]["extra"] = MARKER
            spec["goal"]["extra"] = MARKER
            spec["children"][0]["extra"] = MARKER
            spec["records"] = {"b:1": {"goalId": "b", "extra": MARKER}}
            spec["channel"] = {"instructions": MARKER}
            spec["digest_fn"] = lambda text: "brief"
            check("capture-result", run(policy._due_python, spec),
                  run(policy.due, spec))
            pool += 1
            rows = [json.loads(x) for x in capture.read_text().splitlines()]
            check("capture-spawns", True, len(rows) >= 4)
            # 薄壳 env 仅 PATH；LC_CTYPE 为假二进制 Python 解释器
            # locale coercion 自加，非薄壳传入
            check("capture-env-only-path", True,
                  all(set(r["env"]) <= {"PATH", "LC_CTYPE"} for r in rows))
            check("capture-no-marker", True,
                  all(MARKER not in r["stdin"] for r in rows))
            check("capture-no-channel-id", True,
                  all('"channel_id"' not in r["stdin"] for r in rows))
            pool += 4
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
    # 畸形 stdin 直连 exit 2
    for label, payload in (
            ("stdin-not-json", "nope"),
            ("stdin-cases-not-array", '{"cases":{}}'),
            ("stdin-unknown-kind", '{"cases":[{"kind":"x"}]}'),
            ("stdin-unknown-stage",
             '{"cases":[{"kind":"due_stage","stage":"x"}]}'),
            ("stdin-missing-fact",
             '{"cases":[{"kind":"due_stage","stage":"head"}]}'),
            ("stdin-bare-number-enc",
             '{"cases":[{"kind":"due_stage","stage":"head",'
             '"limit":{"v":1}}]}')):
        proc = subprocess.run([str(BIN), "goal-replan-check", "--stdin"],
                              input=payload, capture_output=True, text=True)
        check(label, 2, proc.returncode)
        pool += 1
    print(f"goal-replan matrix pool={pool} mismatches={len(fails)}"
          f"{' (quick)' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
