#!/usr/bin/env python3
"""批量判定通道矩阵: batch-check vs 单条子命令 vs Python oracle
（加速Rust11，工部施工；GLM 周额度 0% 明标降级零调用）。

背景: channel-task-check / route-attention-check 协议本就是
{"cases":[...]} 数组, 但 Python 薄壳恒发 1 条逐判定 spawn。本批
新增 console-core batch-check 一次 spawn 处理多条 (可跨两判定核
混批), Python 入口 _judge_batch, 真实面 export_console 与 CLI
attention-list 的 counts+queue 合批。本矩阵验:
1. 等价: case 池 (两判定核多 kind, 事实由生产薄壳工厂生成) 批量
   结果与逐条单条子命令结果逐字相等 (同判定源 check_case, 验
   通道不错位/不污染/顺序对应); 抽样 kind 另与 Python oracle
   (*_python 原判定, 不自比) 对照 (单条 vs oracle 全量已由前批
   矩阵守, 本批抽样核三方一致)。
2. 隔离: 语义错条/结构畸形条 (未知 kind/缺字段/未知 check/条目
   非对象/case 非对象) 混批位置轮换, 他条结果不变; 畸形条逐条
   malformed 只拒绝该条, 与单条 exit 2 收敛方向等价。
3. 信封: 空批/超上限/非数组/非 JSON 整体 exit 2; Python 侧
   信封/等长/逐条形状篡改整批 fail-closed 不部分采信 (假二进制
   形状档), 假 ok 造绿经逐 kind validator 拦, 非法 UTF-8/超时/
   二进制缺失 fail-closed 数据不变。
4. 真实面: attention_counts_and_queue/export_console/CLI
   attention-list 对照 oracle (含畸形条目), spawn 计数批量=1
   (export 原 2), BATCH_RUST_CHECK=0 逐条单 spawn 结果等价,
   ROUTE_ATTENTION_RUST_CHECK=0 纯 Python 回滚; capture 假二进
   制核 env 仅 PATH、stdin 无 secret/title/body marker。
5. 处理序等价 (刑部加速Rust11 条件1 返工): 语义错在前+畸形在
   后/畸形在前+语义在后/ok+语义+畸形/validator 失败在前+畸形
   在后, 批量 vs BATCH_RUST_CHECK=0 回滚 (逐条 spawn 后立即经
   共用逐条处理函数处理) vs 逐条单判定三方异常类型文案与
   LAST_RUST_ERROR 一致, 回滚首错后条不 spawn (spawn 计数守);
   空 specs/超 512/未知 check 两路同在 spawn 前拒绝 (空批不
   返回 []), 批量 vs 回滚异常类型文案一致且零 spawn。
6. case 非对象档 (刑部复核残余条件返工2): case_factory 返回
   非 dict ([1,2]/"x"/None/123/True) 及 ok/语义错混非 dict,
   两路同在 spawn 前经 _validate_batch_entries 以原批量文案
   malformed_case: 条目 case 须为对象 拒绝, 文案+LAST 逐字
   一致且零 spawn (不再批量条目层 vs 回滚 case.kind 两文案)。
   「逐字一致」仅限 check_case 层畸形; 信封/编码层 (NaN/孤
   代理位置偏移、set/bytes TypeError) 本档只断言异常类型
   一致, 不比文案/LAST。
helper 缺失档 (加速Rust12刑部条件1全量自查返工): _batch_check
=None x BATCH_RUST_CHECK=0 逐条单 spawn 等价逐条单判定 (含
编程错误本地同口径校验零 spawn), 未设回滚整批 fail-closed。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制缺失/
未接通 SKIP 明标非零退出, 不造绿。
明标序差: 全部 case 先建后 spawn (后条构建 encode 错先于前条
判定语义错), export queue 判定提前到 tasks 行构建前 (双畸形
异常序可能不同, 拒绝方向同为抛错不落盘); unavailable 文案
前缀 batch check 与单条不同, 矩阵只比异常类型不比该文案。
"""
import copy, itertools, json, os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "channels"))
sys.path.insert(0, str(ROOT / "backend"))
import channel_tasks as ct

fails = []
QUICK = "--quick" in sys.argv[1:]


def check(label, expected, got):
    if expected != got:
        fails.append((label, expected, got))
        if len(fails) <= 20:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def norm_exc(fn):
    try:
        return ("ok", fn())
    except Exception as e:
        key = repr(e.args[0]) if isinstance(e, KeyError) and e.args else None
        return ("exc", type(e).__name__, str(e), key)


def task(tid="t-1", state="queued", parent=None, **kw):
    t = {"id": tid, "root": tid, "parent": parent, "channel_id": "ch-1",
         "owner": "muse.1", "state": state, "instruction": "do it",
         "error": None, "result": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00",
         "updated_at": "2026-12-19T00:00:00+00:00"}
    t.update(kw)
    return t


def att(aid="a-1", type_="approval", task_id="t-1", state="open", **kw):
    a = {"id": aid, "type": type_, "task_id": task_id,
         "channel_id": "ch-1", "title": "x", "body": "", "items": [],
         "state": state, "resolution": None, "revision": 1,
         "created_at": "2026-12-19T00:00:00+00:00",
         "resolved_at": None}
    a.update(kw)
    return a


def channel(cid="ch-1", lead="lead", members=("lead", "muse.1")):
    return {"id": cid, "name": "c", "lead": lead, "instructions": "",
            "members": list(members), "revision": 1,
            "created_at": "x", "updated_at": "x"}


def make_store(tasks=None, channels=None, attention=None):
    s = ct.ChannelTasks()
    if tasks:
        s._data["tasks"].update(tasks)
    if channels:
        s._data["channels"].update(channels)
    if attention:
        s._data["attention"].update(attention)
    return s


# ---- case 池: (label, check, case) ----
POOL = []


def add(label, check_name, case):
    POOL.append((label, check_name, case))


NAMES = ["muse.1", " lead ", "", "a b", "@a", "中文名", None, 1, True,
         ["a"], {"a": 1}]
for n in NAMES:
    add(f"member:{n!r}", "route-attention",
        {"kind": "member_name", "name": ct._value_field_r(copy.deepcopy(n))})

TEXTS = ["hello", "@muse.1 do it", "@ghost hi", "@muse.1", "", None, 1]
for ch in [channel(), channel(members=["lead"]), {"id": "ch-9"}]:
    for text in TEXTS:
        add(f"route:{text!r}", "route-attention",
            ct._route_case(copy.deepcopy(ch), copy.deepcopy(text)))

for owner in ["lead", "ghost", "", None, 1]:
    s = make_store(channels={"ch-1": channel()})
    add(f"require:{owner!r}", "route-attention",
        ct._require_member_case(s, "ch-1", copy.deepcopy(owner)))

ITEM_SETS = [
    {},
    {"a-1": att()},
    {"a-1": att(type_="reply"), "a-2": att("a-2", "question"),
     "a-3": att("a-3", "approval", state="resolved"),
     "a-4": att("a-4", "failed", task_id="t-2")},
    {"a-1": att(type_="bogus")},
    {"a-1": {"id": "a-1"}},
    {"a-1": "not-dict"},
    {"a-1": att(state="open", created_at=None),
     "a-2": att("a-2", "reply", created_at="2026-12-18T00:00:00+00:00")},
]
for i, items in enumerate(ITEM_SETS):
    s = make_store(attention=copy.deepcopy(items))
    values, container_error = ct._attention_values(s)
    for kind in ("attention_counts", "attention_queue"):
        add(f"{kind}:{i}", "route-attention",
            ct._items_case(kind, values, container_error))
    for tid in ("t-1", "t-2", None, 1):
        add(f"open:{i}:{tid!r}", "route-attention",
            ct._items_case("open_attention", values, container_error,
                           taskId=ct._value_field(copy.deepcopy(tid))))

for item in [att(), att(type_="reply"), att(state="resolved"),
             {"id": "a-1"}, "junk"]:
    add(f"dismiss:{item!r:.30}", "route-attention",
        {"kind": "dismiss", "item": ct._item_fact(copy.deepcopy(item)),
         "attentionId": ct._value_field("a-1")})
    add(f"answer:{item!r:.30}", "route-attention",
        {"kind": "answer", "item": ct._item_fact(copy.deepcopy(item)),
         "attentionId": ct._value_field("a-1"),
         "answer": ct._value_field(" yes ")})

for state in ct.TRANSITIONS:
    for target in list(ct.TRANSITIONS) + ["bogus", None, 1]:
        add(f"transition:{state}->{target!r}", "channel-task",
            ct._transition_case(task(state=state), copy.deepcopy(target)))
add("transition:non-dict", "channel-task",
    ct._transition_case("junk", "running"))
add("transition:missing-state", "channel-task",
    ct._transition_case({"id": "t-1"}, "running"))

for rev, expected in [(1, 1), (1, 2), (1, None), ("1", 1), (1, True)]:
    add(f"revision:{rev!r}:{expected!r}", "channel-task",
        ct._revision_case(task(revision=copy.deepcopy(rev)),
                          copy.deepcopy(expected)))

ANCESTRY_TASKS = {
    "root": task("root", state="running"),
    "mid": task("mid", state="waiting", parent="root"),
    "leaf": task("leaf", state="queued", parent="mid"),
    "orphan": task("orphan", state="queued", parent="missing"),
    "blocked": task("blocked", state="failed", parent="root"),
    "child-of-blocked": task("child-of-blocked", parent="blocked"),
}
for tid in ANCESTRY_TASKS:
    s = make_store(tasks=copy.deepcopy(ANCESTRY_TASKS))
    add(f"ancestry:{tid}", "channel-task",
        ct._ancestry_case(s, s._data["tasks"][tid]))
    add(f"dispatch:{tid}", "channel-task",
        ct._dispatch_case(s, s._data["tasks"][tid], tid, False))
    add(f"dispatch-claimed:{tid}", "channel-task",
        ct._dispatch_case(s, s._data["tasks"][tid], tid, True))

# 结构畸形条 (逐条 malformed, 不进等价池单条对照——单条为 exit 2)
MALFORMED = [
    ("unknown-kind", "route-attention", {"kind": "nope"}),
    ("missing-field", "route-attention", {"kind": "member_name"}),
    ("kind-non-str", "channel-task", {"kind": 1}),
    ("missing-kind", "channel-task", {}),
]


def run_single(check_name, case):
    binp = ct._console_core_bin()
    proc = subprocess.run(
        [str(binp), ct._BATCH_CHECKS[check_name], "--stdin"],
        input=json.dumps({"cases": [case]}, ensure_ascii=False),
        capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ.get("PATH", "")})
    return proc


def run_batch_raw(entries):
    binp = ct._console_core_bin()
    return subprocess.run(
        [str(binp), "batch-check", "--stdin"],
        input=json.dumps({"cases": entries}, ensure_ascii=False),
        capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ.get("PATH", "")})


def equivalence_checks(pool):
    # 单条逐字结果 (结构畸形不在池内, 单条应 rc=0)
    singles = []
    for label, check_name, case in pool:
        proc = run_single(check_name, case)
        doc = json.loads(proc.stdout)
        check(f"single-rc:{label}", (0, True),
              (proc.returncode, doc.get("ok")))
        singles.append(doc["results"][0])
    # 整池一批 (≤512 分块) 与单条逐字相等
    batched = []
    for i in range(0, len(pool), 400):
        chunk = pool[i:i + 400]
        proc = run_batch_raw([{"check": c, "case": case}
                              for _, c, case in chunk])
        doc = json.loads(proc.stdout)
        check(f"batch-rc:{i}", (0, True, len(chunk)),
              (proc.returncode, doc.get("ok"), len(doc.get("results", []))))
        batched.extend(doc["results"])
    for (label, _, _), single, batch in zip(pool, singles, batched):
        check(f"batch-eq-single:{label}", single, batch)
    # 逆序一批: 结果随条目走, 顺序对应不错位
    rev = list(reversed(pool))
    proc = run_batch_raw([{"check": c, "case": case} for _, c, case in rev])
    doc = json.loads(proc.stdout)
    for (label, _, _), single, batch in zip(
            rev, reversed(singles), doc["results"]):
        check(f"batch-rev:{label}", single, batch)
    # 随机子批 (确定性种子): 任意组合等价
    rng = random.Random(20261219)
    for trial in range(12 if QUICK else 40):
        idx = [rng.randrange(len(pool))
               for _ in range(rng.randrange(1, 9))]
        proc = run_batch_raw([{"check": pool[i][1], "case": pool[i][2]}
                              for i in idx])
        doc = json.loads(proc.stdout)
        check(f"batch-rand{trial}:len", len(idx),
              len(doc.get("results", [])))
        for i, batch in zip(idx, doc["results"]):
            check(f"batch-rand{trial}:{pool[i][0]}", singles[i], batch)
    return singles


def oracle_checks():
    """抽样三方: 批量结果 vs Python oracle (*_python 不自比)。"""
    def batch_one(check_name, case):
        return ct._run_batch_rust([(check_name, case)])[0]

    def norm_result(result, normalize=lambda v: v):
        if result["status"] == "error":
            try:
                ct._raise_semantic(result)
            except Exception as e:
                key = (repr(e.args[0])
                       if isinstance(e, KeyError) and e.args else None)
                return ("exc", type(e).__name__, str(e), key)
            return ("exc", "?", "?", None)
        if result["status"] == "malformed":
            return ("malformed", result["error"])
        return ("ok", normalize(result["value"]))

    for n in NAMES:
        case = {"kind": "member_name",
                "name": ct._value_field_r(copy.deepcopy(n))}
        check(f"oracle:member:{n!r}",
              norm_exc(lambda n=n: ct._check_member_name_python(
                  copy.deepcopy(n))),
              norm_result(batch_one("route-attention", case)))
    for i, items in enumerate(ITEM_SETS):
        s = make_store(attention=copy.deepcopy(items))
        values, container_error = ct._attention_values(s)
        ids = [v.get("id") if isinstance(v, dict) else None
               for v in values]
        check(f"oracle:counts:{i}",
              norm_exc(lambda s=s: s.attention_counts_python()),
              norm_result(batch_one(
                  "route-attention",
                  ct._items_case("attention_counts", values,
                                 container_error)),
                  lambda v: ct._validate_counts(v, len(values))))
        check(f"oracle:queue:{i}",
              norm_exc(lambda s=s: [a["id"] for a in
                                    s.attention_queue_python()]),
              norm_result(batch_one(
                  "route-attention",
                  ct._items_case("attention_queue", values,
                                 container_error)),
                  lambda idxs: [ids[j] for j in idxs]))
        check(f"oracle:open:{i}",
              norm_exc(lambda s=s: [a["id"] for a in
                                    s._open_attention_for_python("t-1")]),
              norm_result(batch_one(
                  "route-attention",
                  ct._items_case("open_attention", values,
                                 container_error,
                                 taskId=ct._value_field("t-1"))),
                  lambda idxs: [ids[j] for j in idxs]))
    for state in ct.TRANSITIONS:
        for target in ct.TRANSITIONS:
            def oracle(state=state, target=target):
                s = make_store(tasks={"t-1": task(state=state)})
                t = s._data["tasks"]["t-1"]
                before = t["state"]
                s._transition_python(t, target)
                return "noop" if before == target else "apply"
            check(f"oracle:transition:{state}->{target}",
                  norm_exc(oracle),
                  norm_result(batch_one(
                      "channel-task",
                      ct._transition_case(task(state=state), target))))


def isolation_checks(pool, singles):
    # 畸形/语义错条混批位置轮换: 他条不变
    good_idx = [i for i, r in enumerate(singles) if r["status"] == "ok"][:3]
    err_idx = [i for i, r in enumerate(singles)
               if r["status"] == "error"][:2]
    base = [(pool[i][1], pool[i][2], singles[i]) for i in good_idx]
    bad_entries = (
        [{"check": c, "case": case} for _, c, case in MALFORMED]
        + [{"check": "goal-contract", "case": {"kind": "x"}},
           {"case": {"kind": "member_name"}},
           {"check": "route-attention"},
           {"check": "route-attention", "case": "junk"},
           "junk-entry", 42, None]
        + [{"check": pool[i][1], "case": pool[i][2]} for i in err_idx])
    bad_expected = (["malformed"] * (len(bad_entries) - len(err_idx))
                    + ["error"] * len(err_idx))
    for pos in range(len(base) + 1):
        entries = ([{"check": c, "case": case} for c, case, _ in base[:pos]]
                   + bad_entries
                   + [{"check": c, "case": case}
                      for c, case, _ in base[pos:]])
        proc = run_batch_raw(entries)
        doc = json.loads(proc.stdout)
        check(f"isolation:rc:{pos}", (0, len(entries)),
              (proc.returncode, len(doc.get("results", []))))
        results = doc["results"]
        for j, (_, _, single) in enumerate(base[:pos]):
            check(f"isolation:before:{pos}:{j}", single, results[j])
        for j, status in enumerate(bad_expected):
            check(f"isolation:bad:{pos}:{j}", status,
                  results[pos + j].get("status"))
        for j, (_, _, single) in enumerate(base[pos:]):
            check(f"isolation:after:{pos}:{j}", single,
                  results[pos + len(bad_entries) + j])
    # 信封畸形整体 exit 2
    binp = ct._console_core_bin()
    for label, payload in [
            ("empty", {"cases": []}),
            ("non-array", {"cases": "x"}),
            ("missing", {}),
            ("over-limit", {"cases": [
                {"check": "route-attention",
                 "case": {"kind": "attention_counts",
                          "containerError": None, "items": []}}] * 513})]:
        proc = run_batch_raw(payload["cases"]) if label != "missing" else \
            subprocess.run([str(binp), "batch-check", "--stdin"],
                           input=json.dumps(payload), capture_output=True,
                           text=True, timeout=10,
                           env={"PATH": os.environ.get("PATH", "")})
        check(f"envelope:{label}", 2, proc.returncode)
    proc = subprocess.run([str(binp), "batch-check", "--stdin"],
                          input="not-json", capture_output=True, text=True,
                          timeout=10,
                          env={"PATH": os.environ.get("PATH", "")})
    check("envelope:non-json", 2, proc.returncode)
    # 上限内 512 条合法
    proc = run_batch_raw([{"check": "route-attention",
                           "case": {"kind": "attention_counts",
                                    "containerError": None,
                                    "items": []}}] * 512)
    doc = json.loads(proc.stdout)
    check("envelope:at-limit", (0, 512),
          (proc.returncode, len(doc.get("results", []))))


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


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()
                if k not in ("generated_at",)}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def surface_store():
    return make_store(
        tasks={"t-1": task(instruction="SECRET-INSTRUCTION-MARKER")},
        channels={"ch-1": channel()},
        attention={
            "a-1": att(title="SECRET-TITLE-MARKER", body="SECRET-BODY"),
            "a-2": att("a-2", "reply"),
            "a-3": att("a-3", "question",
                       created_at="2026-12-18T00:00:00+00:00")})


def surface_checks():
    # 真实面对照 oracle + spawn 计数
    orig_run = ct.subprocess.run
    calls = []

    def counting(*a, **k):
        calls.append(a[0][1] if len(a[0]) > 1 else a[0])
        return orig_run(*a, **k)

    ct.subprocess.run = counting
    try:
        s = surface_store()
        calls.clear()
        counts, queue = s.attention_counts_and_queue()
        check("surface:batch-spawns", ["batch-check"], list(calls))
        check("surface:counts-oracle", s.attention_counts_python(), counts)
        check("surface:queue-oracle", s.attention_queue_python(), queue)
        calls.clear()
        exp = s.export_console()
        check("surface:export-spawns", ["batch-check"], list(calls))
        check("surface:export-counts", counts["needs_count"],
              exp["needs_count"])
        check("surface:export-queue", queue, exp["attention"])
        # 回滚逐条单 spawn, 结果等价
        old = with_env(BATCH_RUST_CHECK="0")
        try:
            calls.clear()
            c2, q2 = s.attention_counts_and_queue()
            check("surface:rollback-spawns",
                  ["route-attention-check"] * 2, list(calls))
            check("surface:rollback-eq", (counts, queue), (c2, q2))
            calls.clear()
            exp2 = s.export_console()
            check("surface:rollback-export-spawns",
                  ["route-attention-check"] * 2, list(calls))
            check("surface:rollback-export-eq", scrub(exp), scrub(exp2))
        finally:
            restore_env(old)
        # 纯 Python 回滚 (二进制缺失仍可用)
        old = with_env(ROUTE_ATTENTION_RUST_CHECK="0",
                       CONSOLE_CORE_BIN="/nonexistent/console-core")
        try:
            c3, q3 = s.attention_counts_and_queue()
            check("surface:python-rollback-eq", (counts, queue), (c3, q3))
        finally:
            restore_env(old)
        # 畸形条目: 批量与 oracle 异常类型一致, 数据不变
        for i, items in enumerate(ITEM_SETS):
            s = make_store(tasks={"t-1": task()},
                           channels={"ch-1": channel()},
                           attention=copy.deepcopy(items))
            before = copy.deepcopy(s._data)
            oracle = norm_exc(lambda s=s: (s.attention_counts_python(),
                                           s.attention_queue_python()))
            got = norm_exc(lambda s=s: s.attention_counts_and_queue())
            check(f"surface:malformed:{i}",
                  oracle if oracle[0] == "exc" else oracle[0],
                  got if got[0] == "exc" else got[0])
            check(f"surface:malformed-nomut:{i}", before, s._data)
            exp_got = norm_exc(lambda s=s: s.export_console())
            check(f"surface:export-malformed:{i}",
                  oracle[0] == "exc", exp_got[0] == "exc")
            check(f"surface:export-nomut:{i}", before, s._data)
    finally:
        ct.subprocess.run = orig_run


def failclosed_checks():
    def probe(label):
        s = surface_store()
        before = copy.deepcopy(s._data)
        got = norm_exc(lambda: s.attention_counts_and_queue())
        check(f"{label}:counts-queue", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        got = norm_exc(lambda: s.export_console())
        check(f"{label}:export", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check(f"{label}:no-mutation", before, s._data)
        check(f"{label}:last-error", True, ct.LAST_RUST_ERROR is not None)

    old = with_env(CONSOLE_CORE_BIN="/nonexistent/console-core",
                   ROUTE_ATTENTION_RUST_CHECK=None, BATCH_RUST_CHECK=None)
    try:
        probe("missing-bin")
    finally:
        restore_env(old)

    ok_counts = {"needs_count": 0, "reply_count": 0, "total_open": 0,
                 "by_type": {t: 0 for t in ct.ATTENTION_TYPES}}
    fakes = {
        "garbage": "#!/bin/sh\necho not-json\n",
        "ok-false": "#!/bin/sh\necho '{\"ok\":false,\"results\":[]}'\n",
        # 不等长: 只回 1 条 (counts ok) —— 整批拒绝不采信半批
        "short-results": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok", "value": ok_counts}]}) + "'\n",
        "long-results": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok", "value": ok_counts},
                {"status": "ok", "value": []},
                {"status": "ok", "value": []}]}) + "'\n",
        "missing-value": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok"},
                {"status": "ok", "value": []}]}) + "'\n",
        "bad-status": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "green", "value": ok_counts},
                {"status": "ok", "value": []}]}) + "'\n",
        "bad-error-type": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "error", "errorType": "Nope", "error": "x"},
                {"status": "ok", "value": []}]}) + "'\n",
        "malformed-no-error": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "malformed"},
                {"status": "ok", "value": []}]}) + "'\n",
        # 假 ok 造绿: counts 求和不一致 / queue 下标重复, validator 拦
        "counts-inconsistent": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok", "value": dict(ok_counts,
                                               needs_count=99,
                                               total_open=99)},
                {"status": "ok", "value": []}]}) + "'\n",
        "queue-dup": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok", "value": dict(
                    ok_counts, needs_count=2, total_open=2,
                    by_type=dict(ok_counts["by_type"], approval=1,
                                 question=1))},
                {"status": "ok", "value": [0, 0]}]}) + "'\n",
        # 第二条 malformed: counts 本可采信也须整面拒绝 (首错序:
        # counts 过、queue malformed 抛, 不返回半结果)
        "second-malformed": "#!/bin/sh\necho '" + json.dumps(
            {"ok": True, "results": [
                {"status": "ok", "value": ok_counts},
                {"status": "malformed", "error": "x"}]}) + "'\n",
    }
    with tempfile.TemporaryDirectory() as td:
        for name, script in fakes.items():
            fake = Path(td) / name
            fake.write_text(script)
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake),
                           ROUTE_ATTENTION_RUST_CHECK=None,
                           BATCH_RUST_CHECK=None)
            try:
                probe(f"fake-{name}")
            finally:
                restore_env(old)
        fake = Path(td) / "bad-utf8"
        fake.write_bytes(b"#!/bin/sh\nprintf '\\377\\376'\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       BATCH_RUST_CHECK=None)
        try:
            probe("fake-bad-utf8")
        finally:
            restore_env(old)
        fake = Path(td) / "slow"
        fake.write_text("#!/bin/sh\nsleep 3\n")
        fake.chmod(0o755)
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       BATCH_RUST_CHECK=None)
        try:
            s = surface_store()
            got = norm_exc(lambda: s.attention_counts_and_queue())
            check("fake-timeout", "_RustUnavailable",
                  got[1] if got[0] == "exc" else got)
        finally:
            restore_env(old)
        # capture: env 仅 PATH、stdin 无 secret/title/body/instruction
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        ok2 = json.dumps({"ok": True, "results": [
            {"status": "ok", "value": dict(
                ok_counts, needs_count=2, reply_count=1, total_open=3,
                by_type=dict(ok_counts["by_type"], approval=1,
                             question=1, reply=1))},
            {"status": "ok", "value": [0, 2, 1]}]})
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            f"echo '{ok2}'\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-batch"
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       BATCH_RUST_CHECK=None, FAKE_API_KEY=marker)
        try:
            s = surface_store()
            got = norm_exc(lambda: s.attention_counts_and_queue())
            check("capture:ok", "ok", got[0])
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        check("capture:no-title", False, "SECRET-TITLE-MARKER" in text)
        check("capture:no-body", False, "SECRET-BODY" in text)
        check("capture:no-instruction", False,
              "SECRET-INSTRUCTION-MARKER" in text)
        check("capture:argv", True, "batch-check --stdin" in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})


def order_checks():
    """刑部条件1: 回滚处理序与批量/逐条单判定三方等价。

    旧回滚先全 spawn 后处理, 后条畸形 exit 2 掩盖前条语义错;
    返工后逐条交错 spawn+共用 _process_batch_result 处理, 首错
    后条不 spawn。本档断言异常类型+文案+LAST_RUST_ERROR 三方
    一致与回滚 spawn 计数。"""
    sem = ("channel-task",
           lambda: ct._transition_case(task(state="completed"), "queued"),
           lambda v: v)
    mal = ("route-attention", lambda: {"kind": "nope"}, lambda v: v)
    ok = ("route-attention",
          lambda: {"kind": "member_name",
                   "name": ct._value_field_r("muse.1")},
          lambda v: v)

    def bad_validator(_v):
        raise ValueError("bad shape")

    badval = (ok[0], ok[1], bad_validator)
    unknown = ("goal-contract", lambda: {}, lambda v: v)

    def run_mode(specs, disabled):
        orig_run = ct.subprocess.run
        calls = []

        def counting(*a, **k):
            calls.append(a[0][1] if len(a[0]) > 1 else a[0])
            return orig_run(*a, **k)

        old = with_env(
            BATCH_RUST_CHECK="0" if disabled else None,
            ROUTE_ATTENTION_RUST_CHECK=None,
            CHANNEL_TASK_RUST_CHECK=None)
        ct.subprocess.run = counting
        try:
            got = norm_exc(lambda: ct._judge_batch(specs))
        finally:
            ct.subprocess.run = orig_run
            restore_env(old)
        return got, calls, ct.LAST_RUST_ERROR

    def sequential(specs):
        values = []
        for spec in specs:
            values.extend(ct._judge_batch([spec]))
        return values

    # (label, specs, 回滚期望 spawn 序列) —— 首错后条不 spawn
    order_cases = [
        ("sem-before-mal", [sem, mal], ["channel-task-check"]),
        ("mal-before-sem", [mal, sem], ["route-attention-check"]),
        ("ok-sem-mal", [ok, sem, mal],
         ["route-attention-check", "channel-task-check"]),
        ("badval-before-mal", [badval, mal], ["route-attention-check"]),
        ("ok-ok", [ok, ok],
         ["route-attention-check", "route-attention-check"]),
    ]
    for label, specs, expect_calls in order_cases:
        batch, batch_calls, batch_last = run_mode(specs, False)
        rollback, rollback_calls, rollback_last = run_mode(specs, True)
        check(f"order:{label}:batch-eq-rollback", batch, rollback)
        check(f"order:{label}:last-error-eq", batch_last, rollback_last)
        check(f"order:{label}:batch-spawns", ["batch-check"], batch_calls)
        check(f"order:{label}:rollback-spawns", expect_calls,
              rollback_calls)
        old = with_env(BATCH_RUST_CHECK=None,
                       ROUTE_ATTENTION_RUST_CHECK=None,
                       CHANNEL_TASK_RUST_CHECK=None)
        try:
            seq = norm_exc(lambda specs=specs: sequential(specs))
        finally:
            restore_env(old)
        check(f"order:{label}:batch-eq-sequential", batch, seq)
    # 语义错 oracle: Python 原判定同类型文案 (不自比)
    def oracle_sem():
        s = make_store(tasks={"t-1": task(state="completed")})
        s._transition_python(s._data["tasks"]["t-1"], "queued")

    batch, _, _ = run_mode([sem, mal], False)
    check("order:sem-oracle", norm_exc(oracle_sem), batch)
    # case 非对象档 (刑部复核残余条件): 非 dict 五型 + 混 ok/语义
    # 错, 两路 spawn 前同文案同 LAST 拒绝、零 spawn
    nondict_expect = ("exc", "_RustUnavailable",
                      "batch check unavailable: "
                      "malformed_case: 条目 case 须为对象", None)
    nondict_cases = []
    for i, bad_case in enumerate(([1, 2], "x", None, 123, True)):
        check_name = ("channel-task" if i % 2 == 0
                      else "route-attention")
        nondict_cases.append((
            f"nondict-{type(bad_case).__name__}",
            [(check_name, lambda bad_case=bad_case: bad_case,
              lambda v: v)]))
    nondict_spec = ("route-attention", lambda: [1, 2], lambda v: v)
    nondict_cases += [("ok-before-nondict", [ok, nondict_spec]),
                      ("sem-before-nondict", [sem, nondict_spec]),
                      ("nondict-before-sem", [nondict_spec, sem])]
    for label, specs in nondict_cases:
        batch, batch_calls, batch_last = run_mode(specs, False)
        rollback, rollback_calls, rollback_last = run_mode(specs, True)
        check(f"order:{label}:expect", nondict_expect, batch)
        check(f"order:{label}:batch-eq-rollback", batch, rollback)
        check(f"order:{label}:last-error-eq", batch_last, rollback_last)
        check(f"order:{label}:last-error",
              "malformed_case: 条目 case 须为对象", batch_last)
        check(f"order:{label}:zero-spawns", ([], []),
              (batch_calls, rollback_calls))
    # 信封/编码层档: NaN/孤代理/set/bytes 两路仅异常类型一致
    # (位置偏移/编码文案可不同, 不比文案与 LAST)
    import math as _math
    envelope_cases = [
        ("nan", {"kind": "member_name", "name": _math.nan},
         "_RustUnavailable"),
        ("lone-surrogate", {"kind": "member_name", "name": "\ud800"},
         "_RustUnavailable"),
        ("set-value", {"kind": "member_name", "name": {1, 2}},
         "TypeError"),
        ("bytes-value", {"kind": "member_name", "name": b"x"},
         "TypeError"),
    ]
    for label, bad_case, expect_type in envelope_cases:
        specs = [("route-attention",
                  lambda bad_case=bad_case: bad_case, lambda v: v)]
        batch, _, _ = run_mode(specs, False)
        rollback, _, _ = run_mode(specs, True)
        check(f"order:envelope-{label}:batch-type", expect_type,
              batch[1] if batch[0] == "exc" else batch)
        check(f"order:envelope-{label}:rollback-type", expect_type,
              rollback[1] if rollback[0] == "exc" else rollback)
    # 编程错误: 空/超限/未知 check 两路同拒、零 spawn (空不返 [])
    for label, specs in [("empty", []), ("unknown", [unknown]),
                         ("sem-before-unknown", [sem, unknown]),
                         ("oversize", [ok] * 513)]:
        batch, batch_calls, batch_last = run_mode(specs, False)
        rollback, rollback_calls, rollback_last = run_mode(specs, True)
        check(f"order:{label}:batch-eq-rollback", batch, rollback)
        check(f"order:{label}:is-unavailable", "_RustUnavailable",
              batch[1] if batch[0] == "exc" else batch)
        check(f"order:{label}:last-error-eq", batch_last, rollback_last)
        check(f"order:{label}:zero-spawns", ([], []),
              (batch_calls, rollback_calls))



def helper_missing_checks():
    """helper 缺失 x 回滚开关 (加速Rust12刑部条件1自查)。

    原 _judge_batch 在回滚判据前先经 _validate_batch_entries,
    helper 缺失时恒抛 batch_helper_missing, BATCH_RUST_CHECK=0
    应急回滚失效 (与 goal/issue 两面同类)。返工后: 回滚开逐条
    单 spawn 等价逐条单判定、编程错误本地校验同文案同 LAST
    零 spawn; 回滚未设整批 fail-closed 零 spawn。"""
    ok = ("route-attention",
          lambda: {"kind": "member_name",
                   "name": ct._value_field_r("muse.1")},
          lambda v: v)
    sem = ("channel-task",
           lambda: ct._transition_case(task(state="completed"), "queued"),
           lambda v: v)
    nondict = ("route-attention", lambda: [1, 2], lambda v: v)
    unknown = ("goal-contract", lambda: {}, lambda v: v)

    def run_mode(specs, disabled):
        orig_run = ct.subprocess.run
        calls = []

        def counting(*a, **k):
            calls.append(a[0][1] if len(a[0]) > 1 else a[0])
            return orig_run(*a, **k)

        old = with_env(
            BATCH_RUST_CHECK="0" if disabled else None,
            ROUTE_ATTENTION_RUST_CHECK=None,
            CHANNEL_TASK_RUST_CHECK=None)
        ct.subprocess.run = counting
        try:
            got = norm_exc(lambda: ct._judge_batch(specs))
        finally:
            ct.subprocess.run = orig_run
            restore_env(old)
        return got, calls, ct.LAST_RUST_ERROR

    saved = ct._batch_check
    ct._batch_check = None
    try:
        # 回滚开: 等价逐条单判定 (helper 在时回滚结果为 oracle 对照)
        for label, specs, expect_calls in [
                ("ok-ok", [ok, ok],
                 ["route-attention-check"] * 2),
                ("sem-before-ok", [sem, ok], ["channel-task-check"])]:
            got, calls, last = run_mode(specs, True)
            check(f"helper-missing:rollback:{label}:spawns",
                  expect_calls, calls)
            ct._batch_check = saved
            try:
                ref, ref_calls, ref_last = run_mode(specs, True)
            finally:
                ct._batch_check = None
            check(f"helper-missing:rollback:{label}:eq-helper-rollback",
                  ref, got)
            check(f"helper-missing:rollback:{label}:last-eq",
                  ref_last, last)
        # 回滚开编程错误: 本地校验同文案同 LAST 零 spawn
        for label, specs in [("empty", []), ("unknown", [unknown]),
                             ("nondict", [ok, nondict]),
                             ("oversize", [ok] * 513)]:
            got, calls, last = run_mode(specs, True)
            ct._batch_check = saved
            try:
                ref, _rc, ref_last = run_mode(specs, True)
            finally:
                ct._batch_check = None
            check(f"helper-missing:rollback:{label}:eq-helper-rollback",
                  ref, got)
            check(f"helper-missing:rollback:{label}:last-eq",
                  ref_last, last)
            check(f"helper-missing:rollback:{label}:zero-spawns",
                  [], calls)
        # 回滚未设: 整批 fail-closed 零 spawn
        got, calls, last = run_mode([ok, ok], False)
        check("helper-missing:norollback:type", "_RustUnavailable",
              got[1] if got[0] == "exc" else got)
        check("helper-missing:norollback:msg", True,
              "batch_helper_missing" in str(got))
        check("helper-missing:norollback:zero-spawns", [], calls)
    finally:
        ct._batch_check = saved


def main():
    binp = ct._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        print(f"SKIP matrix-batch-check: binary missing: {binp} "
              "(未接通, 硬失败)")
        return 1
    pool = POOL[::3] if QUICK else POOL
    singles = equivalence_checks(pool)
    oracle_checks()
    isolation_checks(pool, singles)
    surface_checks()
    order_checks()
    failclosed_checks()
    helper_missing_checks()
    total = len(pool)
    print(f"matrix-batch-check: pool={total} cases, "
          f"{len(fails)} mismatches"
          f"{' (quick)' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
