#!/usr/bin/env python3
"""channel_tasks 分支操作判定核矩阵: Python oracle vs Rust（加速Rust9）。

每例双评: backend/channels/channel_tasks 原判定 cancel_python/
resume_python/reassign_python (oracle; 公共名已是 Rust 单判定,
oracle 不得走公共名自比造绿) 与 `console-core route-attention-check
--stdin` 新 kind branch_cancel/branch_resume/branch_reassign 全量
plan, 事实由薄壳提取函数 _branch_case 生成, 与生产同路。Rust plan
经生产护栏 _validate_branch_plan 校验后由矩阵 apply harness 按原
顺序 apply (transition/close/touch/owner 走 *_python 执行件), 与
oracle 比较异常类型/文案/KeyError 键、返回列表与最终数据 (时间戳
scrub)。语义变化明标: 判定异常时 Rust plan 阶段零变更 (apply 不
执行), oracle 原边变更边检查可能留部分变更 (不落盘)——矩阵断言
异常逐字一致 + Rust 侧数据不变, 并统计 oracle 部分变更例数作
语义变化范围证据; apply 期执行异常 (touch/close revision 畸形)
则断言部分变更与 oracle 逐字一致。另抽样核薄壳公共名与 oracle
一致 (含落变更/部分变更对照、revision、缺 task), 并核回滚开关、
二进制缺失/假二进制畸形 (垃圾/缺 value/非法 UTF-8/错形状/下标
bool-float-越界-重复/returned 不一致/枚举与必抛形状类别不一致/
超时) fail-closed 数据不变, 含刑部条件1返工假 plan 三档 (终态根
三 op/非成员 reassign/newOwner 与请求不一致均造绿拒绝); 及
capture 假二进制核子进程 stdin/env 无 secret (最小 env 仅 PATH,
正文/合同不传 stdin, 条目 items 选项文本与 created_at 置 absent
不传、marker 断言守, 刑部条件2返工)。分支环原 BFS
无限循环, oracle 不跑, targeted 断言生产 StoreCorruptError 拒绝
且数据不变。--quick 确定性子集; CI 在 cargo build 后跑 --quick;
二进制缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余 (同前批): __other_type 值不保真——双 other 相等不生成
用例, 明标排除; 跨容器同对象别名 (task 与 item 同一 dict) 不
复刻, JSON 域不可达; tasks 容器畸形在生产薄壳 _task_ref 先抛,
不进判定, 只在薄壳对照核 (协议层 tasksError 为 values() 首错
捕获, 与 branch_of 同口径)。
"""
import copy, itertools, json, os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "channels"))
sys.path.insert(0, str(ROOT / "backend"))
import channel_tasks as ct

fails = []
QUICK = "--quick" in sys.argv[1:]
PARTIAL_ORACLE = [0]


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


def att(aid="a-1", type_="approval", task_id="t-1", state="open", **kw):
    a = {"id": aid, "type": type_, "task_id": task_id, "channel_id": "ch-1",
         "title": "x", "body": "", "items": [],
         "state": state, "resolution": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00", "resolved_at": None}
    a.update(kw)
    return a


def channel(members=("lead", "muse.1", "小红")):
    return {"id": "ch-1", "name": "c", "lead": "lead", "instructions": "",
            "members": list(members), "revision": 1,
            "created_at": "x", "updated_at": "x"}


def base_data(root_state="waiting", child_state="failed",
              grand_state="paused", parent_state="waiting",
              sibling_state="completed", items=(), root_kw=None,
              child_kw=None, extra_tasks=None, channels=None):
    tasks = {
        "p": task("p", parent_state),
        "t-1": task("t-1", root_state, parent="p", **(root_kw or {})),
        "t-2": task("t-2", child_state, parent="t-1", **(child_kw or {})),
        "t-3": task("t-3", grand_state, parent="t-2"),
        "t-4": task("t-4", sibling_state, parent="p"),
        "t-9": task("t-9", "running"),
    }
    if extra_tasks:
        tasks.update(extra_tasks)
    return {"tasks": tasks,
            "attention": {a["id"] if isinstance(a, dict) and "id" in a
                          else f"a-{i}": a for i, a in enumerate(items)},
            "channels": channels if channels is not None
            else {"ch-1": channel()}}


def make_store(data):
    s = ct.ChannelTasks()
    s._data["tasks"] = copy.deepcopy(data["tasks"])
    s._data["attention"] = copy.deepcopy(data["attention"])
    s._data["channels"] = copy.deepcopy(data["channels"])
    return s


OPS = {"branch_cancel": ("cancel_python", "cancel"),
       "branch_resume": ("resume_python", "resume"),
       "branch_reassign": ("reassign_python", "reassign")}


def oracle_run(op, data, task_id="t-1", new_owner="小红"):
    s = make_store(data)
    fn = getattr(s, OPS[op][0])
    if op == "branch_reassign":
        result = norm_exc(lambda: scrub(fn(task_id, new_owner)))
    else:
        result = norm_exc(lambda: scrub(fn(task_id)))
    return result, scrub(copy.deepcopy(s._data))


def apply_plan(op, data, plan, new_owner="小红"):
    """矩阵 apply harness: 按生产薄壳顺序 apply plan (执行件走
    *_python, 与 oracle 同执行口径), 返回 (result, final_data)。"""
    s = make_store(data)
    tasks = list(s._data["tasks"].values())
    items = list(s._data["attention"].values())

    def act():
        returned = []
        for step in plan["steps"]:
            node = tasks[step["task"]]
            if step["op"] == "wake_parent":
                s._transition_python(node, "queued")
            elif step["op"] == "cancel_node":
                s._transition_python(node, "cancelled")
                returned.append(copy.deepcopy(node))
                for i in step["close"]:
                    s._close_attention(items[i], "cancelled",
                                       "task branch cancelled")
            elif step["op"] == "resume_node":
                s._transition_python(node, "queued")
                if step["clearError"]:
                    node["error"] = None
                returned.append(copy.deepcopy(node))
                for i in step["close"]:
                    s._close_attention(items[i], "resolved",
                                       "task resumed")
            elif step["op"] == "reassign_node":
                node["owner"] = plan["newOwner"]
                if step["toQueued"]:
                    node["state"] = "queued"
                s._touch(node)
                returned.append(copy.deepcopy(node))
        if op == "branch_reassign":
            for i in plan["closeTakeover"]:
                s._close_attention(items[i], "resolved",
                                   f"reassigned to {plan['newOwner']}")
        s.save()
        return scrub(returned)

    result = norm_exc(act)
    return result, scrub(copy.deepcopy(s._data))


CASES = []  # (label, op, data, task_id, new_owner, rust_case, category,
            #  root_index, oracle_result, oracle_data, initial_data)


def add_case(label, op, data, task_id="t-1", new_owner="小红"):
    store = make_store(data)
    try:
        root = store._task_ref(task_id)
    except Exception:
        return  # 生产薄壳先抛, 不进判定; 薄壳对照另核
    case, category, _tasks, _items, root_index = ct._branch_case(
        store, op, task_id, root, new_owner=new_owner)
    oracle_result, oracle_data = oracle_run(op, data, task_id, new_owner)
    initial = scrub(copy.deepcopy(make_store(data)._data))
    CASES.append((f"{op}:{label}", op, data, task_id, new_owner, case,
                  category, root_index, oracle_result, oracle_data,
                  initial))


ITEM_COMBOS = [
    [],
    [att("a-1", "approval", "t-2")],
    [att("a-1", "question", "t-1"), att("a-2", "failed", "t-2")],
    [att("a-1", "failed", "t-2"), att("a-2", "takeover", "t-1")],
    [att("a-1", "reply", "t-3"), att("a-2", "approval", "t-9")],
    [att("a-1", "approval", "p"), att("a-2", "failed", "t-3")],
    [att("a-1", "takeover", "t-1", "resolved"),
     att("a-2", "question", "t-3", "dismissed")],
    [att("a-1", "failed", "t-1"), att("a-2", "failed", "t-2"),
     att("a-3", "failed", "t-3")],
]
STATES = ["queued", "running", "waiting", "paused", "failed",
          "completed", "cancelled"]
# 状态三元组穷举 × 三 op, 条目组合轮转
for n, (rs, cs, gs) in enumerate(itertools.product(STATES, repeat=3)):
    data = base_data(rs, cs, gs, items=ITEM_COMBOS[n % len(ITEM_COMBOS)])
    for op in OPS:
        add_case(f"states-{rs}-{cs}-{gs}", op, data)
# 父/兄弟状态 × decision 条目 (cancel 父唤醒选路)
for ps, ss in itertools.product(STATES, STATES):
    for items in ([], [att("a-1", "approval", "p")],
                  [att("a-1", "failed", "p")]):
        add_case(f"wake-{ps}-{ss}-{len(items)}", "branch_cancel",
                 base_data(parent_state=ps, sibling_state=ss, items=items))
# 条目类型×状态×归属单条 + 双条短路顺序
for ty in list(ct.ATTENTION_TYPES) + ["bogus", "", None, 1, True,
                                      ["failed"], {"x": 1}, set()]:
    for st in ["open", "resolved", None, 1]:
        for tid in ["t-1", "t-2", "t-9", None]:
            for op in OPS:
                add_case(f"item-{ty!r}-{st!r}-{tid!r}", op,
                         base_data(items=[att("a-1", ty, tid, st)]))
PAIRS = [
    [att("a-1", "failed", "t-2"),
     {k: v for k, v in att("a-2", "question", "t-2").items()
      if k != "type"}],
    [{k: v for k, v in att("a-1", "question", "t-2").items()
      if k != "type"}, att("a-2", "failed", "t-2")],
    [att("a-1", "approval", "t-3"), att("a-2", "question", "t-2")],
    [att("a-1", "takeover", "t-1"), att("a-2", "takeover", "t-2")],
]
for n, items in enumerate(PAIRS):
    for op in OPS:
        add_case(f"pair{n}", op, base_data(items=items))
# 条目畸形: 缺字段/非 dict/revision 畸形 (close 执行部分变更)
for missing in ["type", "state", "task_id", "id", "revision"]:
    a = att("a-1", "failed", "t-2")
    del a[missing]
    for op in OPS:
        add_case(f"item-missing-{missing}", op, base_data(items=[a]))
for bad in [["x"], "str", None, 5, True]:
    for op in OPS:
        data = base_data()
        data["attention"] = {"a-1": bad}
        add_case(f"item-nondict-{bad!r}", op, data)
for bad_rev in ["x", None, [1], True, 1.5]:
    for op in OPS:
        add_case(f"item-rev-{bad_rev!r}", op,
                 base_data(items=[att("a-1", "failed", "t-2",
                                      revision=bad_rev),
                                  att("a-2", "takeover", "t-1",
                                      revision=bad_rev)]))
# attention 容器畸形
for bad_container in [[], None, "x", 5]:
    for op in OPS:
        data = base_data()
        data["attention"] = copy.deepcopy(bad_container)
        add_case(f"att-container-{bad_container!r}", op, data)
# 任务畸形: 缺字段 (根/子/孙/外人/父) 与怪 state/id/parent
for where in ["t-1", "t-2", "t-3", "t-9", "p"]:
    for missing in ["state", "id", "parent", "channel_id", "owner",
                    "error", "revision"]:
        data = base_data(items=ITEM_COMBOS[3])
        del data["tasks"][where][missing]
        for op in OPS:
            add_case(f"task-{where}-missing-{missing}", op, data)
for bad_state in ["bogus", "", None, 1, True, 1.0, ["running"],
                  {"x": 1}, set(), ("running",), ("paused",)]:
    for where in ["t-1", "t-2"]:
        data = base_data(items=ITEM_COMBOS[2])
        data["tasks"][where]["state"] = bad_state
        for op in OPS:
            add_case(f"state-{where}-{bad_state!r}", op, data)
for bad_task in [["x"], "str", None, 5, True]:
    for where in ["t-2", "t-9"]:
        data = base_data()
        data["tasks"][where] = copy.deepcopy(bad_task)
        for op in OPS:
            add_case(f"task-nondict-{where}-{bad_task!r}", op, data)
for bad_rev in ["x", None, [1], True, 1.5]:
    data = base_data()
    data["tasks"]["t-2"]["revision"] = bad_rev
    for op in OPS:
        add_case(f"task-rev-{bad_rev!r}", op, data)
# 根 parent 变体 (cancel 父唤醒查找/truthiness)
# "t-1" 自父使 oracle BFS 无限循环, 环 targeted 另核, 不入矩阵
for parent in [None, "", "ghost", 1, True, ["p"],
               {"x": 1}]:
    data = base_data(items=ITEM_COMBOS[5])
    data["tasks"]["t-1"]["parent"] = copy.deepcopy(parent)
    add_case(f"root-parent-{parent!r}", "branch_cancel", data)
# 跨类型 id / 根 id 与 key 不一致
data = base_data(items=[att("a-1", "takeover", "x"),
                        att("a-2", "failed", "t-2")])
data["tasks"]["x"] = data["tasks"].pop("t-1")
for op in OPS:
    add_case("root-key-mismatch", op, data, task_id="x")
data = {"tasks": {1: task(1, "running"),
                  "t-2": task("t-2", "failed", parent=True)},
        "attention": {"a-1": att("a-1", "takeover", True),
                      "a-2": att("a-2", "failed", "t-2")},
        "channels": {"ch-1": channel()}}
for op in OPS:
    add_case("cross-type-id", op, data, task_id=True)
    add_case("cross-type-id-float", op, data, task_id=1.0)
# reassign goal 守卫 / 成员 / 频道变体
for where in ["t-1", "t-2", "t-3", "t-4", "t-9"]:
    for field, value in [("goalContract", {"x": 1}), ("goalStep", "s1"),
                         ("goalContract", 0), ("goalStep", False),
                         ("goalContract", None)]:
        data = base_data()
        data["tasks"][where][field] = copy.deepcopy(value)
        add_case(f"goal-{where}-{field}-{value!r}",
                 "branch_reassign", data)
for owner in ["小红", " 小红 ", "lead", "路人", "", "  ", "a b", "@x",
              None, 5, ["小红"], "小红@"]:
    add_case(f"owner-{owner!r}", "branch_reassign", base_data(),
             new_owner=owner)
for channels in [{}, {"ch-1": channel(members=["lead"])},
                 {"ch-1": {**channel(), "members": "小红"}},
                 {"ch-1": {**channel(), "members": {"小红": 1}}},
                 {"ch-1": {**channel(), "members": None}},
                 {"ch-1": {k: v for k, v in channel().items()
                           if k != "members"}},
                 {"ch-1": ["x"]}, {"ch-1": None}]:
    add_case(f"channel-{channels!r}"[:60], "branch_reassign",
             base_data(channels=channels))
for cid in [None, "ghost", 1, ["ch-1"]]:
    data = base_data()
    data["tasks"]["t-1"]["channel_id"] = copy.deepcopy(cid)
    add_case(f"channel-id-{cid!r}", "branch_reassign", data)
# resume waiting unsettled 变体: 额外子节点状态/畸形
for extra_state in STATES + ["bogus", None, ["running"], set()]:
    data = base_data(root_state="waiting", child_state="completed",
                     grand_state="completed",
                     extra_tasks={"t-5": task("t-5", extra_state,
                                              parent="t-1")})
    add_case(f"unsettled-{extra_state!r}", "branch_resume", data)
data = base_data(root_state="waiting", child_state="completed",
                 grand_state="completed",
                 extra_tasks={"t-5": {k: v for k, v in
                                      task("t-5", "running",
                                           parent="t-1").items()
                                      if k != "state"}})
add_case("unsettled-missing-state", "branch_resume", data)
# 重复 id 有限分支 / 同对象别名
data = base_data(items=[att("a-1", "failed", "t-2"),
                        att("a-2", "takeover", "t-1")],
                 extra_tasks={"t-2b": task("t-2", "paused",
                                           parent="t-1")})
for op in OPS:
    add_case("duplicate-id", op, data)
shared = task("t-2", "failed", parent="t-1")
data = base_data(items=[att("a-1", "failed", "t-2")])
data["tasks"]["t-2"] = shared
data["tasks"]["t-2alias"] = shared
for op in OPS:
    add_case("task-alias", op, data)
shared_item = att("a-1", "failed", "t-2")
data = base_data()
data["attention"] = {"a-1": shared_item, "a-1alias": shared_item}
for op in OPS:
    add_case("item-alias", op, data)
# 随机变异
rng = random.Random(20261219)
for i in range(800):
    items = []
    for j in range(rng.randrange(0, 5)):
        a = att(f"a-{j}", rng.choice(list(ct.ATTENTION_TYPES)
                                     + ["bogus", None]),
                rng.choice(["t-1", "t-2", "t-3", "p", "t-9"]),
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
            rng.choice(["state", "id", "parent", "channel_id",
                        "revision", "error"]), None)
    if rng.random() < 0.1:
        data["tasks"][rng.choice(list(data["tasks"]))][
            rng.choice(["goalContract", "goalStep"])] = {"x": 1}
    op = rng.choice(list(OPS))
    add_case(f"rand{i}", op, data,
             new_owner=rng.choice(["小红", "lead", "路人"]))


def run_rust(cases):
    binp = ct._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary missing: {binp}"
    results = []
    for i in range(0, len(cases), 400):
        chunk = cases[i:i + 400]
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps({"cases": [c[5] for c in chunk]},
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
        (label, op, data, task_id, new_owner, _case, category,
         root_index, oracle_result, oracle_data, initial) = case
        if result["status"] == "error":
            try:
                ct._raise_semantic(result)
                rust_exc = ("ok", None)
            except Exception as e:
                key = (repr(e.args[0])
                       if isinstance(e, KeyError) and e.args else None)
                rust_exc = ("exc", type(e).__name__, str(e), key)
            check(label, oracle_result, rust_exc)
            if oracle_data != initial:
                PARTIAL_ORACLE[0] += 1
            continue
        plan = result["value"]
        n_tasks = len(data["tasks"]) if isinstance(
            data["tasks"], dict) else 0
        n_items = len(data["attention"]) if isinstance(
            data["attention"], dict) else 0
        expected_owner = (new_owner.strip()
                          if isinstance(new_owner, str) else None)
        validated = norm_exc(lambda: ct._validate_branch_plan(
            plan, op, category, n_tasks, n_items, root_index,
            expected_owner=expected_owner))
        check(f"{label}:validator", "ok", validated[0])
        if validated[0] != "ok":
            continue
        apply_result, apply_data = apply_plan(op, data, plan, new_owner)
        check(label, oracle_result, apply_result)
        check(f"{label}:data", oracle_data, apply_data)


# ---- 薄壳公共名抽样（含落变更对照）----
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
    scenarios = []
    for op in OPS:
        scenarios.append((f"normal-{op}", op, base_data(
            items=ITEM_COMBOS[3]), "t-1", "小红", None))
        scenarios.append((f"terminal-{op}", op, base_data(
            root_state="completed"), "t-1", "小红", None))
        scenarios.append((f"missing-task-{op}", op, base_data(),
                          "ghost", "小红", None))
        scenarios.append((f"revision-ok-{op}", op, base_data(),
                          "t-1", "小红", 1))
        scenarios.append((f"revision-bad-{op}", op, base_data(),
                          "t-1", "小红", 99))
    scenarios += [
        ("resume-blocked", "branch_resume",
         base_data(items=ITEM_COMBOS[1]), "t-1", "小红", None),
        ("goal-blocked", "branch_reassign",
         base_data(root_kw={"goalContract": {"x": 1}}),
         "t-1", "小红", None),
        ("non-member", "branch_reassign", base_data(),
         "t-1", "路人", None),
        ("cancel-wake-parent", "branch_cancel",
         base_data(items=ITEM_COMBOS[5]), "t-1", "小红", None),
        ("cancel-malformed-item", "branch_cancel",
         base_data(items=[{k: v for k, v in att("a-1", "failed",
                                                "t-2").items()
                           if k != "task_id"}]),
         "t-1", "小红", None),
        ("resume-malformed-item", "branch_resume",
         base_data(items=[{k: v for k, v in att("a-1", "failed",
                                                "t-2").items()
                           if k != "type"}]),
         "t-1", "小红", None),
        ("tasks-container", "branch_cancel",
         {**base_data(), "tasks": []}, "t-1", "小红", None),
        ("duplicate-id", "branch_reassign",
         base_data(extra_tasks={"t-2b": task("t-2", "running",
                                             parent="t-1")}),
         "t-1", "小红", None),
    ]
    n = 0
    for label, op, data, task_id, new_owner, expected_revision \
            in scenarios:
        def act(s, public):
            fn = getattr(s, OPS[op][1 if public else 0])
            if op == "branch_reassign":
                return scrub(fn(task_id, new_owner,
                                expected_revision=expected_revision))
            return scrub(fn(task_id,
                            expected_revision=expected_revision))

        old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                       CHANNEL_TASK_RUST_CHECK="0")
        try:
            s1 = make_store(data)
            oracle = norm_exc(lambda: act(s1, False))
            oracle_data = scrub(copy.deepcopy(s1._data))
        finally:
            restore_env(old)
        old = with_env(ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None,
                       CONSOLE_CORE_BIN=None)
        try:
            s2 = make_store(data)
            initial = scrub(copy.deepcopy(s2._data))
            got = norm_exc(lambda: act(s2, True))
            got_data = scrub(copy.deepcopy(s2._data))
        finally:
            restore_env(old)
        check(f"thin:{label}", oracle, got)
        if oracle[0] == "ok":
            check(f"thin-data:{label}", oracle_data, got_data)
        else:
            # 判定异常零变更, 或 apply 执行异常部分变更与 oracle 一致
            check(f"thin-data:{label}", True,
                  got_data == initial or got_data == oracle_data)
        n += 1
    # 明标语义变化 targeted: cancel 畸形条目 oracle 部分变更
    # (根已 cancelled 未落盘), 生产判定异常零变更
    label, op, data, task_id, new_owner, _ = scenarios[-4]
    s1 = make_store(data)
    norm_exc(lambda: s1.cancel_python(task_id))
    check("semantic:oracle-partial", "cancelled",
          s1._data["tasks"]["t-1"]["state"])
    s2 = make_store(data)
    before = copy.deepcopy(s2._data)
    norm_exc(lambda: s2.cancel(task_id))
    check("semantic:rust-zero-mutation", before, s2._data)
    return n


def cycle_checks():
    # 原 BFS 无限循环, oracle 不跑; 生产判定上限拒绝且数据不变
    for label, tasks in [
            ("self-parent", {"t-1": task("t-1", "running",
                                         parent="t-1")}),
            ("two-cycle", {"t-1": task("t-1", "running", parent="t-2"),
                           "t-2": task("t-2", "running", parent="t-1")})]:
        for op in OPS:
            data = {"tasks": tasks, "attention": {},
                    "channels": {"ch-1": channel()}}
            s = make_store(data)
            before = copy.deepcopy(s._data)
            fn = getattr(s, OPS[op][1])
            got = norm_exc(lambda: fn("t-1", "小红")
                           if op == "branch_reassign" else fn("t-1"))
            check(f"cycle:{label}:{op}", "StoreCorruptError",
                  got[1] if got[0] == "exc" else got)
            check(f"cycle:{label}:{op}-no-mutation", before, s._data)


# ---- 回滚 / fail-closed / capture ----
def failclosed_checks():
    # 回滚: 二进制缺失仍走 Python 原判定 (route 开关关即可,
    # channel-task 开关不影响 *_python 全 Python 路径)
    old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                   CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        s = make_store(base_data(items=ITEM_COMBOS[3]))
        check("rollback:resume", ["t-3", "t-2"],
              [t["id"] for t in s.resume("t-1")])
        s = make_store(base_data())
        check("rollback:reassign", "小红",
              s.reassign("t-1", "小红")[0]["owner"])
        s = make_store(base_data())
        check("rollback:cancel", "cancelled",
              s.cancel("t-1")[0]["state"])
    finally:
        restore_env(old)

    def probe(label, op, data, task_id="t-1", new_owner="小红",
              malformed=False):
        s = make_store(data)
        before = copy.deepcopy(s._data)
        fn = getattr(s, OPS[op][1])
        got = norm_exc(lambda: fn(task_id, new_owner)
                       if op == "branch_reassign" else fn(task_id))
        check(f"{label}:{op}", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check(f"{label}:{op}-no-mutation", before, s._data)
        if malformed:
            check(f"{label}:{op}-malformed", True,
                  "malformed" in (ct.LAST_RUST_ERROR or ""))

    def probe_all(label, malformed=False):
        for op in OPS:
            probe(label, op, base_data(items=ITEM_COMBOS[3]),
                  malformed=malformed)

    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   ROUTE_ATTENTION_RUST_CHECK=None,
                   CHANNEL_TASK_RUST_CHECK=None)
    try:
        probe_all("missing-bin")
    finally:
        restore_env(old)

    def fake_script(route_payload, channel_value="ok"):
        # argv 分发: channel-task-check 回合法值使薄壳走到分支判定,
        # route-attention-check 回被测 payload
        return ("#!/bin/sh\n"
                "if [ \"$1\" = channel-task-check ]; then\n"
                "echo '" + json.dumps({"ok": True, "results": [
                    {"status": "ok", "value": channel_value}]}) + "'\n"
                "else\n"
                "echo '" + route_payload + "'\n"
                "fi\n")

    def fake_value(v):
        return fake_script(json.dumps(
            {"ok": True, "results": [{"status": "ok", "value": v}]}))

    plausible = {
        "branch_cancel": {"steps": [{"op": "cancel_node", "task": 1,
                                     "close": []}],
                          "returned": [1]},
        "branch_resume": {"steps": [{"op": "resume_node", "task": 2,
                                     "close": [], "clearError": True}],
                          "returned": [2]},
        "branch_reassign": {"steps": [{"op": "reassign_node", "task": 1,
                                       "toQueued": False}],
                            "returned": [1], "closeTakeover": [],
                            "newOwner": "小红"},
    }
    fakes = {
        "garbage": "#!/bin/sh\necho not-json\n",
        "ok-false": fake_script('{"ok":false,"results":[]}'),
        "missing-value": fake_script(
            '{"ok":true,"results":[{"status":"ok"}]}'),
        "bad-error-type": fake_script(
            '{"ok":true,"results":[{"status":"error",'
            '"errorType":"Nope","error":"x"}]}'),
        "wrong-shape-int": fake_value(12345),
        "wrong-shape-ok": fake_value("ok"),
        "wrong-shape-list": fake_value([]),
        "null-value": fake_value(None),
        "bool-value": fake_value(True),
        "extra-key": fake_value({"steps": [], "returned": [],
                                 "extra": 1}),
        "steps-not-list": fake_value({"steps": {}, "returned": []}),
        "returned-mismatch": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1, "close": []}],
             "returned": [2]}),
        "returned-bool": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1, "close": []}],
             "returned": [True]}),
        "close-duplicate": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1,
                        "close": [0, 0]}], "returned": [1]}),
        "close-out-of-range": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1,
                        "close": [99]}], "returned": [1]}),
        "close-bool": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1,
                        "close": [True]}], "returned": [1]}),
        "step-op-bogus": fake_value(
            {"steps": [{"op": "bogus", "task": 1, "close": []}],
             "returned": [1]}),
        "step-extra-key": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1, "close": [],
                        "x": 1}], "returned": [1]}),
        "duplicate-node": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1, "close": []},
                       {"op": "cancel_node", "task": 1, "close": []}],
             "returned": [1, 1]}),
        "root-step-missing": fake_value(
            {"steps": [{"op": "cancel_node", "task": 2, "close": []}],
             "returned": [2]}),
        "wake-not-last": fake_value(
            {"steps": [{"op": "cancel_node", "task": 1, "close": []},
                       {"op": "wake_parent", "task": 0},
                       {"op": "cancel_node", "task": 2, "close": []}],
             "returned": [1, 2]}),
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
                # cancel 探针覆盖通用形状档; resume/reassign 专属档下
                probe(f"fake-{name}", "branch_cancel",
                      base_data(items=ITEM_COMBOS[3]),
                      malformed=name != "ok-false")
            finally:
                restore_env(old)
        op_fakes = {
            "resume-clear-error-str": ("branch_resume", fake_value(
                {"steps": [{"op": "resume_node", "task": 2, "close": [],
                            "clearError": "yes"}], "returned": [2]})),
            "resume-wake-op": ("branch_resume", fake_value(
                {"steps": [{"op": "wake_parent", "task": 0}],
                 "returned": []})),
            "reassign-to-queued-int": ("branch_reassign", fake_value(
                {"steps": [{"op": "reassign_node", "task": 1,
                            "toQueued": 1}], "returned": [1],
                 "closeTakeover": [], "newOwner": "小红"})),
            "reassign-owner-bad": ("branch_reassign", fake_value(
                {"steps": [{"op": "reassign_node", "task": 1,
                            "toQueued": False}], "returned": [1],
                 "closeTakeover": [], "newOwner": "a b"})),
            "reassign-close-duplicate": ("branch_reassign", fake_value(
                {"steps": [{"op": "reassign_node", "task": 1,
                            "toQueued": False}], "returned": [1],
                 "closeTakeover": [0, 0], "newOwner": "小红"})),
        }
        for name, (op, script) in op_fakes.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake),
                           ROUTE_ATTENTION_RUST_CHECK=None,
                           CHANNEL_TASK_RUST_CHECK=None)
            try:
                probe(f"fake-{name}", op, base_data(items=ITEM_COMBOS[3]),
                      malformed=True)
            finally:
                restore_env(old)
        # 必抛形状类别档: 合法形状 plan 造绿必须被护栏拒绝
        for op in OPS:
            fake = Path(td) / f"plausible-{op}"
            fake.write_text(fake_value(plausible[op]))
            fake.chmod(0o755)
        category_setups = []
        data = base_data()
        del data["tasks"]["t-1"]["state"]
        category_setups.append(("root-missing-state", data))
        data = base_data()
        data["attention"] = {"a-1": "junk"}
        category_setups.append(("entry-nondict", data))
        data = base_data(items=[{k: v for k, v in att().items()
                                 if k != "task_id"}])
        category_setups.append(("entry-no-task-id", data))
        data = base_data()
        del data["tasks"]["t-9"]["parent"]
        category_setups.append(("task-missing-parent", data))
        data = base_data()
        data["attention"] = []
        category_setups.append(("container-broken", data))
        for label, data in category_setups:
            for op in OPS:
                old = with_env(
                    CONSOLE_CORE_BIN=str(Path(td) / f"plausible-{op}"),
                    ROUTE_ATTENTION_RUST_CHECK=None,
                    CHANNEL_TASK_RUST_CHECK=None)
                try:
                    probe(f"category-{label}", op, data, malformed=True)
                finally:
                    restore_env(old)
        # op 专属必抛类别
        data = base_data()
        del data["tasks"]["t-1"]["channel_id"]
        old = with_env(
            CONSOLE_CORE_BIN=str(Path(td) / "plausible-branch_reassign"),
            ROUTE_ATTENTION_RUST_CHECK=None, CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("category-reassign-no-channel", "branch_reassign",
                  data, malformed=True)
            probe("category-reassign-bad-owner", "branch_reassign",
                  base_data(), new_owner="a b", malformed=True)
            data = base_data(channels={"ch-1": {k: v for k, v in
                                                channel().items()
                                                if k != "members"}})
            probe("category-reassign-no-members", "branch_reassign",
                  data, malformed=True)
        finally:
            restore_env(old)
        data = base_data()
        data["tasks"]["t-1"]["parent"] = ["p"]
        old = with_env(
            CONSOLE_CORE_BIN=str(Path(td) / "plausible-branch_cancel"),
            ROUTE_ATTENTION_RUST_CHECK=None, CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("category-cancel-parent-lookup", "branch_cancel",
                  data, malformed=True)
        finally:
            restore_env(old)
        # 刑部条件1返工假 plan 三档: 廉价必抛类别 + newOwner 回声
        # (1) 终态根三 op: 合法形状 plan 造绿拒绝 (completed/cancelled)
        for terminal in ("completed", "cancelled"):
            for op in OPS:
                old = with_env(
                    CONSOLE_CORE_BIN=str(Path(td) / f"plausible-{op}"),
                    ROUTE_ATTENTION_RUST_CHECK=None,
                    CHANNEL_TASK_RUST_CHECK=None)
                try:
                    probe(f"category-terminal-root-{terminal}", op,
                          base_data(root_state=terminal,
                                    items=ITEM_COMBOS[3]),
                          malformed=True)
                finally:
                    restore_env(old)
        # (2) 非成员 reassign: 假 plan newOwner 回声一致 (路人) 仍
        # 被类别拒绝, 隔离证明非回声校验代打; members str 容器
        # 子串不含同拒
        fake = Path(td) / "plausible-nonmember"
        fake.write_text(fake_value(
            {"steps": [{"op": "reassign_node", "task": 1,
                        "toQueued": False}], "returned": [1],
             "closeTakeover": [], "newOwner": "路人"}))
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("category-reassign-nonmember", "branch_reassign",
                  base_data(items=ITEM_COMBOS[3]), new_owner="路人",
                  malformed=True)
            probe("category-reassign-nonmember-str-members",
                  "branch_reassign",
                  base_data(channels={"ch-1": {**channel(),
                                               "members": "小红"}}),
                  new_owner="路人", malformed=True)
        finally:
            restore_env(old)
        # (3) newOwner 与请求不一致: 假 plan 换合法成员 lead、
        # 请求小红, 回声校验拒绝; 直核 validator strip 回声不
        # 误伤 (请求带空格合法 plan 通过) 与不一致拒绝
        fake = Path(td) / "plausible-owner-swap"
        fake.write_text(fake_value(
            {"steps": [{"op": "reassign_node", "task": 1,
                        "toQueued": False}], "returned": [1],
             "closeTakeover": [], "newOwner": "lead"}))
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("echo-reassign-owner-swap", "branch_reassign",
                  base_data(items=ITEM_COMBOS[3]), new_owner="小红",
                  malformed=True)
            probe("echo-reassign-owner-swap-spaced", "branch_reassign",
                  base_data(items=ITEM_COMBOS[3]), new_owner=" 小红 ",
                  malformed=True)
        finally:
            restore_env(old)
        echo_plan = plausible["branch_reassign"]
        check("echo:validator-strip-ok", "ok", norm_exc(
            lambda: ct._validate_branch_plan(
                copy.deepcopy(echo_plan), "branch_reassign", "ok",
                6, 2, 1, expected_owner=" 小红 ".strip()))[0])
        check("echo:validator-mismatch", "exc", norm_exc(
            lambda: ct._validate_branch_plan(
                copy.deepcopy(echo_plan), "branch_reassign", "ok",
                6, 2, 1, expected_owner="lead"))[0])
        # 合法 plan 形状但 transition 二次守卫拒绝 (channel 回 ok
        # 非 apply/noop): cancel/resume 首步前 fail-closed 数据不变
        for op in ("branch_cancel", "branch_resume"):
            old = with_env(
                CONSOLE_CORE_BIN=str(Path(td) / f"plausible-{op}"),
                ROUTE_ATTENTION_RUST_CHECK=None,
                CHANNEL_TASK_RUST_CHECK=None)
            try:
                probe("plausible-transition-guard", op,
                      base_data(items=ITEM_COMBOS[3]))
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
            probe_all("fake-bad-utf8")
        finally:
            restore_env(old)
        # 超时 (route 判定 sleep, channel 即时 ok; 一 op 代表同路)
        fake = Path(td) / "slow"
        fake.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = channel-task-check ]; then\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":\"ok\"}]}'\nelse\nsleep 3\nfi\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            probe("fake-timeout", "branch_cancel", base_data())
        finally:
            restore_env(old)
        # capture: 子进程 env/stdin 无 secret, env 仅 PATH, 正文不传
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        fake.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = channel-task-check ]; then\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":\"ok\"}]}'\nelse\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":{\"steps\":[],\"returned\":[]}}]}'\nfi\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-branch-attention"
        items_marker = "items-marker-branch-attention"
        data = base_data(root_state="queued", child_state="completed",
                         grand_state="completed",
                         root_kw={"instruction": marker,
                                  "goalContract": {"note": marker}},
                         items=[att("a-1", "reply", "t-1",
                                    title=marker, body=marker,
                                    items=[items_marker],
                                    created_at=items_marker)])
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None,
                       FAKE_API_KEY=marker, CONSOLE_EVENT_SECRET=marker)
        try:
            s = make_store(data)
            check("capture:resume", ("ok", []),
                  norm_exc(lambda: s.resume("t-1")))
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        # 刑部条件2返工: items 选项文本/created_at 置 absent 不入 stdin
        check("capture:no-items-text", False, items_marker in text)
        check("capture:argv", True, "route-attention-check --stdin" in text)
        check("capture:kind", True, "branch_resume" in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
    # 协议畸形 exit 2
    binp = ct._console_core_bin()
    store = make_store(base_data())
    valid, _c, _t, _i, _r = ct._branch_case(
        store, "branch_cancel", "t-1", store._task_ref("t-1"))
    bad_index = copy.deepcopy(valid)
    bad_index["rootIndex"] = 99
    bad_identity = copy.deepcopy(valid)
    bad_identity["root"]["identity"] = 99
    no_lookup = copy.deepcopy(valid)
    del no_lookup["parentLookup"]
    for label, payload in [("empty-cases", {"cases": []}),
                           ("unknown-kind", {"cases": [{"kind": "nope"}]}),
                           ("branch-missing-fields", {"cases": [
                               {"kind": "branch_resume"}]}),
                           ("branch-bad-root-index",
                            {"cases": [bad_index]}),
                           ("branch-identity-mismatch",
                            {"cases": [bad_identity]}),
                           ("branch-missing-parent-lookup",
                            {"cases": [no_lookup]})]:
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=10, env={"PATH": os.environ.get("PATH", "")})
        check(f"protocol:{label}", 2, proc.returncode)


def main():
    cases = CASES[::4] if QUICK else CASES
    results, err = run_rust(cases)
    if results is None:
        print(f"SKIP matrix-branch-attention: {err} (未接通, 硬失败)")
        return 1
    compare_protocol(cases, results)
    print(f"matrix-branch-attention: {len(cases)} cases, "
          f"{len(fails)} mismatches, oracle-partial-on-judge-exc "
          f"{PARTIAL_ORACLE[0]} (语义变化范围)")
    thin = thin_shell_checks()
    print(f"thin-shell: {thin} checks, {len(fails)} mismatches total")
    cycle_checks()
    failclosed_checks()
    print(f"cycle/rollback/failclosed/capture done, "
          f"{len(fails)} mismatches total")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
