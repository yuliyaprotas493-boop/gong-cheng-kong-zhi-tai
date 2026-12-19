#!/usr/bin/env python3
"""channel_tasks 父唤醒判定核矩阵: Python oracle vs Rust（加速Rust10）。

每例双评: backend/channels/channel_tasks 原判定
_after_child_terminal_python (oracle; 生产 _after_child_terminal 已是
Rust 单判定, oracle 不得走生产名自比造绿) 与 `console-core
route-attention-check --stdin` 新 kind after_child_terminal 全量
plan, 事实由薄壳提取函数 _after_child_case 生成, 与生产同路。Rust
plan 经生产护栏 _validate_after_child_plan 校验后由矩阵 apply
harness 按生产顺序 apply (transition 走 _transition_python 执行件),
与 oracle 比较异常类型/文案/KeyError 键与最终数据 (时间戳 scrub)。
判定期间无变更 (transition 前不落任何变更), 判定异常两侧数据均
不变; apply 期执行异常 (touch revision 畸形) 部分变更与 oracle
逐字一致。另抽样核薄壳生产名与 oracle 一致 (直调
_after_child_terminal 与 complete/fail 公共路径含落变更对照), 并核
回滚开关、二进制缺失/假二进制畸形 (垃圾/缺 value/非法 UTF-8/错
形状/wake 下标 bool-float-str-越界/唤醒错父回声不一致/必抛与
必不唤醒类别下假唤醒/超时) fail-closed 数据不变, 及 capture 假
二进制核子进程 stdin/env 无 secret (最小 env 仅 PATH,
instruction/title/body/items/created_at 正文不传 stdin, marker
断言守)。--quick 确定性子集; CI 在 cargo build 后跑 --quick;
二进制缺失/未接通 SKIP 明标非零退出, 不造绿。
护栏信任边界明标: 类别只覆盖必抛/必不唤醒形状与 wake 下标回声,
active/failed/decision 等需全扫重演的语义错误 (假唤醒/假不唤醒)
属二进制信任边界, 矩阵不以假 plan 断言其被护栏拒绝。
编码残余 (同前批): __other_type 值不保真——双 other 相等不生成
用例, 明标排除; 自定义 __eq__/__bool__ 副作用不复刻; 父对象不在
tasks values 中 (自定义 mapping .get 与 .values 不一致) 时唤醒
plan 下标无从回声, Rust 以 RuntimeError inconsistent 收敛拒绝
方向, JSON 域不可达, 不生成用例。
"""
import copy, hashlib, itertools, json, os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "channels"))
sys.path.insert(0, str(ROOT / "backend"))
import channel_tasks as ct

fails = []
QUICK = "--quick" in sys.argv[1:]


def check(label, py, rust):
    if py != rust:
        fails.append((label, py, rust))
        if len(fails) <= 20:
            print("MISMATCH", label, "py=", repr(py)[:400],
                  "rust=", repr(rust)[:400])


def norm_exc(fn):
    try:
        return ("ok", fn())
    except Exception as e:
        key = repr(e.args[0]) if isinstance(e, KeyError) and e.args else None
        return ("exc", type(e).__name__, str(e), key)


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()
                if k not in ("created_at", "updated_at", "resolved_at")}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def task(tid="t-1", state="queued", parent=None, **kw):
    t = {"id": tid, "root": tid, "parent": parent, "channel_id": "ch-1",
         "owner": "muse.1", "state": state, "instruction": "do it",
         "error": "boom", "result": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00",
         "updated_at": "2026-12-19T00:00:00+00:00"}
    t.update(kw)
    return t


def att(aid="a-1", type_="approval", task_id="p", state="open", **kw):
    a = {"id": aid, "type": type_, "task_id": task_id, "channel_id": "ch-1",
         "title": "x", "body": "", "items": [],
         "state": state, "resolution": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00", "resolved_at": None}
    a.update(kw)
    return a


def base_data(parent_state="waiting", child_state="completed",
              sibling_state="completed", sibling2_state="cancelled",
              grand_state="completed", items=(), parent_kw=None,
              child_kw=None, extra_tasks=None):
    tasks = {
        "p": task("p", parent_state, **(parent_kw or {})),
        "t-1": task("t-1", child_state, parent="p", **(child_kw or {})),
        "t-2": task("t-2", sibling_state, parent="p"),
        "t-4": task("t-4", sibling2_state, parent="p"),
        "t-3": task("t-3", grand_state, parent="t-1"),
        "t-9": task("t-9", "running"),
    }
    if extra_tasks:
        tasks.update(extra_tasks)
    return {"tasks": tasks,
            "attention": {a["id"] if isinstance(a, dict) and "id" in a
                          else f"a-{i}": a for i, a in enumerate(items)},
            "channels": {"ch-1": {"id": "ch-1", "name": "c",
                                  "lead": "lead", "instructions": "",
                                  "members": ["lead", "muse.1"],
                                  "revision": 1,
                                  "created_at": "x", "updated_at": "x"}}}


def make_store(data):
    s = ct.ChannelTasks()
    s._data["tasks"] = copy.deepcopy(data["tasks"])
    s._data["attention"] = copy.deepcopy(data["attention"])
    s._data["channels"] = copy.deepcopy(data["channels"])
    return s


def resolve_child(store, child_spec):
    kind, value = child_spec
    if kind == "task":
        return store._data["tasks"][value]
    return copy.deepcopy(value)


def oracle_run(data, child_spec):
    s = make_store(data)
    child = resolve_child(s, child_spec)
    result = norm_exc(lambda: s._after_child_terminal_python(child))
    return result, scrub(copy.deepcopy(s._data))


def apply_plan(data, plan):
    """矩阵 apply harness: 按生产薄壳顺序 apply plan (transition
    走 _transition_python, 与 oracle 同执行口径)。"""
    s = make_store(data)

    def act():
        if plan["wakeParent"] is not None:
            tasks = list(s._data["tasks"].values())
            s._transition_python(tasks[plan["wakeParent"]], "queued")
        return None

    result = norm_exc(act)
    return result, scrub(copy.deepcopy(s._data))


CASES = []  # (label, data, child_spec, rust_case, category,
            #  parent_index, oracle_result, oracle_data)


def add_case(label, data, child_spec=("task", "t-1")):
    store = make_store(data)
    child = resolve_child(store, child_spec)
    case, category, _tasks, parent_index = ct._after_child_case(
        store, child)
    oracle_result, oracle_data = oracle_run(data, child_spec)
    CASES.append((label, copy.deepcopy(data), child_spec, case,
                  category, parent_index, oracle_result, oracle_data))


STATES = ["queued", "running", "waiting", "paused", "failed",
          "completed", "cancelled"]
ITEM_COMBOS = [
    [],
    [att("a-1", "approval", "p")],
    [att("a-1", "question", "p"), att("a-2", "failed", "t-1")],
    [att("a-1", "failed", "p")],
    [att("a-1", "reply", "p"), att("a-2", "approval", "t-9")],
    [att("a-1", "takeover", "p", "resolved"),
     att("a-2", "question", "p", "dismissed")],
]
# 父/子/兄弟状态穷举 × decision 条目组合轮转
for n, (ps, cs, ss) in enumerate(itertools.product(STATES, repeat=3)):
    add_case(f"states-{ps}-{cs}-{ss}",
             base_data(ps, cs, ss, items=ITEM_COMBOS[n % len(ITEM_COMBOS)]))
# 第二兄弟/孙状态 (active 全扫含孙? 孙 parent=t-1 不算同父; 兄弟2 算)
for s2, gs in itertools.product(STATES, STATES):
    add_case(f"sibling2-{s2}-grand-{gs}",
             base_data(sibling2_state=s2, grand_state=gs,
                       items=ITEM_COMBOS[1]))
# 条目类型×状态×归属单条 (decision 判定)
for ty in list(ct.ATTENTION_TYPES) + ["bogus", "", None, 1, True, 1.0,
                                      ["approval"], {"x": 1}, set(),
                                      ("approval",)]:
    for st in ["open", "resolved", None, 1, ["open"]]:
        for tid in ["p", "t-1", "t-9", None, 1, True]:
            add_case(f"item-{ty!r}-{st!r}-{tid!r}",
                     base_data(items=[att("a-1", ty, tid, st)]))
# 双条短路顺序: approval 首命中后畸形不查 / 畸形在前先抛 /
# failed 兄弟命中时 decision 不求值 (畸形条目/容器错均不抛)
no_type = {k: v for k, v in att("a-2", "question", "p").items()
           if k != "type"}
for label, items, kw in [
        ("pair-approval-then-bad", [att("a-1", "approval", "p"),
                                    no_type], {}),
        ("pair-bad-then-approval", [no_type,
                                    att("a-1", "approval", "p")], {}),
        ("pair-failed-then-bad", [att("a-1", "failed", "p"),
                                  no_type], {}),
        ("failed-sibling-bad-item", [no_type],
         {"sibling_state": "failed"}),
        ("active-sibling-bad-item", [no_type],
         {"sibling_state": "running"}),
        ("paused-parent-bad-item", [no_type],
         {"parent_state": "paused"}),
]:
    add_case(label, base_data(items=items, **kw))
# 条目畸形: 缺字段/非 dict
for missing in ["type", "state", "task_id", "id", "items", "created_at"]:
    a = att("a-1", "approval", "p")
    del a[missing]
    add_case(f"item-missing-{missing}", base_data(items=[a]))
    add_case(f"item-missing-{missing}-failed-sibling",
             base_data(sibling_state="failed", items=[a]))
for bad in [["x"], "str", None, 5, True]:
    data = base_data()
    data["attention"] = {"a-1": copy.deepcopy(bad)}
    add_case(f"item-nondict-{bad!r}", data)
    data = base_data(sibling_state="failed")
    data["attention"] = {"a-1": copy.deepcopy(bad)}
    add_case(f"item-nondict-{bad!r}-failed-sibling", data)
# attention 容器畸形 × 短路位置 (decision 到达才抛)
for bad_container in [[], None, "x", 5]:
    for label, kw in [("reach", {}), ("failed-sibling",
                                       {"sibling_state": "failed"}),
                      ("active", {"sibling_state": "running"}),
                      ("paused-parent", {"parent_state": "paused"})]:
        data = base_data(**kw)
        data["attention"] = copy.deepcopy(bad_container)
        add_case(f"att-container-{bad_container!r}-{label}", data)
# tasks 容器畸形: 查找先抛 (parent_id 真时) / parent_id 假不查
for bad_container in [[], None, "x", 5]:
    data = base_data()
    data["tasks"] = copy.deepcopy(bad_container)
    add_case(f"tasks-container-{bad_container!r}", data,
             ("value", {"parent": "p"}))
    add_case(f"tasks-container-{bad_container!r}-falsy-parent", data,
             ("value", {"parent": None}))
# 任务畸形: 缺字段 (父/子/兄弟/外人) 与怪 state
for where in ["p", "t-1", "t-2", "t-9"]:
    for missing in ["state", "id", "parent", "revision"]:
        data = base_data(items=ITEM_COMBOS[3])
        del data["tasks"][where][missing]
        add_case(f"task-{where}-missing-{missing}", data)
for bad_state in ["bogus", "", None, 1, True, 1.0, ["waiting"],
                  {"x": 1}, set(), ("waiting",), ("failed",)]:
    for where in ["p", "t-1", "t-2", "t-9"]:
        data = base_data(items=ITEM_COMBOS[1])
        data["tasks"][where]["state"] = copy.deepcopy(bad_state)
        add_case(f"state-{where}-{bad_state!r}", data)
for bad_task in [["x"], "str", None, 5, True]:
    for where in ["p", "t-2", "t-9"]:
        data = base_data()
        data["tasks"][where] = copy.deepcopy(bad_task)
        add_case(f"task-nondict-{where}-{bad_task!r}", data)
# 父 revision 畸形: apply touch 执行异常部分变更逐字一致
for bad_rev in ["x", None, [1], True, 1.5]:
    add_case(f"parent-rev-{bad_rev!r}",
             base_data(parent_kw={"revision": copy.deepcopy(bad_rev)}))
# child parent 变体: 假值/不存在/跨类型/不可哈希/自指/环
for parent in [None, "", 0, False, 0.0, [], {}, "ghost", "p", "t-1",
               1, True, 1.0, ["p"], {"x": 1}, ("p",), set()]:
    data = base_data(items=ITEM_COMBOS[1])
    data["tasks"]["t-1"]["parent"] = copy.deepcopy(parent)
    add_case(f"child-parent-{parent!r}", data)
# 父自指 / 父子环 / 兄弟指向父的父
data = base_data()
data["tasks"]["p"]["parent"] = "p"
add_case("parent-self-parent", data)
data = base_data()
data["tasks"]["p"]["parent"] = "t-1"
add_case("parent-child-cycle", data)
data = base_data(child_state="waiting")
data["tasks"]["t-1"]["parent"] = "t-1"
add_case("child-self-parent-waiting", data)
# child 本体畸形: 非 dict/缺 parent/游离 dict (不在 tasks 内)
for child in [["x"], "str", None, 5, True, {}, {"state": "completed"},
              {"parent": "p"}, {"parent": "ghost"}, {"parent": None},
              {"parent": ["p"]}]:
    add_case(f"child-{child!r}"[:50], base_data(items=ITEM_COMBOS[1]),
             ("value", child))
add_case("child-detached-active-sibling",
         base_data(sibling_state="running"), ("value", {"parent": "p"}))
add_case("child-detached-failed-sibling",
         base_data(sibling_state="failed"), ("value", {"parent": "p"}))
# 跨类型父 id: key 1 / parent True/1.0 / 兄弟 parent 1 / 条目 task_id
for parent in [1, True, 1.0]:
    data = {"tasks": {1: task(1, "waiting"),
                      "t-1": task("t-1", "completed", parent=parent),
                      "t-2": task("t-2", "completed", parent=1),
                      "t-4": task("t-4", "running", parent="other")},
            "attention": {"a-1": att("a-1", "approval", True)},
            "channels": base_data()["channels"]}
    add_case(f"cross-type-parent-{parent!r}", data)
    data["attention"] = {}
    add_case(f"cross-type-parent-{parent!r}-no-item", data)
# 重复 id / 同对象别名 (父与兄弟同对象、子与兄弟同对象)
data = base_data(extra_tasks={"t-2b": task("t-2", "paused", parent="p")})
add_case("duplicate-id", data)
shared = task("p", "waiting")
data = base_data()
data["tasks"]["p"] = shared
data["tasks"]["t-2"] = shared
add_case("parent-sibling-alias", data)
shared = task("t-1", "completed", parent="p")
data = base_data()
data["tasks"]["t-1"] = shared
data["tasks"]["t-2"] = shared
add_case("child-sibling-alias", data)
# 随机变异
rng = random.Random(20261219)
for i in range(800):
    items = []
    for j in range(rng.randrange(0, 5)):
        a = att(f"a-{j}", rng.choice(list(ct.ATTENTION_TYPES)
                                     + ["bogus", None]),
                rng.choice(["p", "t-1", "t-2", "t-9", None]),
                rng.choice(["open", "open", "resolved", "dismissed"]))
        if rng.random() < 0.08:
            a.pop(rng.choice(["type", "state", "task_id", "id"]), None)
        items.append(a)
    data = base_data(rng.choice(STATES), rng.choice(STATES),
                     rng.choice(STATES), rng.choice(STATES),
                     rng.choice(STATES), items=items)
    if rng.random() < 0.15:
        where = rng.choice(list(data["tasks"]))
        data["tasks"][where].pop(
            rng.choice(["state", "id", "parent", "revision"]), None)
    if rng.random() < 0.1:
        data["tasks"]["t-1"]["parent"] = rng.choice(
            ["p", "ghost", None, "t-1", "t-2"])
    add_case(f"rand{i}", data)


def run_rust(cases):
    binp = ct._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary missing: {binp}"
    results = []
    for i in range(0, len(cases), 400):
        chunk = cases[i:i + 400]
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps({"cases": [c[3] for c in chunk]},
                             ensure_ascii=False),
            capture_output=True, text=True, timeout=60,
            env={"PATH": os.environ.get("PATH", "")})
        try:
            doc = json.loads(proc.stdout)
        except Exception:
            return None, f"rc={proc.returncode} stdout={proc.stdout[:200]}"
        if proc.returncode != 0 or not doc.get("ok"):
            return None, f"rc={proc.returncode} doc={str(doc)[:200]}"
        results.extend(doc["results"])
    return results, None


def compare_protocol(cases, results):
    for case, result in zip(cases, results):
        (label, data, _spec, _case, category, parent_index,
         oracle_result, oracle_data) = case
        if result["status"] == "error":
            try:
                ct._raise_semantic(result)
                rust_exc = ("ok", None)
            except Exception as e:
                key = (repr(e.args[0])
                       if isinstance(e, KeyError) and e.args else None)
                rust_exc = ("exc", type(e).__name__, str(e), key)
            check(label, oracle_result, rust_exc)
            continue
        plan = result["value"]
        n_tasks = len(data["tasks"]) if isinstance(
            data["tasks"], dict) else 0
        validated = norm_exc(lambda: ct._validate_after_child_plan(
            plan, category, parent_index, n_tasks))
        check(f"{label}:validator", "ok", validated[0])
        if validated[0] != "ok":
            continue
        apply_result, apply_data = apply_plan(data, plan)
        check(label, oracle_result, apply_result)
        check(f"{label}:data", oracle_data, apply_data)


# ---- 薄壳生产名抽样（含落变更对照）----
def with_env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    for k, v in kw.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    return old


def restore_env(old):
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def thin_shell_checks():
    scenarios = [
        ("wake", base_data(), ("task", "t-1")),
        ("active-blocks", base_data(sibling_state="running"),
         ("task", "t-1")),
        ("failed-blocks", base_data(sibling_state="failed"),
         ("task", "t-1")),
        ("decision-blocks", base_data(items=ITEM_COMBOS[1]),
         ("task", "t-1")),
        ("paused-parent", base_data(parent_state="paused"),
         ("task", "t-1")),
        ("ghost-parent", base_data(), ("value", {"parent": "ghost"})),
        ("falsy-parent", base_data(), ("value", {"parent": None})),
        ("child-missing-parent", base_data(), ("value", {})),
        ("child-nondict", base_data(), ("value", ["x"])),
        ("parent-missing-state",
         {**base_data(), "tasks": {**base_data()["tasks"],
                                   "p": {k: v for k, v in
                                         task("p", "waiting").items()
                                         if k != "state"}}},
         ("task", "t-1")),
        ("bad-item-decision",
         base_data(items=[{k: v for k, v in att().items()
                           if k != "type"}]), ("task", "t-1")),
        ("parent-rev-bad", base_data(parent_kw={"revision": "x"}),
         ("task", "t-1")),
    ]
    n = 0
    for label, data, spec in scenarios:
        old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                       CHANNEL_TASK_RUST_CHECK="0")
        try:
            s1 = make_store(data)
            oracle = norm_exc(
                lambda: s1._after_child_terminal(
                    resolve_child(s1, spec)))
            oracle_data = scrub(copy.deepcopy(s1._data))
        finally:
            restore_env(old)
        old = with_env(ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None,
                       CONSOLE_CORE_BIN=None)
        try:
            s2 = make_store(data)
            got = norm_exc(
                lambda: s2._after_child_terminal(
                    resolve_child(s2, spec)))
            got_data = scrub(copy.deepcopy(s2._data))
        finally:
            restore_env(old)
        check(f"thin:{label}", oracle, got)
        check(f"thin-data:{label}", oracle_data, got_data)
        n += 1
    # complete/fail/finalize_text 公共路径: 回滚全 Python vs
    # 生产 Rust 判定
    def finalize_data():
        data = base_data(child_state="waiting")
        store = make_store(data)
        output = "final output"
        digest = hashlib.sha256(output.encode()).hexdigest()
        data["tasks"]["t-1"]["textExecution"] = {
            "seat": "muse.1", "status": "review_recorded",
            "outputDigest": digest,
            "review": {"approved": True, "outputDigest": digest},
            "inputDigest": hashlib.sha256(
                store.text_input("t-1").encode()).hexdigest()}
        return data

    public = [
        ("finalize-wake", finalize_data(),
         lambda s: scrub(s.finalize_text(
             "t-1", "final output", expected_revision=1))),
        ("complete-wake", base_data(child_state="running"),
         lambda s: scrub(s.complete("t-1", result="done"))),
        ("complete-active-blocks",
         base_data(child_state="running", sibling_state="running"),
         lambda s: scrub(s.complete("t-1"))),
        ("complete-decision-blocks",
         base_data(child_state="running", items=ITEM_COMBOS[1]),
         lambda s: scrub(s.complete("t-1"))),
        ("fail-parent-stays", base_data(child_state="running"),
         lambda s: scrub(s.fail("t-1", "boom"))),
        ("complete-paused-parent",
         base_data(parent_state="paused", child_state="running"),
         lambda s: scrub(s.complete("t-1"))),
    ]
    for label, data, act in public:
        old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                       CHANNEL_TASK_RUST_CHECK="0")
        try:
            s1 = make_store(data)
            oracle = norm_exc(lambda: act(s1))
            oracle_data = scrub(copy.deepcopy(s1._data))
        finally:
            restore_env(old)
        old = with_env(ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None,
                       CONSOLE_CORE_BIN=None)
        try:
            s2 = make_store(data)
            got = norm_exc(lambda: act(s2))
            got_data = scrub(copy.deepcopy(s2._data))
        finally:
            restore_env(old)
        check(f"thin:{label}", oracle, got)
        check(f"thin-data:{label}", oracle_data, got_data)
        n += 1
    return n


# ---- 回滚 / fail-closed / capture ----
def failclosed_checks():
    # 回滚: 二进制缺失仍走 Python 原判定 (complete 路径迁移/
    # revision 走 channel-task 开关, 一并关才是全 Python 降级)
    old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                   CHANNEL_TASK_RUST_CHECK="0",
                   CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        s = make_store(base_data())
        s._after_child_terminal(s._data["tasks"]["t-1"])
        check("rollback:wake", "queued", s._data["tasks"]["p"]["state"])
        s = make_store(base_data(child_state="running"))
        s.complete("t-1")
        check("rollback:complete-wake", "queued",
              s._data["tasks"]["p"]["state"])
    finally:
        restore_env(old)

    def probe(label, data, spec=("task", "t-1"), malformed=False):
        s = make_store(data)
        before = copy.deepcopy(s._data)
        got = norm_exc(lambda: s._after_child_terminal(
            resolve_child(s, spec)))
        check(f"{label}", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check(f"{label}-no-mutation", before, s._data)
        if malformed:
            check(f"{label}-malformed", True,
                  "malformed" in (ct.LAST_RUST_ERROR or ""))

    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   ROUTE_ATTENTION_RUST_CHECK=None,
                   CHANNEL_TASK_RUST_CHECK=None)
    try:
        probe("missing-bin", base_data())
        # complete 公共路径二进制缺失: transition 先 fail-closed,
        # 数据不变不落盘
        s = make_store(base_data(child_state="running"))
        before = copy.deepcopy(s._data)
        got = norm_exc(lambda: s.complete("t-1"))
        check("missing-bin:complete", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check("missing-bin:complete-no-mutation", before, s._data)
    finally:
        restore_env(old)

    def fake_value(v):
        return ("#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [{"status": "ok", "value": v}]})
            + "'\n")

    fakes = {
        "garbage": "#!/bin/sh\necho not-json\n",
        "ok-false": "#!/bin/sh\necho '{\"ok\":false,\"results\":[]}'\n",
        "missing-value":
            "#!/bin/sh\necho '{\"ok\":true,\"results\":"
            "[{\"status\":\"ok\"}]}'\n",
        "bad-error-type":
            "#!/bin/sh\necho '{\"ok\":true,\"results\":[{\"status\":"
            "\"error\",\"errorType\":\"Nope\",\"error\":\"x\"}]}'\n",
        "wrong-shape-int": fake_value(12345),
        "wrong-shape-ok": fake_value("ok"),
        "wrong-shape-list": fake_value([]),
        "null-value": fake_value(None),
        "bool-value": fake_value(True),
        "extra-key": fake_value({"wakeParent": 0, "extra": 1}),
        "missing-key": fake_value({}),
        "wake-bool": fake_value({"wakeParent": True}),
        "wake-float": fake_value({"wakeParent": 0.0}),
        "wake-str": fake_value({"wakeParent": "0"}),
        "wake-out-of-range": fake_value({"wakeParent": 99}),
        "wake-negative": fake_value({"wakeParent": -1}),
        # 唤醒错父: 父下标 0, 假 plan 唤醒兄弟下标 1 回声拒绝
        "wake-wrong-parent": fake_value({"wakeParent": 1}),
    }
    with tempfile.TemporaryDirectory() as td:
        for name, script in fakes.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
        for name in fakes:
            old = with_env(CONSOLE_CORE_BIN=str(Path(td) / name),
                           ROUTE_ATTENTION_RUST_CHECK=None,
                           CHANNEL_TASK_RUST_CHECK=None)
            try:
                probe(f"fake-{name}", base_data(),
                      malformed=name != "ok-false")
            finally:
                restore_env(old)
        # 假唤醒 plan (wakeParent=0 合法形状) 在必不唤醒/必抛
        # 类别下造绿必须被护栏拒绝且数据不变
        fake = Path(td) / "plausible-wake"
        fake.write_text(fake_value({"wakeParent": 0}))
        fake.chmod(0o755)
        fake_null = Path(td) / "plausible-null"
        fake_null.write_text(fake_value({"wakeParent": None}))
        fake_null.chmod(0o755)
        category_setups = [
            ("noop-paused-parent", base_data(parent_state="paused"),
             ("task", "t-1")),
            ("noop-running-parent", base_data(parent_state="running"),
             ("task", "t-1")),
            ("noop-ghost-parent", base_data(),
             ("value", {"parent": "ghost"})),
            ("noop-falsy-parent", base_data(),
             ("value", {"parent": None})),
            ("error-child-missing-parent", base_data(),
             ("value", {})),
            ("error-child-nondict", base_data(), ("value", ["x"])),
            ("error-parent-unhashable", base_data(),
             ("value", {"parent": ["p"]})),
        ]
        data = base_data()
        del data["tasks"]["p"]["state"]
        category_setups.append(("error-parent-missing-state", data,
                                ("task", "t-1")))
        data = base_data()
        data["tasks"]["t-9"] = "junk"
        category_setups.append(("error-entry-nondict", data,
                                ("task", "t-1")))
        data = base_data()
        del data["tasks"]["t-9"]["parent"]
        category_setups.append(("error-entry-missing-parent", data,
                                ("task", "t-1")))
        data = base_data()
        del data["tasks"]["t-2"]["state"]
        category_setups.append(("error-sibling-missing-state", data,
                                ("task", "t-1")))
        data = base_data()
        data["tasks"]["t-2"]["state"] = ["running"]
        category_setups.append(("error-sibling-unhashable-state", data,
                                ("task", "t-1")))
        for label, data, spec in category_setups:
            for bin_name in ("plausible-wake", "plausible-null"):
                # noop 类别下 null 是合法 plan, 不探; error 类别
                # 下 null 同样造绿拒绝
                if label.startswith("noop-") and bin_name == "plausible-null":
                    continue
                old = with_env(CONSOLE_CORE_BIN=str(Path(td) / bin_name),
                               ROUTE_ATTENTION_RUST_CHECK=None,
                               CHANNEL_TASK_RUST_CHECK=None)
                try:
                    probe(f"category-{label}-{bin_name}", data, spec,
                          malformed=True)
                finally:
                    restore_env(old)
        # 合法 wake plan 形状但 transition 二次守卫拒绝 (channel
        # 回 ok 非 apply/noop): apply 前 fail-closed 数据不变。
        # 假二进制按 argv 分发: route 回 wake plan, channel 回 ok
        fake = Path(td) / "wake-transition-guard"
        fake.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = channel-task-check ]; then\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":\"ok\"}]}'\nelse\n"
            "echo '" + json.dumps({"ok": True, "results": [
                {"status": "ok", "value": {"wakeParent": 0}}]})
            + "'\nfi\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("plausible-transition-guard", base_data())
        finally:
            restore_env(old)
        # 非法 UTF-8 stdout
        fake = Path(td) / "bad-utf8"
        fake.write_bytes(b"#!/bin/sh\nprintf '\\377\\376'\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("fake-bad-utf8", base_data())
        finally:
            restore_env(old)
        # 超时
        fake = Path(td) / "slow"
        fake.write_text("#!/bin/sh\nsleep 3\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("fake-timeout", base_data())
        finally:
            restore_env(old)
        # capture: 子进程 env/stdin 无 secret, env 仅 PATH,
        # instruction/title/body/items/created_at 正文不传
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":{\"wakeParent\":null}}]}'\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-after-child"
        data = base_data(
            child_kw={"instruction": marker,
                      "goalContract": {"note": marker}},
            items=[att("a-1", "reply", "p", title=marker, body=marker,
                       items=[marker], created_at=marker)])
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None,
                       FAKE_API_KEY=marker, CONSOLE_EVENT_SECRET=marker)
        try:
            s = make_store(data)
            check("capture:after-child", ("ok", None),
                  norm_exc(lambda: s._after_child_terminal(
                      s._data["tasks"]["t-1"])))
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        check("capture:argv", True, "route-attention-check --stdin" in text)
        check("capture:kind", True, "after_child_terminal" in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
    # 协议畸形 exit 2
    binp = ct._console_core_bin()
    store = make_store(base_data())
    valid, _c, _t, _i = ct._after_child_case(
        store, store._data["tasks"]["t-1"])
    bad_status = copy.deepcopy(valid)
    bad_status["lookup"]["status"] = "bogus"
    bad_tasks = copy.deepcopy(valid)
    bad_tasks["tasks"] = {}
    no_lookup = copy.deepcopy(valid)
    del no_lookup["lookup"]
    for label, payload in [("empty-cases", {"cases": []}),
                           ("unknown-kind", {"cases": [{"kind": "nope"}]}),
                           ("missing-fields", {"cases": [
                               {"kind": "after_child_terminal"}]}),
                           ("bad-lookup-status",
                            {"cases": [bad_status]}),
                           ("tasks-not-array", {"cases": [bad_tasks]}),
                           ("missing-lookup", {"cases": [no_lookup]})]:
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=10, env={"PATH": os.environ.get("PATH", "")})
        check(f"protocol:{label}", 2, proc.returncode)


def main():
    cases = CASES[::4] if QUICK else CASES
    results, err = run_rust(cases)
    if results is None:
        print(f"SKIP matrix-after-child-terminal: {err} "
              f"(未接通, 硬失败)")
        return 1
    compare_protocol(cases, results)
    print(f"matrix-after-child-terminal: {len(cases)} cases, "
          f"{len(fails)} mismatches")
    thin = thin_shell_checks()
    print(f"thin-shell: {thin} checks, {len(fails)} mismatches total")
    failclosed_checks()
    print(f"rollback/failclosed/capture done, "
          f"{len(fails)} mismatches total")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
