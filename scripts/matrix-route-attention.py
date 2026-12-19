#!/usr/bin/env python3
"""channel_tasks route/attention 判定核矩阵: Python oracle vs Rust。

每例双评: backend/channels/channel_tasks 原判定 _*_python (oracle;
公共名已是 Rust 单判定, oracle 不得走公共名自比造绿) 与
`console-core route-attention-check --stdin` (事实由薄壳提取函数
_route_case/_require_member_case/_items_case/_add_attention_case/
_decide_case 等生成, 与生产同路)。协议: stdin {"cases":[...]} 非空;
stdout {"ok":true,"results":[...]}; result {"status":"ok","value":v} |
{"status":"error","errorType":t,"error":m[,\"errorKey\":enc]};
Rust 语义异常经薄壳 _raise_semantic 还原后与 oracle 比类型+文案。
Kinds: member_name/route/require_member/attention_queue/
attention_counts/open_attention/add_attention/dismiss/answer/
decide/takeover。另抽样核薄壳公共名与 oracle 一致 (含落变更对照),
并核回滚开关、二进制缺失/假二进制畸形 (缺 value/非法 UTF-8/形状
不符/计数不一致/计数顶层 bool/float 类型/下标重复越界/
errorType 不在白名单/超时)
fail-closed 不落变更, 及 capture 假二进制核子进程 stdin/env 无
secret (最小 env 仅 PATH)。--quick 确定性子集; CI 在 cargo build
后跑 --quick; 二进制缺失/未接通 SKIP 明标非零退出, 不造绿。
编码残余 (同前批): __other_type 值不保真——set/frozenset 作
members 容器、bytes 作 KeyError 键、双 other 相等不生成用例,
明标排除; add task_id 假值非 None 时 _new_attention 查找属守卫
后变更, 只在薄壳对照核, 不入守卫矩阵。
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
         "owner": "muse.1", "state": state, "instruction": "x",
         "error": None, "result": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00",
         "updated_at": "2026-12-19T00:00:00+00:00"}
    t.update(kw)
    return t


def att(aid="a-1", type_="approval", task_id="t-1", state="open",
        created="2026-12-19T00:00:00+00:00", items=None, **kw):
    a = {"id": aid, "type": type_, "task_id": task_id, "channel_id": "ch-1",
         "title": "x", "body": "", "items": list(items or []),
         "state": state, "resolution": None, "revision": 1,
         "created_at": created, "resolved_at": None}
    a.update(kw)
    return a


def channel(cid="ch-1", lead="lead", members=("lead", "muse.1")):
    return {"id": cid, "name": "c", "lead": lead, "instructions": "",
            "members": list(members), "revision": 1,
            "created_at": "x", "updated_at": "x"}


CASES = []  # (label, rust_case, oracle_result, rust_normalizer)


def add(label, rust_case, oracle_result, normalize=lambda v: v):
    CASES.append((label, rust_case, oracle_result, normalize))


# ---- member_name ----
NAMES = ["muse.1", " lead ", "a b", "a@b", "@a", "", "   ", "中文名",
         "a\tb", "a\nb", "\x1cmuse\x1f", "\u00a0muse\u00a0", "o'brien",
         'say"hi', "back\\slash", "ctrl\x01x", "del\x7fx", "emoji🙂",
         "\u2003muse\u3000", "a\u2028b", "-", ".", "x" * 80,
         None, 1, 0, True, 1.5, ["a"], {"a": 1}, ("a",), b"muse"]
for n in NAMES:
    add(f"member:{n!r}",
        {"kind": "member_name", "name": ct._value_field_r(copy.deepcopy(n))},
        norm_exc(lambda n=n: ct._check_member_name_python(copy.deepcopy(n))))

# ---- route ----
TEXTS = ["hello", "  hello world ", "@muse.1 do it", "@muse.1  do  it ",
         "@muse.1", "@muse.1   ", "@ghost hi", "@lead hi", "@ hi",
         "@@muse.1 hi", "@muse.1@x hi", "@muse.1\thi", "@muse.1\nhi",
         "hi @muse.1", "", "   ", "@", "@muse.1 \n multi\nline ",
         "\n@muse.1 hi", "\x1c@muse.1 hi", "@中文 hi", "@muse.1\u00a0hi",
         None, 1, True, ["hi"], b"hi"]
CHANNELS = [channel(), channel(members=["lead"]),
            channel(lead="boss", members=["boss", "中文"]),
            {"id": "ch-9", "lead": "lead"},                 # 缺 members
            {"members": ["lead", "muse.1"]},               # 缺 lead/id
            {"id": 7, "lead": None, "members": "lead muse.1"},
            {"id": ["ch"], "lead": ["boss"],
             "members": {"lead": 1, "muse.1": 2}},
            {"id": "ch-1", "lead": "lead", "members": 5},
            {"id": "ch-1", "lead": "lead", "members": None},
            {"id": "ch-1", "lead": "lead", "members": ("lead", "muse.1")},
            ["not-dict"], "str-channel", None, 5]
for ch in CHANNELS:
    for text in TEXTS:
        add(f"route:{ch!r:.40}:{text!r:.30}",
            ct._route_case(copy.deepcopy(ch), copy.deepcopy(text)),
            norm_exc(lambda ch=ch, text=text: ct.ChannelTasks.route_python(
                copy.deepcopy(ch), copy.deepcopy(text))),
            lambda v: (ct._decode(v["owner"]), v["instruction"]))

# ---- require_member ----
for owner in NAMES[:20] + [None, 1, ["a"]]:
    for cid in ["ch-1", "missing", None, 1, ["x"], True]:
        store = make_store(channels={"ch-1": channel()})
        add(f"require:{owner!r}:{cid!r}",
            ct._require_member_case(store, copy.deepcopy(cid),
                                    copy.deepcopy(owner)),
            norm_exc(lambda owner=owner, cid=cid:
                     make_store(channels={"ch-1": channel()})
                     ._require_member_python(copy.deepcopy(cid),
                                             copy.deepcopy(owner))))

# ---- queue / counts / open ----
def items_store(items):
    marked = []
    for i, a in enumerate(items):
        a = copy.deepcopy(a)
        if isinstance(a, dict):
            a["_idx"] = i
        marked.append(a)
    return make_store(attention={f"k{i}": a for i, a in enumerate(marked)}), marked


def queue_case(label, items):
    store, marked = items_store(items)
    values, err = ct._attention_values(store)
    add(f"queue:{label}", ct._items_case("attention_queue", values, err),
        norm_exc(lambda: [a["_idx"] for a in
                          items_store(items)[0].attention_queue_python()]))


def counts_case(label, items):
    store, _ = items_store(items)
    values, err = ct._attention_values(store)
    add(f"counts:{label}", ct._items_case("attention_counts", values, err),
        norm_exc(lambda: items_store(items)[0].attention_counts_python()))


def open_case(label, items, task_id):
    store, _ = items_store(items)
    values, err = ct._attention_values(store)
    add(f"open:{label}:{task_id!r}",
        ct._items_case("open_attention", values, err,
                       taskId=ct._value_field(copy.deepcopy(task_id))),
        norm_exc(lambda: [a["_idx"] for a in
                          items_store(items)[0]
                          ._open_attention_for_python(copy.deepcopy(task_id))]))


TYPES = list(ct.ATTENTION_TYPES)
STATES = ["open", "resolved", "dismissed", "cancelled"]
# 全类型×状态单条 + 组合排序
for ty, st in itertools.product(TYPES, STATES):
    queue_case(f"single-{ty}-{st}", [att(type_=ty, state=st)])
    counts_case(f"single-{ty}-{st}", [att(type_=ty, state=st)])
queue_case("all-types", [att(aid=f"a-{i}", type_=ty)
                         for i, ty in enumerate(reversed(TYPES))])
queue_case("same-prio-created", [
    att(aid="a-2", type_="failed", created="2026-01-02"),
    att(aid="a-1", type_="failed", created="2026-01-01"),
    att(aid="a-3", type_="failed", created="2026-01-01")])
queue_case("empty", [])
counts_case("empty", [])
open_case("empty", [], "t-1")
for ty in TYPES + ["bogus", "", None, 1, True, ["approval"], {"x": 1}]:
    queue_case(f"type-{ty!r}", [att(type_=ty)])
    counts_case(f"type-{ty!r}", [att(type_=ty)])
    counts_case(f"type-closed-{ty!r}", [att(type_=ty, state="resolved")])
for missing in ["state", "type", "created_at", "id", "task_id"]:
    a = att()
    del a[missing]
    queue_case(f"missing-{missing}", [a])
    counts_case(f"missing-{missing}", [a])
    open_case(f"missing-{missing}", [a], "t-1")
for bad in [["x"], "str", None, 5, True]:
    queue_case(f"nondict-{bad!r}", [bad])
    counts_case(f"nondict-{bad!r}", [bad])
    open_case(f"nondict-{bad!r}", [bad], "t-1")
# created/id 怪类型比较（两条，方向确定）
for c1, c2 in [(1, 2), (2, 1), (1.5, 2), (True, 2), ("a", "b"),
               (None, "a"), ("a", None), (1, "a"), ("a", 1),
               (["a"], ["b"]), (("a",), ("b",)), ({"a": 1}, {"a": 1})]:
    queue_case(f"created-{c1!r}-{c2!r}", [
        att(aid="a-1", type_="failed", created=c1),
        att(aid="a-2", type_="failed", created=c2)])
for i1, i2 in [(2, 1), ("b", "a"), (None, "a"), (1, "a")]:
    queue_case(f"id-{i1!r}-{i2!r}", [
        att(aid=i1, type_="failed"), att(aid=i2, type_="failed")])
for tid in ["t-1", "t-2", None, 1, True, 1.0, ["t-1"]]:
    open_case("filter", [att(task_id="t-1"), att(aid="a-2", task_id="t-2"),
                         att(aid="a-3", task_id="t-1", state="resolved"),
                         att(aid="a-4", task_id=1)], tid)
# 容器畸形
for bad_container in [[], None, "x", 5]:
    store = make_store()
    store._data["attention"] = copy.deepcopy(bad_container)
    values, err = ct._attention_values(store)
    for kind, oracle in [("attention_queue", "attention_queue_python"),
                         ("attention_counts", "attention_counts_python")]:
        def run(bad_container=bad_container, oracle=oracle):
            s = make_store()
            s._data["attention"] = copy.deepcopy(bad_container)
            return getattr(s, oracle)()
        add(f"container:{kind}:{bad_container!r}",
            ct._items_case(kind, values, err), norm_exc(run))

# ---- add_attention 守卫 ----
def add_case(label, type_, title, task_id, items, tasks=None):
    tasks = tasks if tasks is not None else {"t-1": task()}
    store = make_store(tasks=tasks)
    def oracle():
        s = make_store(tasks=tasks)
        item = s.add_attention_python(copy.deepcopy(type_),
                                      copy.deepcopy(title),
                                      copy.deepcopy(task_id), "",
                                      copy.deepcopy(items))
        return {"title": item["title"],
                "items": item["items"] if items is not None else None}
    add(f"add:{label}",
        ct._add_attention_case(store, copy.deepcopy(type_),
                               copy.deepcopy(title), copy.deepcopy(task_id),
                               copy.deepcopy(items)),
        norm_exc(oracle))


for ty in TYPES + ["bogus", "", None, 1, True, ["question"]]:
    add_case(f"type-{ty!r}", ty, "hi", None, None)
for title in ["hi", "  hi  ", "", "   ", None, 1, ["hi"], True]:
    add_case(f"title-{title!r}", "question", title, None, None)
for items in [None, [], ["p1"], ["p1", "p2"], ["p1", "p1"], [1, "1"],
              [1, 2], "ab", {"k": 1}, 5, True, (("p1",),)]:
    for ty in ["approval", "question", "reply"]:
        add_case(f"items-{ty}-{items!r}", ty, "hi", None, items)
for state in ["queued", "running", "waiting", "completed", "cancelled",
              "bogus", None, 1, ["completed"]]:
    for ty in ["question", "approval", "reply", "takeover"]:
        add_case(f"task-{state!r}-{ty}", ty, "hi", "t-1", None,
                 tasks={"t-1": task(state=state)})
add_case("task-missing-state", "reply", "hi", "t-1", None,
         tasks={"t-1": {k: v for k, v in task().items() if k != "state"}})
for tid in ["missing", ["x"], {"x": 1}, True, 1]:
    add_case(f"tid-{tid!r}", "question", "hi", tid, None)

# ---- dismiss / answer / decide / takeover 守卫 ----
def guard_case(label, kind, item, oracle_fn, case, normalize=lambda v: v):
    add(f"{kind}:{label}", case, norm_exc(oracle_fn), normalize)


def store_with(item, tasks=None):
    return make_store(tasks=tasks if tasks is not None else {"t-1": task()},
                      attention={"a-1": item})


for ty in TYPES + ["bogus", None, 1, ["approval"]]:
    for st in STATES + ["bogus", None]:
        item = att(type_=ty, state=st)
        guard_case(f"{ty!r}-{st!r}", "dismiss", item,
                   lambda item=item: store_with(item)
                   .dismiss_attention_python("a-1") and "ok",
                   {"kind": "dismiss", "item": ct._item_fact(item),
                    "attentionId": ct._value_field("a-1")})
for missing in ["state", "id", "type"]:
    item = att()
    del item[missing]
    guard_case(f"missing-{missing}", "dismiss", item,
               lambda item=item: store_with(item)
               .dismiss_attention_python("a-1") and "ok",
               {"kind": "dismiss", "item": ct._item_fact(item),
                "attentionId": ct._value_field("a-1")})
for ty in ["question", "approval", "reply", None]:
    for answer in ["yes", "  yes ", "", "  ", None, 1, True]:
        item = att(type_=ty)
        guard_case(f"{ty!r}-{answer!r}", "answer", item,
                   lambda item=item, answer=answer: store_with(item)
                   .answer_question_python("a-1", copy.deepcopy(answer))
                   ["resolution"],
                   {"kind": "answer", "item": ct._item_fact(item),
                    "attentionId": ct._value_field("a-1"),
                    "answer": ct._value_field(copy.deepcopy(answer))})
for ty in ["approval", "question", None]:
    for approved in [True, False, 1, 0, "true", None]:
        for item_ids in [None, [], ["p1"], ["p1", "p2"], ["p2", "p1"],
                         ["p1", "p1"], ["p1", "p2", "p3"], [1, 2],
                         "p1p2", 5]:
            item = att(type_=ty, items=["p1", "p2"])
            guard_case(f"{ty!r}-{approved!r}-{item_ids!r}", "decide", item,
                       lambda item=item, approved=approved, item_ids=item_ids:
                       store_with(item).decide_approval_python(
                           "a-1", copy.deepcopy(approved),
                           copy.deepcopy(item_ids)) and "ok",
                       ct._decide_case(item, "a-1", copy.deepcopy(approved),
                                       copy.deepcopy(item_ids)))
for parts in [[], ["p1"], "ab", {"p1": 1}, 5, None, [["p1"]], [1, 2]]:
    item = att(type_="approval", items=[])
    item["items"] = copy.deepcopy(parts)
    for item_ids in [None, ["p1"], ["a", "b"], [1, 2]]:
        guard_case(f"parts-{parts!r}-{item_ids!r}", "decide", item,
                   lambda item=item, item_ids=item_ids: store_with(item)
                   .decide_approval_python("a-1", True,
                                           copy.deepcopy(item_ids)) and "ok",
                   ct._decide_case(item, "a-1", True,
                                   copy.deepcopy(item_ids)))
item = att(type_="approval")
del item["items"]
guard_case("missing-items", "decide", item,
           lambda: store_with(item).decide_approval_python("a-1", True)
           and "ok",
           ct._decide_case(item, "a-1", True, None))
for ty in ["takeover", "question", None]:
    for tid in ["t-1", None, "", 0, False]:
        item = att(type_=ty, task_id=tid)
        # oracle 全程含 reassign: 仅 tid 为真任务时可达变更段
        tasks = {"t-1": task()}
        channels = {"ch-1": channel(members=["lead", "muse.1", "new.1"])}
        def oracle(item=item, tasks=tasks, channels=channels):
            s = make_store(tasks=tasks, attention={"a-1": item},
                           channels=channels)
            return s.resolve_takeover_python("a-1", "new.1") and "ok"
        guard_case(f"{ty!r}-{tid!r}", "takeover", item, oracle,
                   {"kind": "takeover", "item": ct._item_fact(item),
                    "attentionId": ct._value_field("a-1")})

# ---- 随机变异 ----
rng = random.Random(20261219)
N_RAND = 120 if QUICK else 700
for i in range(N_RAND):
    n = rng.randrange(0, 7)
    items = [att(aid=f"a-{rng.randrange(5)}",
                 type_=rng.choice(TYPES + ["bogus"]),
                 task_id=rng.choice(["t-1", "t-2", None]),
                 state=rng.choice(STATES),
                 created=f"2026-01-{rng.randrange(1, 28):02d}")
             for _ in range(n)]
    queue_case(f"rand{i}", items)
    counts_case(f"rand{i}", items)
    open_case(f"rand{i}", items, rng.choice(["t-1", "t-2", None]))
for i in range(N_RAND // 2):
    members = rng.sample(["lead", "muse.1", "中文", "boss"],
                         rng.randrange(0, 4))
    ch = channel(lead=rng.choice(["lead", "boss"]), members=members)
    text = rng.choice(["@muse.1 go", "@lead go", "@中文 go", "plain",
                       "@boss", "@ghost x y", "  @muse.1  x  "])
    add(f"route-rand{i}", ct._route_case(ch, text),
        norm_exc(lambda ch=ch, text=text:
                 ct.ChannelTasks.route_python(copy.deepcopy(ch), text)),
        lambda v: (ct._decode(v["owner"]), v["instruction"]))
    add_case(f"rand{i}", rng.choice(TYPES + ["bogus"]),
             rng.choice(["hi", "", "  x "]),
             rng.choice([None, "t-1", "missing"]),
             rng.choice([None, [], ["p1"], ["p1", "p1"]]),
             tasks={"t-1": task(state=rng.choice(
                 ["queued", "running", "completed", "cancelled"]))})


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
    scenarios = []
    # (label, setup, act) act(store) -> 可比较结果
    def base_store():
        s = make_store(tasks={"t-1": task(state="running")},
                       channels={"ch-1": channel()})
        return s
    acts = [
        ("route-mention", lambda s: s.post_message("ch-1", "@muse.1 hi")),
        ("route-lead", lambda s: s.post_message("ch-1", "plain")),
        ("route-ghost", lambda s: s.post_message("ch-1", "@ghost hi")),
        ("add-approval", lambda s: s.add_attention(
            "approval", " ok? ", task_id="t-1", items=["p1", "p2"])),
        ("add-question-terminal", lambda s: (
            s._data["tasks"]["t-1"].update(state="completed"),
            s.add_attention("question", "q", task_id="t-1"))[1]),
        ("add-empty-task-id", lambda s: s.add_attention(
            "reply", "r", task_id="")),
        ("queue-counts", lambda s: (
            s.add_attention("reply", "r"), s.add_attention("approval", "a"),
            [a["id"] for a in s.attention_queue()],
            s.attention_counts())[2:]),
        ("dismiss-reply", lambda s: s.dismiss_attention(
            s.add_attention("reply", "r")["id"])),
        ("dismiss-approval", lambda s: s.dismiss_attention(
            s.add_attention("approval", "a")["id"])),
        ("answer", lambda s: s.answer_question(
            s.add_attention("question", "q", task_id="t-1")["id"], " yes ")),
        ("decide-partial", lambda s: s.decide_approval(
            s.add_attention("approval", "a", task_id="t-1",
                            items=["p1", "p2"])["id"], True, ["p1"])),
        ("decide-approve", lambda s: s.decide_approval(
            s.add_attention("approval", "a", task_id="t-1",
                            items=["p1"])["id"], True)),
        ("decide-reject", lambda s: s.decide_approval(
            s.add_attention("approval", "a", task_id="t-1")["id"], False)),
        ("takeover", lambda s: s.resolve_takeover(
            s.add_attention("takeover", "t", task_id="t-1")["id"], "lead")),
        ("member-bad", lambda s: s.create_channel("x", "a b")),
        ("require-member", lambda s: s._require_member("ch-1", "ghost")),
    ]
    for label, act in acts:
        # oracle 路: 回滚开关开走 *_python 全程
        old = os.environ.get("ROUTE_ATTENTION_RUST_CHECK")
        os.environ["ROUTE_ATTENTION_RUST_CHECK"] = "0"
        os.environ["CHANNEL_TASK_RUST_CHECK"] = "0"
        s1 = base_store()
        oracle = norm_exc(lambda: scrub(act(s1)))
        oracle_data = scrub(copy.deepcopy(s1._data))
        if old is None:
            os.environ.pop("ROUTE_ATTENTION_RUST_CHECK", None)
        else:
            os.environ["ROUTE_ATTENTION_RUST_CHECK"] = old
        os.environ.pop("CHANNEL_TASK_RUST_CHECK", None)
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
                   CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        s = make_store(channels={"ch-1": channel()})
        check("rollback:route", ("ok", "muse.1"),
              norm_exc(lambda: s.post_message("ch-1", "@muse.1 hi")["owner"]))
        check("rollback:counts", ("ok", 0),
              norm_exc(lambda: s.attention_counts()["needs_count"]))
        check("rollback:member", ("ok", "muse.1"),
              norm_exc(lambda: ct._check_member_name(" muse.1 ")))
    finally:
        restore_env(old)

    def probe_all(label):
        """每 kind 探针: 全部 fail-closed 抛 _RustUnavailable 且不落变更。"""
        s = make_store(tasks={"t-1": task()},
                       channels={"ch-1": channel()},
                       attention={"a-1": att(type_="reply")})
        probes = {
            "member": lambda: ct._check_member_name("muse.1"),
            "route": lambda: ct.ChannelTasks.route(channel(), "@muse.1 hi"),
            "require": lambda: s._require_member("ch-1", "muse.1"),
            "queue": lambda: s.attention_queue(),
            "counts": lambda: s.attention_counts(),
            "open": lambda: s._open_attention_for("t-1"),
            "add": lambda: s.add_attention("reply", "r"),
            "dismiss": lambda: s.dismiss_attention("a-1"),
            "answer": lambda: s.answer_question("a-1", "yes"),
            "decide": lambda: s.decide_approval("a-1", True),
            "takeover": lambda: s.resolve_takeover("a-1", "lead"),
        }
        for name, fn in probes.items():
            got = norm_exc(fn)
            check(f"{label}:{name}", "_RustUnavailable",
                  got[1] if got[0] == "exc" else got)
        check(f"{label}:no-mutation", "open",
              s._data["attention"]["a-1"]["state"])
        check(f"{label}:no-add", 1, len(s._data["attention"]))
        check(f"{label}:last-error", True, ct.LAST_RUST_ERROR is not None)

    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   ROUTE_ATTENTION_RUST_CHECK=None)
    try:
        probe_all("missing-bin")
    finally:
        restore_env(old)

    fakes = {
        "garbage": "#!/bin/sh\necho not-json\n",
        "ok-false": "#!/bin/sh\necho '{\"ok\":false,\"results\":[]}'\n",
        "missing-value": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                         "[{\"status\":\"ok\"}]}'\n",
        "bad-error-type": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                          "[{\"status\":\"error\",\"errorType\":\"Nope\","
                          "\"error\":\"x\"}]}'\n",
        # 形状造绿: 每 kind 都给错形状 value
        "wrong-shape": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                       "[{\"status\":\"ok\",\"value\":12345}]}'\n",
        "counts-inconsistent": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
            "[{\"status\":\"ok\",\"value\":{\"needs_count\":99,"
            "\"reply_count\":0,\"total_open\":99,\"by_type\":{\"failed\":0,"
            "\"question\":0,\"approval\":0,\"takeover\":0,\"reply\":0}}}]}'\n",
        "indices-dup": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
                       "[{\"status\":\"ok\",\"value\":[0,0]}]}'\n",
        "route-undecodable": "#!/bin/sh\necho '{\"ok\":true,\"results\":"
            "[{\"status\":\"ok\",\"value\":{\"owner\":"
            "{\"__other_type\":\"set\"},\"instruction\":\"hi\"}}]}'\n",
    }
    # 计数顶层类型造绿: needs/reply/total 各 bool/float 一档, 数值与
    # by_type 求和 == 相等 (True == 1、1.0 == 1) 只类型畸形, 护栏
    # 须 type is int 严查 fail-closed (刑部审加速Rust7 条件1)
    counts_type_fakes = {}
    for name, needs, reply_c, total, approval, reply_by in [
            ("counts-needs-bool", True, 0, 1, 1, 0),
            ("counts-needs-float", 1.0, 0, 1, 1, 0),
            ("counts-reply-bool", 0, True, 1, 0, 1),
            ("counts-reply-float", 0, 1.0, 1, 0, 1),
            ("counts-total-bool", 0, 1, True, 0, 1),
            ("counts-total-float", 0, 1, 1.0, 0, 1)]:
        value = {"needs_count": needs, "reply_count": reply_c,
                 "total_open": total,
                 "by_type": {"failed": 0, "question": 0,
                             "approval": approval, "takeover": 0,
                             "reply": reply_by}}
        counts_type_fakes[name] = (
            "#!/bin/sh\necho '" + json.dumps(
                {"ok": True, "results": [
                    {"status": "ok", "value": value}]}) + "'\n")
    fakes.update(counts_type_fakes)
    with tempfile.TemporaryDirectory() as td:
        for name, script in fakes.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake),
                           ROUTE_ATTENTION_RUST_CHECK=None)
            try:
                probe_all(f"fake-{name}")
            finally:
                restore_env(old)
        # 计数类型假档专项: attention_counts 本身须 malformed 收敛
        # (_RustUnavailable + LAST_RUST_ERROR 记 malformed + 不落变更)
        for name in counts_type_fakes:
            old = with_env(CONSOLE_CORE_BIN=str(Path(td) / name),
                           ROUTE_ATTENTION_RUST_CHECK=None)
            try:
                s = make_store(attention={"a-1": att(type_="reply")})
                before = copy.deepcopy(s._data)
                got = norm_exc(lambda: s.attention_counts())
                check(f"fake-{name}:counts-malformed",
                      "_RustUnavailable",
                      got[1] if got[0] == "exc" else got)
                check(f"fake-{name}:counts-malformed-cause", True,
                      "malformed" in (ct.LAST_RUST_ERROR or ""))
                check(f"fake-{name}:counts-no-mutation", before, s._data)
            finally:
                restore_env(old)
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
            s = make_store()
            got = norm_exc(lambda: s.attention_counts())
            check("fake-timeout:counts", "_RustUnavailable",
                  got[1] if got[0] == "exc" else got)
        finally:
            restore_env(old)
        # capture: 子进程 env/stdin 无 secret, env 仅 PATH, argv 子命令
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            "echo '{\"ok\":true,\"results\":[{\"status\":\"ok\","
            "\"value\":\"muse.1\"}]}'\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-route-attention"
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       FAKE_API_KEY=marker, CONSOLE_EVENT_SECRET=marker)
        try:
            check("capture:member", ("ok", "muse.1"),
                  norm_exc(lambda: ct._check_member_name("muse.1")))
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        check("capture:argv", True, "route-attention-check --stdin" in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})
    # 协议畸形 exit 2
    binp = ct._console_core_bin()
    for label, payload in [("empty-cases", {"cases": []}),
                           ("unknown-kind", {"cases": [{"kind": "nope"}]}),
                           ("missing-field", {"cases": [
                               {"kind": "member_name"}]})]:
        proc = subprocess.run(
            [str(binp), "route-attention-check", "--stdin"],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=10, env={"PATH": os.environ.get("PATH", "")})
        check(f"protocol:{label}", 2, proc.returncode)


def main():
    cases = CASES[::3] if QUICK else CASES
    results, err = run_rust(cases)
    if results is None:
        print(f"SKIP matrix-route-attention: {err} (未接通, 硬失败)")
        return 1
    for (label, _, oracle, normalize), result in zip(cases, results):
        check(label, oracle, norm_rust(result, normalize))
    print(f"matrix-route-attention: {len(cases)} cases, "
          f"{len(fails)} mismatches")
    thin = thin_shell_checks()
    print(f"thin-shell: {thin} checks, {len(fails)} mismatches total")
    failclosed_checks()
    print(f"rollback/failclosed/capture done, {len(fails)} mismatches total")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
