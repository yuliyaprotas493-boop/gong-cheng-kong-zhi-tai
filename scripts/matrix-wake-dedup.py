#!/usr/bin/env python3
"""channel_tasks 唤醒去重判定核矩阵: Python oracle vs Rust（加速Rust8）。

每例双评: backend/channels/channel_tasks 原判定
_raise_failed_attention_python / _wake_task_after_attention_python
(oracle; 公共名已是 Rust 单判定, oracle 不得走公共名自比造绿) 与
`console-core route-attention-check --stdin` 新 kind raise_failed
(skip/raise) / wake_after_attention (noop/touch_blocked/queue/touch),
事实由薄壳提取函数 _raise_failed_case/_wake_case 生成, 与生产同路。
oracle 隔离判定: _new_attention/_touch/_transition_python 打桩记录
选路 (新建/touch/迁移执行留 Python, 薄壳对照另核落变更数据);
touch_blocked 与 touch 在 oracle 侧同为 touch, 矩阵归一比较,
blocked 精确枚举另由 targeted 期望值用例 + Rust 单测守。
另抽样核薄壳公共名与 oracle 一致 (含落变更对照), 并核回滚开关、
二进制缺失/假二进制畸形 (垃圾/缺 value/非法 UTF-8/错形状/错枚举/
bool/null/枚举与必抛形状类别不一致/超时) fail-closed 不新建不迁移
不 touch, 及 capture 假二进制核子进程 stdin/env 无 secret
(最小 env 仅 PATH)。--quick 确定性子集; CI 在 cargo build 后跑
--quick; 二进制缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余 (同前批): __other_type 值不保真——双 other 相等不生成
用例, 明标排除; raise 判定矩阵 task 的 instruction/error 保持
完好 (新建参数求值属判定后变更, 只在薄壳对照核); children 容器
与 lookup 同源 tasks 容器, childrenContainerError 经 store 不可达,
只在协议层注入核。
"""
import copy, itertools, json, os, random, subprocess, sys, tempfile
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


def make_store(tasks=None, attention=None, channels=None):
    s = ct.ChannelTasks()
    if tasks is not None:
        s._data["tasks"] = copy.deepcopy(tasks)
    if attention is not None:
        s._data["attention"] = copy.deepcopy(attention)
    if channels is not None:
        s._data["channels"] = copy.deepcopy(channels)
    return s


def task(tid="t-1", state="queued", **kw):
    t = {"id": tid, "root": tid, "parent": None, "channel_id": "ch-1",
         "owner": "muse.1", "state": state, "instruction": "do it",
         "error": "boom", "result": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00",
         "updated_at": "2026-12-19T00:00:00+00:00"}
    t.update(kw)
    return t


def att(aid="a-1", type_="approval", task_id="t-1", state="open", **kw):
    a = {"id": aid, "type": type_, "task_id": task_id, "channel_id": "ch-1",
         "title": "x", "body": "", "items": [],
         "state": state, "resolution": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00", "resolved_at": None}
    a.update(kw)
    return a


CASES = []  # (label, rust_case, oracle_result, rust_normalizer)


def add(label, rust_case, oracle_result, normalize=lambda v: v):
    CASES.append((label, rust_case, oracle_result, normalize))


# ---- raise_failed 去重 ----
def raise_case(label, attention, task_arg, tasks=None):
    store = make_store(tasks=tasks, attention=attention)
    case, _category = ct._raise_failed_case(store, copy.deepcopy(task_arg))

    def oracle():
        s = make_store(tasks=tasks, attention=attention)
        created = []
        s._new_attention = lambda *a, **k: created.append((a, k)) or {}
        s._raise_failed_attention_python(copy.deepcopy(task_arg))
        return "raise" if created else "skip"

    add(f"raise:{label}", case, norm_exc(oracle))


TYPES = list(ct.ATTENTION_TYPES)
STATES = ["open", "resolved", "dismissed", "cancelled", "bogus", None]
# 单条 类型×状态（task_id 匹配）+ 类型×task_id（open）
for ty, st in itertools.product(
        TYPES + ["bogus", "", None, 1, True, ["failed"], {"x": 1}], STATES):
    raise_case(f"single-{ty!r}-{st!r}",
               {"a-1": att(type_=ty, state=st)}, task())
for ty in TYPES + ["bogus", None]:
    for tid in ["t-1", "t-2", None, 1, True, ""]:
        raise_case(f"tid-{ty!r}-{tid!r}",
                   {"a-1": att(type_=ty, task_id=tid)}, task())
# 组合与短路顺序
COMBOS = [
    ("empty", []),
    ("closed-failed+open-question",
     [att(type_="failed", state="resolved"), att(aid="a-2", type_="question")]),
    ("question-then-failed",
     [att(type_="question"), att(aid="a-2", type_="failed")]),
    ("failed-other-then-failed",
     [att(type_="failed", task_id="t-2"), att(aid="a-2", type_="failed")]),
    ("bogus-then-failed",
     [att(type_="bogus"), att(aid="a-2", type_="failed")]),
    ("reply-takeover", [att(type_="reply"), att(aid="a-2", type_="takeover")]),
    ("failed-then-missing-type",
     [att(type_="failed"),
      {k: v for k, v in att(aid="a-2").items() if k != "type"}]),
    ("missing-type-then-failed",
     [{k: v for k, v in att().items() if k != "type"},
      att(aid="a-2", type_="failed")]),
    ("failed-then-nondict", [att(type_="failed"), ["x"]]),
    ("nondict-then-failed", [["x"], att(aid="a-2", type_="failed")]),
]
for label, items in COMBOS:
    raise_case(label, {f"a-{i}": a for i, a in enumerate(items)}, task())
for missing in ["task_id", "state", "type"]:
    a = att(type_="failed")
    del a[missing]
    raise_case(f"missing-{missing}", {"a-1": a}, task())
for bad in [["x"], "str", None, 5, True]:
    raise_case(f"nondict-{bad!r}", {"a-1": bad}, task())
# task 形状与 id 怪类型（跨类型相等）
raise_case("task-missing-id", {"a-1": att(type_="failed")},
           {k: v for k, v in task().items() if k != "id"})
for bad_task in [["x"], "str", None, 5, True]:
    raise_case(f"task-nondict-{bad_task!r}",
               {"a-1": att(type_="failed")}, bad_task)
for tid, item_tid in [(1, True), (1, 1.0), (1, "1"), (True, 1),
                      (None, None), ("", ""), (["t-1"], ["t-1"]),
                      (("t-1",), ("t-1",)), ("t-1", "t-1")]:
    raise_case(f"id-{tid!r}-{item_tid!r}",
               {"a-1": att(type_="failed", task_id=item_tid)},
               task(tid=tid))
    raise_case(f"id-raise-{tid!r}",
               {"a-1": att(type_="question", task_id=item_tid)},
               task(tid=tid))
# skip 时不查 instruction/error（判定后变更参数不求值）
t_no_instr = {k: v for k, v in task().items()
              if k not in ("instruction", "error")}
raise_case("skip-no-instruction", {"a-1": att(type_="failed")}, t_no_instr)
# 容器畸形 × task 形状（task id 先于容器抛）
for bad_container in [[], None, "x", 5]:
    store = make_store()
    store._data["attention"] = copy.deepcopy(bad_container)
    case, _ = ct._raise_failed_case(store, task())

    def oracle(bad_container=bad_container):
        s = make_store()
        s._data["attention"] = copy.deepcopy(bad_container)
        s._new_attention = lambda *a, **k: {}
        s._raise_failed_attention_python(task())
        return "raise"

    add(f"raise:container-{bad_container!r}", case, norm_exc(oracle))
    store = make_store()
    store._data["attention"] = copy.deepcopy(bad_container)
    case, _ = ct._raise_failed_case(
        store, {k: v for k, v in task().items() if k != "id"})

    def oracle2(bad_container=bad_container):
        s = make_store()
        s._data["attention"] = copy.deepcopy(bad_container)
        s._new_attention = lambda *a, **k: {}
        s._raise_failed_attention_python(
            {k: v for k, v in task().items() if k != "id"})
        return "raise"

    add(f"raise:container-noid-{bad_container!r}", case, norm_exc(oracle2))

# ---- wake_after_attention 选路 ----
def wake_case(label, tasks, attention, item, exact=None):
    store = make_store(tasks=tasks, attention=attention)
    case, _task, _category = ct._wake_case(store, copy.deepcopy(item))
    if exact is not None:
        add(f"wake-exact:{label}", case, ("ok", exact))
        return

    def oracle():
        s = make_store(tasks=tasks, attention=attention)
        calls = []
        s._touch = lambda t: calls.append("touch")
        s._transition_python = lambda t, st: calls.append(
            "queue" if st == "queued" else f"transition:{st}")
        s._wake_task_after_attention_python(copy.deepcopy(item))
        return calls[0] if calls else "noop"

    add(f"wake:{label}", case, norm_exc(oracle),
        lambda v: "touch" if v == "touch_blocked" else v)


OPEN_COMBOS = {
    "none": {},
    "approval": {"a-1": att(type_="approval")},
    "question": {"a-1": att(type_="question")},
    "failed": {"a-1": att(type_="failed")},
    "reply": {"a-1": att(type_="reply")},
    "takeover": {"a-1": att(type_="takeover")},
    "approval-resolved": {"a-1": att(type_="approval", state="resolved")},
    "approval-other": {"a-1": att(type_="approval", task_id="t-9")},
    "bogus": {"a-1": att(type_="bogus")},
    "question+approval": {"a-1": att(type_="question"),
                          "a-2": att(aid="a-2", type_="approval")},
}
CHILD_COMBOS = {
    "none": {},
    "unsettled": {"t-2": task(tid="t-2", state="running", parent="t-1")},
    "settled": {"t-2": task(tid="t-2", state="completed", parent="t-1")},
    "cancelled": {"t-2": task(tid="t-2", state="cancelled", parent="t-1")},
    "paused-child": {"t-2": task(tid="t-2", state="paused", parent="t-1")},
    "other-parent": {"t-2": task(tid="t-2", state="running", parent="t-9")},
}
# task state × open 组合 × children 组合 穷举
for state in ["queued", "running", "waiting", "paused", "failed",
              "completed", "cancelled", "bogus", None, 1, True]:
    for open_label, open_items in OPEN_COMBOS.items():
        for child_label, children in CHILD_COMBOS.items():
            tasks = {"t-1": task(state=state)}
            tasks.update(children)
            wake_case(f"{state!r}-{open_label}-{child_label}",
                      tasks, open_items, {"task_id": "t-1"})
# targeted 精确枚举（blocked 区分）
wake_case("blocked-approval", {"t-1": task(state="waiting")},
          OPEN_COMBOS["approval"], {"task_id": "t-1"}, exact="touch_blocked")
wake_case("blocked-question-paused", {"t-1": task(state="paused")},
          OPEN_COMBOS["question"], {"task_id": "t-1"}, exact="touch_blocked")
wake_case("queue-waiting-settled",
          {"t-1": task(state="waiting"), **CHILD_COMBOS["settled"]},
          {}, {"task_id": "t-1"}, exact="queue")
wake_case("touch-waiting-unsettled",
          {"t-1": task(state="waiting"), **CHILD_COMBOS["unsettled"]},
          {}, {"task_id": "t-1"}, exact="touch")
wake_case("noop-missing", {"t-1": task(state="waiting")},
          OPEN_COMBOS["approval"], {"task_id": "ghost"}, exact="noop")
# task 存在性 / item task_id 怪类型
for tid in [None, "", 0, False, "t-1", "ghost", 1, True, 1.0,
            ["t-1"], {"x": 1}]:
    tasks = {"t-1": task(state="waiting"), 1: task(tid=1, state="waiting")}
    wake_case(f"tid-{tid!r}", tasks, OPEN_COMBOS["approval"],
              {"task_id": tid})
wake_case("item-missing-task-id", {"t-1": task()}, {}, {"id": "a-1"})
for bad_item in [["x"], "str", None, 5]:
    wake_case(f"item-nondict-{bad_item!r}", {"t-1": task()}, {}, bad_item)
# 存量 task 非 dict / 缺字段
for stored in [5, "x", [], 0, False, None, True]:
    wake_case(f"stored-{stored!r}", {"t-1": stored},
              OPEN_COMBOS["approval"], {"task_id": "t-1"})
wake_case("task-missing-id", {"t-1": {k: v for k, v in
                                      task(state="waiting").items()
                                      if k != "id"}},
          OPEN_COMBOS["approval"], {"task_id": "t-1"})
wake_case("task-missing-state-blocked",
          {"t-1": {k: v for k, v in task().items() if k != "state"}},
          OPEN_COMBOS["approval"], {"task_id": "t-1"})
wake_case("task-missing-state",
          {"t-1": {k: v for k, v in task().items() if k != "state"}},
          {}, {"task_id": "t-1"})
# open 扫描畸形 × 存在性（noop 不查条目）
for missing in ["task_id", "state", "type"]:
    a = att(type_="approval")
    del a[missing]
    wake_case(f"open-missing-{missing}", {"t-1": task(state="waiting")},
              {"a-1": a}, {"task_id": "t-1"})
    wake_case(f"open-missing-{missing}-noop", {"t-1": task()},
              {"a-1": a}, {"task_id": "ghost"})
for bad in [["x"], "str", None, 5]:
    wake_case(f"open-nondict-{bad!r}", {"t-1": task(state="waiting")},
              {"a-1": bad}, {"task_id": "t-1"})
for ty in [["approval"], {"x": 1}, 1, None, True]:
    wake_case(f"open-type-{ty!r}", {"t-1": task(state="waiting")},
              {"a-1": att(type_=ty)}, {"task_id": "t-1"})
# set 类型走 frozenset 特殊路径（不抛不可哈希）
wake_case("open-type-set", {"t-1": task(state="waiting")},
          {"a-1": att(type_=set())}, {"task_id": "t-1"})
# 容器畸形
for bad_container in [[], None, "x", 5]:
    store = make_store(tasks={"t-1": task(state="waiting")})
    store._data["attention"] = copy.deepcopy(bad_container)
    case, _t, _c = ct._wake_case(store, {"task_id": "t-1"})

    def oracle(bad_container=bad_container):
        s = make_store(tasks={"t-1": task(state="waiting")})
        s._data["attention"] = copy.deepcopy(bad_container)
        s._touch = lambda t: None
        s._wake_task_after_attention_python({"task_id": "t-1"})
        return "touch"

    add(f"wake:container-{bad_container!r}", case, norm_exc(oracle),
        lambda v: "touch" if v == "touch_blocked" else v)
# children 短路与全扫
MALFORMED_CHILDREN = {
    "nondict": {"t-2": ["x"]},
    "missing-parent": {"t-2": {k: v for k, v in task(tid="t-2").items()
                               if k != "parent"}},
    "missing-state": {"t-2": task(tid="t-2", parent="t-1",
                                  state="running")},
    "unhashable-state": {"t-2": task(tid="t-2", parent="t-1",
                                     state=["running"])},
    "set-state": {"t-2": task(tid="t-2", parent="t-1", state=set())},
    "other-parent-missing-state": {"t-2": task(tid="t-2", parent="t-9")},
}
del MALFORMED_CHILDREN["missing-state"]["t-2"]["state"]
del MALFORMED_CHILDREN["other-parent-missing-state"]["t-2"]["state"]
for label, children in MALFORMED_CHILDREN.items():
    for state, open_items in [("waiting", {}),
                              ("waiting", OPEN_COMBOS["approval"]),
                              ("paused", {}),
                              ("queued", {})]:
        tasks = {"t-1": task(state=state)}
        tasks.update(children)
        wake_case(f"child-{label}-{state}-{bool(open_items)}",
                  tasks, open_items, {"task_id": "t-1"})
# waiting 全扫: unsettled 在前、畸形在后仍抛
tasks = {"t-1": task(state="waiting"),
         "t-2": task(tid="t-2", state="running", parent="t-1"),
         "t-3": ["x"]}
wake_case("child-unsettled-then-malformed", tasks, {}, {"task_id": "t-1"})
tasks = {"t-1": task(state="waiting"),
         "t-2": task(tid="t-2", state="completed", parent="t-1"),
         "t-3": task(tid="t-3", state="failed", parent="t-1")}
wake_case("child-failed-unsettled", tasks, {}, {"task_id": "t-1"})

# ---- 随机变异 ----
rng = random.Random(20261219)
N_RAND = 100 if QUICK else 400
for i in range(N_RAND):
    n = rng.randrange(0, 6)
    items = {}
    for j in range(n):
        a = att(aid=f"a-{j}",
                type_=rng.choice(TYPES + ["bogus", None]),
                task_id=rng.choice(["t-1", "t-2", None]),
                state=rng.choice(STATES[:4]))
        if rng.random() < 0.1:
            a.pop(rng.choice(["type", "state", "task_id"]), None)
        items[f"a-{j}"] = a
    raise_case(f"rand{i}", items, task())
    tasks = {"t-1": task(state=rng.choice(
        ["queued", "running", "waiting", "paused", "failed",
         "completed", "cancelled"]))}
    for j in range(rng.randrange(0, 4)):
        tasks[f"t-{j + 2}"] = task(
            tid=f"t-{j + 2}", parent=rng.choice(["t-1", "t-9", None]),
            state=rng.choice(["queued", "running", "waiting", "paused",
                              "failed", "completed", "cancelled"]))
    wake_case(f"rand{i}", tasks, items,
              {"task_id": rng.choice(["t-1", "ghost", None])})


def run_rust(cases):
    binp = ct._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary missing: {binp}"
    results = []
    for i in range(0, len(cases), 400):
        chunk = cases[i:i + 400]
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps({"cases": [c for _, c, _, _ in chunk]},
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


def norm_rust(result, normalize):
    if result["status"] == "error":
        try:
            ct._raise_semantic(result)
        except Exception as e:
            return ("exc", type(e).__name__, str(e))
        return ("exc", "?", "?")
    return ("ok", normalize(result["value"]))


# ---- 薄壳公共名抽样（含落变更对照）----
def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()
                if k not in ("created_at", "updated_at", "resolved_at")}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def thin_shell_checks():
    n = 0

    def base_store():
        return make_store(
            tasks={"t-1": task(state="running")},
            channels={"ch-1": {"id": "ch-1", "name": "c", "lead": "lead",
                               "instructions": "",
                               "members": ["lead", "muse.1"],
                               "revision": 1, "created_at": "x",
                               "updated_at": "x"}})

    def act_fail_dedup(s):
        s.fail("t-1", "boom")
        s.fail("t-1", "boom again")
        return [(a["type"], a["state"], a["title"], a["body"])
                for a in s.attention_queue()]

    def act_answer_queue(s):
        q = s.add_attention("question", "why?", task_id="t-1")
        s.answer_question(q["id"], "because")
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_answer_blocked(s):
        q1 = s.add_attention("question", "q1", task_id="t-1")
        s.add_attention("question", "q2", task_id="t-1")
        s.answer_question(q1["id"], "a1")
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_decide_queue(s):
        a = s.add_attention("approval", "ok?", task_id="t-1",
                            items=["p1"])
        s.decide_approval(a["id"], True)
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_decide_blocked(s):
        a = s.add_attention("approval", "ok?", task_id="t-1")
        s.add_attention("question", "q", task_id="t-1")
        s.decide_approval(a["id"], True)
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_wake_noop(s):
        q = s.add_attention("question", "why?", task_id="t-1")
        del s._data["tasks"]["t-1"]
        return s.answer_question(q["id"], "because")["state"]

    def act_wake_unsettled(s):
        s.delegate("t-1", "muse.1", "subtask")
        q = s.add_attention("question", "why?", task_id="t-1")
        s.answer_question(q["id"], "because")
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_wake_paused(s):
        q = s.add_attention("question", "why?", task_id="t-1")
        s.pause("t-1")
        s.answer_question(q["id"], "because")
        t = s.get_task("t-1")
        return (t["state"], t["revision"])

    def act_raise_title(s):
        s._data["tasks"]["t-1"]["instruction"] = "x" * 200
        s.fail("t-1", "  boom  ")
        item = [a for a in s._data["attention"].values()
                if a["type"] == "failed"][0]
        return (item["title"], item["body"])

    acts = [("fail-dedup", act_fail_dedup),
            ("answer-queue", act_answer_queue),
            ("answer-blocked", act_answer_blocked),
            ("decide-queue", act_decide_queue),
            ("decide-blocked", act_decide_blocked),
            ("wake-noop", act_wake_noop),
            ("wake-unsettled", act_wake_unsettled),
            ("wake-paused", act_wake_paused),
            ("raise-title", act_raise_title)]
    for label, act in acts:
        old = {k: os.environ.get(k) for k in
               ("ROUTE_ATTENTION_RUST_CHECK", "CHANNEL_TASK_RUST_CHECK")}
        os.environ["ROUTE_ATTENTION_RUST_CHECK"] = "0"
        os.environ["CHANNEL_TASK_RUST_CHECK"] = "0"
        s1 = base_store()
        oracle = norm_exc(lambda: scrub(act(s1)))
        oracle_data = scrub(copy.deepcopy(s1._data))
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        s2 = base_store()
        got = norm_exc(lambda: scrub(act(s2)))
        got_data = scrub(copy.deepcopy(s2._data))
        check(f"thin:{label}", oracle, got)
        check(f"thin-data:{label}", oracle_data, got_data)
        n += 1
    return n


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


def failclosed_checks():
    # 回滚: 二进制缺失仍走 Python 原判定
    old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                   CHANNEL_TASK_RUST_CHECK="0",
                   CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        s = make_store(tasks={"t-1": task(state="waiting")})
        s._raise_failed_attention(s._data["tasks"]["t-1"])
        s._raise_failed_attention(s._data["tasks"]["t-1"])
        check("rollback:raise-dedup", 1, len(s._data["attention"]))
        s._wake_task_after_attention({"task_id": "t-1"})
        check("rollback:wake-queue", "queued",
              s._data["tasks"]["t-1"]["state"])
        check("rollback:wake-noop", ("ok", None),
              norm_exc(lambda: s._wake_task_after_attention(
                  {"task_id": "ghost"})))
    finally:
        restore_env(old)

    def probe_all(label):
        """两 kind 探针: fail-closed 抛 _RustUnavailable 且不落变更
        (不新建条目、不迁移、不 touch)。"""
        s = make_store(tasks={"t-1": task(state="waiting")},
                       attention={"a-1": att(type_="question",
                                             state="resolved")})
        before = copy.deepcopy(s._data)
        got = norm_exc(
            lambda: s._raise_failed_attention(s._data["tasks"]["t-1"]))
        check(f"{label}:raise", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        got = norm_exc(
            lambda: s._wake_task_after_attention({"task_id": "t-1"}))
        check(f"{label}:wake", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check(f"{label}:no-mutation", before, s._data)
        check(f"{label}:last-error", True, ct.LAST_RUST_ERROR is not None)

    # 合法 ok 不误伤: task 不存在先 noop, 不查 attention 容器/条目
    # (类别 none 不收紧, 真二进制 noop 放行且数据不变)
    old = with_env(CONSOLE_CORE_BIN=None, ROUTE_ATTENTION_RUST_CHECK=None)
    try:
        for label, attention in [("container-broken", []),
                                 ("entry-nondict", {"a-1": "junk"})]:
            s = make_store(tasks={"t-1": task(state="waiting")},
                           attention=attention)
            before = copy.deepcopy(s._data)
            check(f"legit-noop:{label}", ("ok", None),
                  norm_exc(lambda: s._wake_task_after_attention(
                      {"task_id": "ghost"})))
            check(f"legit-noop:{label}-no-mutation", before, s._data)
    finally:
        restore_env(old)

    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   ROUTE_ATTENTION_RUST_CHECK=None)
    try:
        probe_all("missing-bin")
    finally:
        restore_env(old)

    def fake_value(v):
        return ("#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [{"status": "ok", "value": v}]})
            + "'\n")

    # 两 kind 都非法的假档
    fakes = {
        "garbage": "#!/bin/sh\necho not-json\n",
        "ok-false": "#!/bin/sh\necho '{\"ok\":false,\"results\":[]}'\n",
        "missing-value": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                         "[{\"status\":\"ok\"}]}'\n",
        "bad-error-type": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                          "[{\"status\":\"error\",\"errorType\":\"Nope\","
                          "\"error\":\"x\"}]}'\n",
        "wrong-shape": fake_value(12345),
        "wrong-enum": fake_value("bogus"),
        "bool-true": fake_value(True),
        "null-value": fake_value(None),
        "dict-value": fake_value({"value": "skip"}),
        "list-value": fake_value(["skip"]),
    }
    # 合法枚举但与必抛形状类别不一致的假档（护栏专项）
    category_fakes = {
        "noop": fake_value("noop"),
        "queue": fake_value("queue"),
        "skip": fake_value("skip"),
        "raise": fake_value("raise"),
        "touch": fake_value("touch"),
        "touch-blocked": fake_value("touch_blocked"),
    }
    with tempfile.TemporaryDirectory() as td:
        for name, script in {**fakes, **category_fakes}.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
        for name in fakes:
            old = with_env(CONSOLE_CORE_BIN=str(Path(td) / name),
                           ROUTE_ATTENTION_RUST_CHECK=None)
            try:
                probe_all(f"fake-{name}")
            finally:
                restore_env(old)

        def category_probe(fake_name, label, setup, act):
            old = with_env(CONSOLE_CORE_BIN=str(Path(td) / fake_name),
                           ROUTE_ATTENTION_RUST_CHECK=None)
            try:
                s = setup()
                before = copy.deepcopy(s._data)
                got = norm_exc(lambda: act(s))
                check(f"fake-{fake_name}:{label}", "_RustUnavailable",
                      got[1] if got[0] == "exc" else got)
                check(f"fake-{fake_name}:{label}-no-mutation",
                      before, s._data)
                check(f"fake-{fake_name}:{label}-malformed", True,
                      "malformed" in (ct.LAST_RUST_ERROR or ""))
            finally:
                restore_env(old)

        waiting = lambda: make_store(tasks={"t-1": task(state="waiting")})
        # noop 造绿跳过唤醒（task 存在）/ queue·touch·touch_blocked
        # 造绿唤醒不存在 task / skip·raise·touch 造绿越过必抛形状
        # (刑部条件1: wake 缺 id/容器坏/条目非 dict、raise 条目非
        # dict 四例 + 全量自查同形状 wake 非 dict task、两 kind
        # 条目缺 task_id; 每档断言拒绝+数据不变+malformed)
        category_probe("noop", "wake-task-present", waiting,
                       lambda s: s._wake_task_after_attention(
                           {"task_id": "t-1"}))
        for name in ("queue", "touch", "touch-blocked"):
            category_probe(name, "wake-task-missing", waiting,
                           lambda s: s._wake_task_after_attention(
                               {"task_id": "ghost"}))
        category_probe("skip", "raise-container-broken",
                       lambda: (lambda s: (s._data.__setitem__(
                           "attention", []), s)[1])(
                           make_store(tasks={"t-1": task()})),
                       lambda s: s._raise_failed_attention(
                           s._data["tasks"]["t-1"]))
        category_probe("raise", "raise-task-noid", waiting,
                       lambda s: s._raise_failed_attention(
                           {k: v for k, v in task().items()
                            if k != "id"}))
        no_id = {k: v for k, v in task(state="waiting").items()
                 if k != "id"}
        no_task_id = {k: v for k, v in att().items() if k != "task_id"}
        wake = lambda s: s._wake_task_after_attention({"task_id": "t-1"})
        category_probe("touch", "wake-task-noid",
                       lambda: make_store(tasks={"t-1": no_id}), wake)
        category_probe("touch", "wake-task-nondict",
                       lambda: make_store(tasks={"t-1": "junk"}), wake)
        category_probe("touch", "wake-container-broken",
                       lambda: make_store(
                           tasks={"t-1": task(state="waiting")},
                           attention=[]), wake)
        category_probe("touch", "wake-entry-nondict",
                       lambda: make_store(
                           tasks={"t-1": task(state="waiting")},
                           attention={"a-1": "junk"}), wake)
        category_probe("touch", "wake-entry-no-task-id",
                       lambda: make_store(
                           tasks={"t-1": task(state="waiting")},
                           attention={"a-1": no_task_id}), wake)
        raise_it = lambda s: s._raise_failed_attention(
            s._data["tasks"]["t-1"])
        category_probe("skip", "raise-entry-nondict",
                       lambda: make_store(tasks={"t-1": task()},
                                          attention={"a-1": "junk"}),
                       raise_it)
        category_probe("skip", "raise-entry-no-task-id",
                       lambda: make_store(
                           tasks={"t-1": task()},
                           attention={"a-1": no_task_id}), raise_it)
        # 非法 UTF-8 stdout
        fake = Path(td) / "bad-utf8"
        fake.write_bytes(b"#!/bin/sh\nprintf '\\377\\376'\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None)
        try:
            probe_all("fake-bad-utf8")
        finally:
            restore_env(old)
        # 超时
        fake = Path(td) / "slow"
        fake.write_text("#!/bin/sh\nsleep 3\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None)
        try:
            s = waiting()
            got = norm_exc(
                lambda: s._wake_task_after_attention({"task_id": "t-1"}))
            check("fake-timeout:wake", "_RustUnavailable",
                  got[1] if got[0] == "exc" else got)
            check("fake-timeout:no-mutation", "waiting",
                  s._data["tasks"]["t-1"]["state"])
        finally:
            restore_env(old)
        # capture: 子进程 env/stdin 无 secret, env 仅 PATH, argv 子命令
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":\"touch\"}]}'\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-wake-dedup"
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       FAKE_API_KEY=marker, CONSOLE_EVENT_SECRET=marker)
        try:
            s = make_store(tasks={"t-1": task(state="paused")})
            check("capture:wake", ("ok", None),
                  norm_exc(lambda: s._wake_task_after_attention(
                      {"task_id": "t-1"})))
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        check("capture:argv", True, "route-attention-check --stdin" in text)
        check("capture:kind", True, "wake_after_attention" in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
    # 协议畸形 exit 2 + childrenContainerError 注入语义错
    binp = ct._console_core_bin()
    store = make_store(tasks={"t-1": task(state="waiting")})
    wake, _t, _c = ct._wake_case(store, {"task_id": "t-1"})
    bad_lookup = copy.deepcopy(wake)
    bad_lookup["lookup"]["status"] = "bogus"
    for label, payload in [("empty-cases", {"cases": []}),
                           ("unknown-kind", {"cases": [{"kind": "nope"}]}),
                           ("raise-missing-field", {"cases": [
                               {"kind": "raise_failed"}]}),
                           ("wake-missing-lookup", {"cases": [
                               {"kind": "wake_after_attention"}]}),
                           ("wake-bad-lookup-status",
                            {"cases": [bad_lookup]})]:
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=10, env={"PATH": os.environ.get("PATH", "")})
        check(f"protocol:{label}", 2, proc.returncode)
    injected = copy.deepcopy(wake)
    injected["childrenContainerError"] = {
        "errorType": "AttributeError", "error": "boom",
        "errorKey": None, "hasErrorKey": False}
    proc = subprocess.run(
        [str(binp), "route-attention-check", "--stdin"],
        input=json.dumps({"cases": [injected]}), capture_output=True,
        text=True, timeout=10, env={"PATH": os.environ.get("PATH", "")})
    doc = json.loads(proc.stdout)
    check("protocol:children-container-error", "AttributeError",
          doc["results"][0].get("errorType"))


def main():
    cases = CASES[::3] if QUICK else CASES
    results, err = run_rust(cases)
    if results is None:
        print(f"SKIP matrix-wake-dedup: {err} (未接通, 硬失败)")
        return 1
    for (label, _, oracle, normalize), result in zip(cases, results):
        check(label, oracle, norm_rust(result, normalize))
    print(f"matrix-wake-dedup: {len(cases)} cases, "
          f"{len(fails)} mismatches")
    thin = thin_shell_checks()
    print(f"thin-shell: {thin} checks, {len(fails)} mismatches total")
    failclosed_checks()
    print(f"rollback/failclosed/capture done, {len(fails)} mismatches total")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
