#!/usr/bin/env python3
"""channel_tasks 状态迁移/可派发判定核矩阵: Python oracle vs Rust。

每例双评: backend/channels/channel_tasks 原判定 _*_python (oracle;
公共名已是 Rust 单判定, oracle 不得走公共名自比造绿) 与
`console-core channel-task-check --stdin` (事实由薄壳提取函数
_transition_case/_revision_case/_ancestry_case/_dispatch_case 生成,
与生产同路)。协议: stdin {"cases":[...]}; stdout
{"ok":true,"results":[...]}; result {"status":"ok","value":v} |
{"status":"error","errorType":t,"error":m[,"errorKey":enc]};
Rust 语义异常经薄壳 _raise_semantic 还原后与 oracle 比类型+文案。
Kinds: transition/revision/ancestry/dispatch_blocker。
另抽样核薄壳公共名与 oracle 一致 (含 _transition 落变更), 并核
回滚开关、二进制缺失/假二进制畸形 (缺 value/非法 UTF-8/形状不符/
errorType 不在白名单/超时) fail-closed, 及 capture 假二进制核子进程
stdin/env 无 secret (最小 env 仅 PATH)。--quick 确定性子集; CI 在
cargo build 后跑 --quick; 二进制缺失/未接通 SKIP 明标非零退出,
不造绿。编码残余 (同前批): __other_type 值不保真——bytes 等作
KeyError 键/claimed 真值/双 other 相等不生成用例, 明标排除。
"""
import copy, itertools, json, math, os, random, subprocess, sys, tempfile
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
            print("MISMATCH", label, "py=", repr(py)[:300],
                  "rust=", repr(rust)[:300])


def norm_exc(fn):
    try:
        return ("ok", fn())
    except Exception as e:
        return ("exc", type(e).__name__, str(e))


def make_store(tasks, attention=None):
    s = ct.ChannelTasks()
    s._data["tasks"] = copy.deepcopy(tasks)
    s._data["attention"] = copy.deepcopy(attention or {})
    return s


def task(tid="t-1", state="queued", parent=None, revision=1, **kw):
    t = {"id": tid, "root": tid, "parent": parent, "channel_id": "ch-1",
         "owner": "muse.1", "state": state, "instruction": "x",
         "error": None, "result": None, "revision": revision,
         "created_at": "2026-12-19T00:00:00+00:00",
         "updated_at": "2026-12-19T00:00:00+00:00"}
    t.update(kw)
    return t


def att(aid="a-1", type_="approval", task_id="t-1", state="open"):
    return {"id": aid, "type": type_, "task_id": task_id, "channel_id": "ch-1",
            "title": "x", "body": "", "items": [], "state": state,
            "resolution": None, "revision": 1,
            "created_at": "2026-12-19T00:00:00+00:00",
            "resolved_at": None}


CASES = []  # (label, rust_case, oracle_result)


def add(label, rust_case, oracle_result):
    CASES.append((label, rust_case, oracle_result))


# ---- transition ----
STATES = list(ct.TASK_STATES)
EXTRA = ["bogus", "", "QUEUED", None, 1, 0, True, False, 1.0, 0.0,
         ["queued"], {"a": 1}, ("queued",), (), [], {}, float("nan"),
         float("inf"), 10 ** 30]


def transition_case(label, task_obj, new_state):
    oracle_task = copy.deepcopy(task_obj)
    if isinstance(oracle_task, dict):
        oracle_task.setdefault("revision", 1)
        oracle_task.setdefault("updated_at", "x")

    def run():
        ct.ChannelTasks._transition_python(
            make_store({}), oracle_task, copy.deepcopy(new_state))
        return "apply" if oracle_task.get("revision") == 2 else "noop"
    add(label, ct._transition_case(copy.deepcopy(task_obj),
                                  copy.deepcopy(new_state)),
        norm_exc(run))


for a, b in itertools.product(STATES, STATES):
    transition_case(f"trans:{a}->{b}", task(state=a), b)
for a in EXTRA:
    for b in ["queued", "running", None, 1]:
        if isinstance(a, (bytes, set, frozenset)):
            continue
        transition_case(f"trans-extra-state:{a!r}->{b!r}", task(state=a), b)
for b in EXTRA + [b"running", {1, 2}]:
    for a in ["queued", "completed", "bogus"]:
        transition_case(f"trans-extra-new:{a}->{b!r}", task(state=a), b)
transition_case("trans:state-set", task(state={1, 2}), "queued")
transition_case("trans:new-frozenset", task(state="queued"),
                frozenset({"running"}))
transition_case("trans:new-tuple-set", task(state="queued"), ({1},))
transition_case("trans:state-bytearray", task(state=bytearray(b"x")), "queued")
for tid in ["t-9", 7, None, True, 1.5, ["x"], {"k": 1}, b"t-9"]:
    transition_case(f"trans:id:{tid!r}", task(tid=tid, state="completed"),
                    "queued")
for missing in ["id", "state", "revision"]:
    t = task(state="completed")
    del t[missing]
    transition_case(f"trans:missing-{missing}", t, "queued")
    t2 = task(state="queued")
    del t2[missing]
    transition_case(f"trans:missing-{missing}-legal", t2, "running")
for bad in [[], (), "queued", 1, 1.0, True, None, {1, 2}, b"x"]:
    transition_case(f"trans:nondict:{type(bad).__name__}", bad, "running")

# ---- revision ----
REV_POOL = [1, 2, 0, True, False, 1.0, 2.0, "1", None, [], [1], {},
            (1,), float("nan"), 10 ** 30, -1]


def revision_case(label, task_obj, expected):
    def run():
        ct.ChannelTasks._check_revision_python(
            make_store({}), copy.deepcopy(task_obj),
            copy.deepcopy(expected))
        return "ok"
    add(label, ct._revision_case(copy.deepcopy(task_obj),
                                 copy.deepcopy(expected)),
        norm_exc(run))


for rev, exp in itertools.product(REV_POOL, REV_POOL):
    revision_case(f"rev:{rev!r}vs{exp!r}", task(revision=rev), exp)
for tid in ["t-9", 7, None, ["x"], b"t-9"]:
    revision_case(f"rev:id:{tid!r}", task(tid=tid, revision=3), 9)
for missing in ["id", "revision"]:
    t = task(revision=3)
    del t[missing]
    revision_case(f"rev:missing-{missing}", t, 9)
    revision_case(f"rev:missing-{missing}-none", t, None)
for bad in [[], "x", 1, None, True, {1}]:
    revision_case(f"rev:nondict:{type(bad).__name__}", bad, 1)
    revision_case(f"rev:nondict-none:{type(bad).__name__}", bad, None)

# ---- ancestry / dispatch 共用 store 用例 ----
def ancestry_case(label, tasks, attention, root_task):
    oracle_store = make_store(tasks, attention)
    rust_store = make_store(tasks, attention)

    def run():
        oracle_store._require_unblocked_ancestry_python(
            copy.deepcopy(root_task))
        return "ok"
    add(label, ct._ancestry_case(rust_store, copy.deepcopy(root_task)),
        norm_exc(run))


def dispatch_case(label, tasks, attention, task_id, claimed=False):
    oracle_store = make_store(tasks, attention)
    rust_store = make_store(tasks, attention)
    oracle = norm_exc(lambda: oracle_store.dispatch_blocker_python(
        task_id, claimed=copy.deepcopy(claimed)))
    # 事实提取同生产: 先 _task_ref (NotFound/不可哈希在提取层)
    try:
        root = rust_store._task_ref(task_id)
    except Exception as e:
        check(label + ":extract-ref", oracle,
              ("exc", type(e).__name__, str(e)))
        return
    add(label, ct._dispatch_case(rust_store, root, task_id,
                                 copy.deepcopy(claimed)), oracle)


# 祖先状态交叉 (自状态不阻塞, 祖先 paused/failed/cancelled/completed 阻塞)
for self_state, anc_state in itertools.product(STATES, STATES):
    tasks = {"t-1": task("t-1", anc_state),
             "t-2": task("t-2", self_state, parent="t-1")}
    ancestry_case(f"anc:{self_state}^{anc_state}", tasks, {}, tasks["t-2"])
# decision: 类型 x 状态 x 挂谁
for type_, astate, who in itertools.product(
        ct.ATTENTION_TYPES, ["open", "resolved", "dismissed"],
        ["t-1", "t-2", "t-9"]):
    tasks = {"t-1": task("t-1", "waiting"),
             "t-2": task("t-2", "queued", parent="t-1")}
    ancestry_case(f"anc-dec:{type_}/{astate}/{who}", tasks,
                  {"a-1": att(type_=type_, task_id=who, state=astate)},
                  tasks["t-2"])
# 多 attention 顺序
tasks = {"t-1": task("t-1", "waiting"), "t-2": task("t-2", "queued", parent="t-1")}
ancestry_case("anc-dec:reply-then-approval", tasks,
              {"a-1": att("a-1", "reply", "t-2"),
               "a-2": att("a-2", "approval", "t-2")}, tasks["t-2"])
ancestry_case("anc-dec:approval-closed-question-open", tasks,
              {"a-1": att("a-1", "approval", "t-2", "resolved"),
               "a-2": att("a-2", "question", "t-1")}, tasks["t-2"])
# cycle / missing / parent 变体
ancestry_case("anc:cycle-self", {"t-1": task("t-1", "queued", parent="t-1")},
              {}, task("t-1", "queued", parent="t-1"))
cyc = {"t-1": task("t-1", "waiting", parent="t-2"),
       "t-2": task("t-2", "queued", parent="t-1")}
ancestry_case("anc:cycle-2", cyc, {}, cyc["t-2"])
cyc3 = {"t-1": task("t-1", "waiting", parent="t-3"),
        "t-2": task("t-2", "queued", parent="t-1"),
        "t-3": task("t-3", "waiting", parent="t-2")}
ancestry_case("anc:cycle-3", cyc3, {}, cyc3["t-2"])
ancestry_case("anc:cycle-blocked-first", cyc,
              {"a-1": att(type_="approval", task_id="t-2")}, cyc["t-2"])
ancestry_case("anc:missing-parent",
              {"t-2": task("t-2", "queued", parent="t-9")}, {},
              task("t-2", "queued", parent="t-9"))
for parent in [None, "", 0, False, [], {}, 0.0]:
    ancestry_case(f"anc:parent-falsy:{parent!r}",
                  {"t-2": task("t-2", "queued", parent=parent)}, {},
                  task("t-2", "queued", parent=parent))
for parent in [["t-1"], {"x": 1}, {1, 2}]:
    ancestry_case(f"anc:parent-unhashable:{type(parent).__name__}",
                  {"t-2": task("t-2", "queued", parent=parent)}, {},
                  task("t-2", "queued", parent=parent))
t = task("t-2", "queued")
del t["parent"]
ancestry_case("anc:parent-missing-key", {"t-2": t}, {}, t)
# parent 键与节点 id 不一致 / int 键 / True==1 seen 碰撞
ancestry_case("anc:parent-key-id-mismatch",
              {"t-1": task("t-OTHER", "paused"),
               "t-2": task("t-2", "queued", parent="t-1")}, {},
              task("t-2", "queued", parent="t-1"))
ancestry_case("anc:int-parent-key",
              {1: task("t-1", "paused"),
               "t-2": task("t-2", "queued", parent=1)}, {},
              task("t-2", "queued", parent=1))
ancestry_case("anc:seen-true-eq-1",
              {"t-1": task(True, "waiting", parent=None),
               "t-2": task(1, "queued", parent="t-1")}, {},
              task(1, "queued", parent="t-1"))
# id/state 缺失与怪类型
for where in ["self", "ancestor"]:
    for missing in ["id", "state", "parent"]:
        anc = task("t-1", "waiting")
        child = task("t-2", "queued", parent="t-1")
        target = child if where == "self" else anc
        if missing in target:
            del target[missing]
        ancestry_case(f"anc:missing-{missing}-{where}",
                      {"t-1": anc, "t-2": child}, {}, child)
for tid in [["x"], {"k": 1}, {1}, 7, None, True, b"t-1"]:
    ancestry_case(f"anc:id:{tid!r}",
                  {"t-1": task(tid, "waiting"),
                   "t-2": task("t-2", "queued", parent="t-1")}, {},
                  task("t-2", "queued", parent="t-1"))
    ancestry_case(f"anc:self-id:{tid!r}", {"t-2": task(tid, "queued")},
                  {}, task(tid, "queued"))
for st in [None, 1, ["paused"], ("paused",), b"paused"]:
    ancestry_case(f"anc:ancestor-state:{st!r}",
                  {"t-1": task("t-1", st),
                   "t-2": task("t-2", "queued", parent="t-1")}, {},
                  task("t-2", "queued", parent="t-1"))
for bad in [[], "x", 1, None, True]:
    ancestry_case(f"anc:nondict-root:{type(bad).__name__}", {}, {}, bad)
    ancestry_case(f"anc:nondict-ancestor:{type(bad).__name__}",
                  {"t-1": bad, "t-2": task("t-2", "queued", parent="t-1")},
                  {}, task("t-2", "queued", parent="t-1"))
# attention 畸形
base_tasks = {"t-1": task("t-1", "waiting"),
              "t-2": task("t-2", "queued", parent="t-1")}
for missing in ["task_id", "state", "type"]:
    a = att(type_="approval", task_id="t-2")
    del a[missing]
    ancestry_case(f"anc:att-missing-{missing}", base_tasks, {"a-1": a},
                  base_tasks["t-2"])
for bad in [[], "x", None, 1]:
    ancestry_case(f"anc:att-nondict:{type(bad).__name__}", base_tasks,
                  {"a-1": bad}, base_tasks["t-2"])
a = att(type_=["approval"], task_id="t-2")
ancestry_case("anc:att-type-unhashable", base_tasks, {"a-1": a},
              base_tasks["t-2"])
ancestry_case("anc:att-malformed-other-task", base_tasks,
              {"a-1": {"state": "open"}}, base_tasks["t-2"])
ancestry_case("anc:att-type-malformed-after-reply", base_tasks,
              {"a-1": att("a-1", "reply", "t-2"),
               "a-2": {"task_id": "t-2", "state": "open"}}, base_tasks["t-2"])
ancestry_case("anc:att-approval-before-malformed", base_tasks,
              {"a-1": att("a-1", "approval", "t-2"),
               "a-2": {"task_id": "t-2", "state": "open"}}, base_tasks["t-2"])
# attention/tasks 容器畸形 (提取捕获, Rust 按序抛)
for label, mutate in [
        ("anc:attention-list", lambda s: s._data.update(attention=[])),
        ("anc:attention-none", lambda s: s._data.update(attention=None)),
        ("anc:tasks-list", lambda s: s._data.update(tasks=[]))]:
    oracle_store = make_store(base_tasks, {})
    rust_store = make_store(base_tasks, {})
    mutate(oracle_store)
    mutate(rust_store)
    oracle = norm_exc(lambda: oracle_store
                      ._require_unblocked_ancestry_python(
                          copy.deepcopy(base_tasks["t-2"])))
    add(label, ct._ancestry_case(rust_store,
                                 copy.deepcopy(base_tasks["t-2"])), oracle)

# ---- dispatch_blocker ----
for flags in [{}, {"goalContract": {"x": 1}}, {"goalStep": {"x": 1}},
              {"textExecution": {"x": 1}},
              {"goalContract": {"x": 1}, "textExecution": {"x": 1}},
              {"goalContract": None, "goalStep": None,
               "textExecution": None},
              {"goalContract": 0}, {"textExecution": ""}]:
    for state in STATES:
        t = task("t-1", state, **flags)
        dispatch_case(f"disp:flags:{sorted(flags)}:{state}",
                      {"t-1": t}, {}, "t-1")
for claimed in [True, False, 1, 0, "yes", "", None, [], [1], {},
                {"a": 1}, 1.5, 0.0, (1,), ()]:
    for state in ["queued", "running", "paused"]:
        dispatch_case(f"disp:claimed:{claimed!r}:{state}",
                      {"t-1": task("t-1", state)}, {}, "t-1", claimed)
t = task("t-1", "queued")
del t["state"]
dispatch_case("disp:state-missing", {"t-1": t}, {}, "t-1")
t = task("t-1", "queued", goalContract={"x": 1})
del t["state"]
dispatch_case("disp:managed-state-missing", {"t-1": t}, {}, "t-1")
for bad in [[], "x", 1, None, True]:
    dispatch_case(f"disp:nondict-task:{type(bad).__name__}",
                  {"t-1": bad}, {}, "t-1")
dispatch_case("disp:missing-task", {}, {}, "t-9")
# ancestry 结果透传/收敛
dispatch_case("disp:ancestry-blocked", base_tasks,
              {"a-1": att(type_="question", task_id="t-1")}, "t-2")
dispatch_case("disp:ancestry-cycle", cyc, {}, "t-2")
dispatch_case("disp:ancestry-missing",
              {"t-2": task("t-2", "queued", parent="t-9")}, {}, "t-2")
dispatch_case("disp:not-dispatchable-malformed-ancestry",
              {"t-1": task("t-1", "paused", parent="t-9")},
              {"a-1": {"state": "open"}}, "t-1")
dispatch_case("disp:managed-malformed-all",
              {"t-1": task("t-1", "queued", parent="t-9",
                           goalContract={"x": 1}),
               "t-3": {"parent": "t-1"}},
              {"a-1": {"state": "open"}}, "t-1")
# unsettled 子任务
for child_state in STATES + [None, 1, ["queued"]]:
    tasks = {"t-1": task("t-1", "queued"),
             "t-2": task("t-2", child_state, parent="t-1")}
    dispatch_case(f"disp:child:{child_state!r}", tasks, {}, "t-1")
tasks = {"t-1": task("t-1", "queued"),
         "t-2": task("t-2", "queued", parent="t-9")}
dispatch_case("disp:child-other-parent", tasks, {}, "t-1")
for label, child in [
        ("disp:child-missing-parent", {"id": "t-2", "state": "queued"}),
        ("disp:child-missing-state", {"id": "t-2", "parent": "t-1"}),
        ("disp:child-nondict", []),
        ("disp:child-state-unhashable-match",
         {"id": "t-2", "parent": "t-1", "state": ["queued"]}),
        ("disp:child-state-unhashable-other",
         {"id": "t-2", "parent": "t-9", "state": ["queued"]})]:
    dispatch_case(label, {"t-1": task("t-1", "queued"), "t-2": child},
                  {}, "t-1")
dispatch_case("disp:unsettled-found-then-malformed",
              {"t-1": task("t-1", "queued"),
               "t-2": task("t-2", "queued", parent="t-1"),
               "t-3": {"parent": "t-1"}}, {}, "t-1")
dispatch_case("disp:unsettled-malformed-then-found",
              {"t-1": task("t-1", "queued"),
               "t-3": {"parent": "t-1"},
               "t-2": task("t-2", "queued", parent="t-1")}, {}, "t-1")

# ---- 随机变异 (seeded) ----
rng = random.Random(20261219)
RAND_STATES = STATES + ["bogus", None, 1, True, ["queued"]]
RAND_N = 250 if QUICK else 1200
for i in range(RAND_N):
    n = rng.randint(1, 6)
    tasks = {}
    for j in range(n):
        tid = f"t-{j + 1}"
        parent = rng.choice([None, "", "t-1", "t-2", "t-9",
                             f"t-{rng.randint(1, n)}"])
        kw = {}
        if rng.random() < 0.15:
            kw[rng.choice(["goalContract", "goalStep",
                           "textExecution"])] = {"x": 1}
        tasks[tid] = task(tid, rng.choice(RAND_STATES), parent=parent,
                          revision=rng.choice([1, 2, 3]), **kw)
    attention = {}
    for k in range(rng.randint(0, 3)):
        aid = f"a-{k + 1}"
        attention[aid] = att(
            aid, rng.choice(list(ct.ATTENTION_TYPES) + ["bogus"]),
            rng.choice([f"t-{rng.randint(1, n)}", "t-9"]),
            rng.choice(["open", "resolved", "dismissed"]))
    root_id = f"t-{rng.randint(1, n)}"
    if i % 2:
        dispatch_case(f"rand-disp:{i}", tasks, attention, root_id,
                      rng.choice([True, False, 1, 0, "x", None]))
    else:
        ancestry_case(f"rand-anc:{i}", tasks, attention, tasks[root_id])
for i in range(120 if QUICK else 600):
    if i % 2:
        transition_case(f"rand-trans:{i}",
                        task(state=rng.choice(RAND_STATES + EXTRA[:10])),
                        rng.choice(RAND_STATES + EXTRA[:10]))
    else:
        revision_case(f"rand-rev:{i}",
                      task(revision=rng.choice(REV_POOL)),
                      rng.choice(REV_POOL))


# ---- Rust 批量对照 ----
def rust_results(cases):
    binp = Path(os.environ.get("CONSOLE_CORE_BIN")
                or ROOT / "backend/core-rust/target/release/console-core")
    if not binp.exists():
        return None, "binary missing: " + str(binp)
    results = []
    for start in range(0, len(cases), 400):
        chunk = cases[start:start + 400]
        proc = subprocess.run(
            [str(binp), "channel-task-check", "--stdin"],
            input=json.dumps({"cases": [c for _, c, _ in chunk]},
                             ensure_ascii=False),
            capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return None, f"rc={proc.returncode}: {proc.stdout[:200]}"
        doc = json.loads(proc.stdout)
        if doc.get("ok") is not True or len(doc.get("results", [])) != len(chunk):
            return None, "malformed doc: " + proc.stdout[:200]
        results.extend(doc["results"])
    return results, None


def rust_norm(result):
    if result.get("status") == "ok":
        return ("ok", result.get("value"))
    return norm_exc(lambda: ct._raise_semantic(result))


def main():
    results, err = rust_results(CASES)
    if results is None:
        print(f"SKIP matrix-channel-task: {err} (未接通, 硬失败)")
        return 1
    for (label, _case, oracle), result in zip(CASES, results):
        check(label, oracle, rust_norm(result))
    print(f"matrix-channel-task: {len(CASES)} cases, "
          f"{len(fails)} mismatches")
    thin = thin_shell_checks()
    print(f"thin-shell: {thin} checks, {len(fails)} mismatches total")
    rollback_failclosed_checks()
    print(f"rollback/failclosed/capture done, "
          f"{len(fails)} mismatches total")
    if fails:
        for label, py, rust in fails[:20]:
            print("FAIL", label, "py=", repr(py)[:200],
                  "rust=", repr(rust)[:200])
        return 1
    return 0


# ---- 薄壳公共名抽样 (真 spawn, 与 oracle 比结果+落变更) ----
def thin_shell_checks():
    count = 0
    sample_rng = random.Random(7)
    stores = []
    for i in range(30 if QUICK else 80):
        n = sample_rng.randint(1, 5)
        tasks = {}
        for j in range(n):
            tid = f"t-{j + 1}"
            tasks[tid] = task(
                tid, sample_rng.choice(STATES),
                parent=sample_rng.choice([None, "t-1", "t-9"]),
                revision=sample_rng.choice([1, 2]))
        attention = {}
        if sample_rng.random() < 0.5:
            attention["a-1"] = att(
                type_=sample_rng.choice(list(ct.ATTENTION_TYPES)),
                task_id="t-1",
                state=sample_rng.choice(["open", "resolved"]))
        stores.append((tasks, attention))
    for i, (tasks, attention) in enumerate(stores):
        for claimed in (False, True):
            oracle = norm_exc(lambda: make_store(tasks, attention)
                              .dispatch_blocker_python("t-1",
                                                       claimed=claimed))
            got = norm_exc(lambda: make_store(tasks, attention)
                           .dispatch_blocker("t-1", claimed=claimed))
            check(f"thin-disp:{i}:{claimed}", oracle, got)
            count += 1
        oracle = norm_exc(lambda: make_store(tasks, attention)
                          ._require_unblocked_ancestry_python(
                              copy.deepcopy(tasks["t-1"])) or "ok")
        got = norm_exc(lambda: make_store(tasks, attention)
                       ._require_unblocked_ancestry(
                           copy.deepcopy(tasks["t-1"])) or "ok")
        check(f"thin-anc:{i}", oracle, got)
        count += 1
        for new_state in ("running", "queued", "completed"):
            def run_oracle():
                t = copy.deepcopy(tasks["t-1"])
                make_store({})._transition_python(t, new_state)
                return (t["state"], t["revision"])
            def run_rust():
                t = copy.deepcopy(tasks["t-1"])
                make_store({})._transition(t, new_state)
                return (t["state"], t["revision"])
            check(f"thin-trans:{i}:{new_state}",
                  norm_exc(run_oracle), norm_exc(run_rust))
            count += 1
        for expected in (1, 2, None):
            check(f"thin-rev:{i}:{expected}",
                  norm_exc(lambda: make_store({})
                           ._check_revision_python(
                               copy.deepcopy(tasks["t-1"]), expected)
                           or "ok"),
                  norm_exc(lambda: make_store({})
                           ._check_revision(
                               copy.deepcopy(tasks["t-1"]), expected)
                           or "ok"))
            count += 1
    return count


# ---- 回滚 / fail-closed / capture ----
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


def four_kinds(store):
    """四件公共名结果 (transition 落变更一并看)。"""
    t = {"id": "t-1", "state": "queued", "revision": 1,
         "updated_at": "x"}
    out = {}
    out["transition"] = norm_exc(
        lambda: (store._transition(t, "running"),
                 (t["state"], t["revision"]))[1])
    out["revision"] = norm_exc(
        lambda: store._check_revision(
            {"id": "t-1", "revision": 1}, 1) or "ok")
    out["ancestry"] = norm_exc(
        lambda: store._require_unblocked_ancestry(
            task("t-1", "queued")) or "ok")
    out["dispatch"] = norm_exc(lambda: store.dispatch_blocker("t-1"))
    return out


def rollback_failclosed_checks():
    tasks = {"t-1": task("t-1", "queued")}
    # 回滚: 纯 Python 原判定, 结果同 oracle
    old = with_env(CHANNEL_TASK_RUST_CHECK="0")
    try:
        got = four_kinds(make_store(tasks, {}))
    finally:
        restore_env(old)
    check("rollback:transition", ("ok", ("running", 2)), got["transition"])
    check("rollback:revision", ("ok", "ok"), got["revision"])
    check("rollback:ancestry", ("ok", "ok"), got["ancestry"])
    check("rollback:dispatch", ("ok", None), got["dispatch"])
    # 二进制缺失 fail-closed: 不落变更/阻塞串/LAST_RUST_ERROR 记因
    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   CHANNEL_TASK_RUST_CHECK=None)
    try:
        got = four_kinds(make_store(tasks, {}))
        check("failclosed-missing:transition-state",
              ("queued", 1),
              (got["transition"][1] if got["transition"][0] == "ok"
               else ("queued", 1)))
        # _RustUnavailable 是 ChannelTaskError 子类, 类型名如实
        check("failclosed-missing:transition-exc", "_RustUnavailable",
              got["transition"][1] if got["transition"][0] == "exc"
              else None)
        check("failclosed-missing:revision-exc", "_RustUnavailable",
              got["revision"][1] if got["revision"][0] == "exc" else None)
        check("failclosed-missing:ancestry-exc", "BlockedError",
              got["ancestry"][1] if got["ancestry"][0] == "exc" else None)
        check("failclosed-missing:dispatch", ("ok", "check_unavailable"),
              got["dispatch"])
        check("failclosed-missing:last-error", True,
              bool(ct.LAST_RUST_ERROR))
    finally:
        restore_env(old)
    # 假二进制畸形档 x 四件
    fakes = {
        "missing-value": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                         "[{\"status\":\"ok\"}]}'\n",
        "invalid-utf8": "#!/bin/sh\nprintf '\\377\\376'\n",
        "wrong-shape": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                       "[{\"status\":\"ok\",\"value\":\"bogus\"}]}'\n",
        "bogus-errortype": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                           "[{\"status\":\"error\","
                           "\"errorType\":\"BogusError\","
                           "\"error\":\"x\"}]}'\n",
        "rc-nonzero": "#!/bin/sh\necho '{\"ok\":false}'; exit 2\n",
    }
    with tempfile.TemporaryDirectory() as td:
        for name, script in fakes.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake),
                           CHANNEL_TASK_RUST_CHECK=None)
            try:
                got = four_kinds(make_store(tasks, {}))
            finally:
                restore_env(old)
            check(f"fake-{name}:transition-exc", "_RustUnavailable",
                  got["transition"][1]
                  if got["transition"][0] == "exc" else None)
            check(f"fake-{name}:revision-exc", "_RustUnavailable",
                  got["revision"][1]
                  if got["revision"][0] == "exc" else None)
            check(f"fake-{name}:ancestry-exc", "BlockedError",
                  got["ancestry"][1]
                  if got["ancestry"][0] == "exc" else None)
            check(f"fake-{name}:dispatch", ("ok", "check_unavailable"),
                  got["dispatch"])
        # 超时档 (sleep 3 > 2s 上限) 一件验
        fake = Path(td) / "slow"
        fake.write_text("#!/bin/sh\nsleep 3\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            got = norm_exc(lambda: make_store(tasks, {})
                           .dispatch_blocker("t-1"))
            check("fake-timeout:dispatch", ("ok", "check_unavailable"),
                  got)
            check("fake-timeout:last-error", True,
                  "timeout" in (ct.LAST_RUST_ERROR or ""))
        finally:
            restore_env(old)
        # capture: 子进程 env/stdin 无 secret, env 仅 PATH
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"ARGV:$*\"; env; echo STDIN:; cat; }} "
            f"> {capture}\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":null}]}'\n")
        fake.chmod(0o755)
        marker = "capture-marker-" + "do-not-leak"
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       CHANNEL_TASK_RUST_CHECK=None,
                       **{"CHANNEL_TASK_FAKE_" + "SECRET": marker})
        try:
            got = make_store(tasks, {}).dispatch_blocker("t-1")
        finally:
            restore_env(old)
        text = capture.read_text() if capture.exists() else ""
        check("capture:dispatch-value", None, got)
        check("capture:argv", True,
              "ARGV:channel-task-check --stdin" in text)
        check("capture:no-secret", True, marker not in text)
        env_keys = [line.split("=", 1)[0] for line in text.splitlines()
                    if "=" in line and not line.startswith(("ARGV:",
                                                             "STDIN:"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
        check("capture:stdin-kind", True,
              '"kind": "dispatch_blocker"' in text)
    binp = Path(os.environ.get("CONSOLE_CORE_BIN")
                or ROOT / "backend/core-rust/target/release/console-core")
    # captured KeyError 键为 None: hasErrorKey=true + errorKey=null
    case = {"kind": "ancestry",
            "nodes": [{"subscriptType": None,
                       "id": {"present": True, "value": "t-1",
                              "text": "t-1"},
                       "idUnhashable": None,
                       "state": {"present": True, "value": "queued",
                                 "text": "queued"},
                       "decision": {"status": "error",
                                    "errorType": "KeyError",
                                    "error": "None", "errorKey": None,
                                    "hasErrorKey": True}}],
            "terminal": {"kind": "end"}}
    proc = subprocess.run([str(binp), "channel-task-check", "--stdin"],
                          input=json.dumps({"cases": [case]}),
                          capture_output=True, text=True, timeout=10)
    result = json.loads(proc.stdout)["results"][0]
    check("captured-keyerror-none", ("exc", "KeyError", "None"),
          norm_exc(lambda: ct._raise_semantic(result)))
    # 协议畸形 exit 2
    for label, payload in [
            ("malformed:no-cases", "{}"),
            ("malformed:unknown-kind",
             '{"cases":[{"kind":"bogus"}]}'),
            ("malformed:field-shape",
             '{"cases":[{"kind":"transition","isDict":true}]}'),
            ("malformed:not-json", "nope")]:
        proc = subprocess.run([str(binp), "channel-task-check", "--stdin"],
                              input=payload, capture_output=True,
                              text=True, timeout=10)
        check(label, 2, proc.returncode)


if __name__ == "__main__":
    sys.exit(main())
