#!/usr/bin/env python3
"""goal/issue 批量判定矩阵: batch-check 新两类 vs 单条 vs oracle
（加速Rust12，工部施工；GLM 周额度 0% 明标降级零调用）。

背景: 加速Rust11 batch-check 只支持 channel-task/route-attention,
goal_contract 五件与 issue_event 非密钥四件仍逐判定 spawn。本批
扩 batch-check 支持 goal-contract/issue-event 两类 check (判定源
与单条子命令共用 Rust check_case, 不引入第二套逻辑, 单条保留
回滚/oracle), Python 两面各加 judge_batch 批量入口 (信封逻辑
共用 backend/batch_check.py, 不复制三份), 真实面接通:
issue_event.verify 的 linear status+content 两件、goal_web
linear content/status/comment 三件、goal_contract.step_context
多依赖 accepted 合批。本矩阵验:
1. 等价: case 池 (goal 五件 + issue 四件多形状, 事实由生产
   薄壳工厂生成) 批量结果与逐条单条子命令结果逐字相等 (含
   逆序/随机子批/四核混批抽样), 抽样另与 Python oracle
   (*_python 原判定, 不自比) 及逐条公共名单判定三方一致。
2. 隔离: 语义错条/结构畸形条 (未知 kind/缺字段/未知 check/
   条目非对象/case 非对象) 混批位置轮换, 他条结果不变;
   畸形条逐条 malformed 只拒绝该条, 与单条 exit 2 收敛等价。
3. 信封: 空批/超 512/非数组/非 JSON 整体 exit 2; Python 侧
   空批/超限/未知 kind spawn 前拒绝零 spawn; 假二进制信封/
   等长/逐条形状篡改整批 fail-closed 不部分采信 (bool 件
   False、validate/raise 件抛 unavailable, 不返回半结果),
   假 ok 造绿经逐 kind validator/shape 护栏拦, 非法 UTF-8/
   超时/二进制缺失 fail-closed。
4. 处理序: 语义错/畸形/encode 错/validator 失败各位置组合,
   批量 vs BATCH_RUST_CHECK=0 回滚 (逐条交错 spawn+立即处理,
   首错后条不 spawn) vs 逐条公共名单判定三方异常类型文案与
   LAST_RUST_ERROR 一致; *_RUST_CHECK=0 纯 Python 回滚等价
   oracle (非等价降级明标, 本档只核与 oracle 一致)。
5. 真实面 spawn 计数 (wrapper 假二进制记 argv 转发真二进制):
   verify linear 两件 batch=1 (回滚 2 单 spawn), judge_batch
   linear 三件 batch=1, step_context 三依赖 accepted batch=1
   (回滚 3), 结果与逐条单判定一致; capture 核 env 仅 PATH、
   stdin 无 secret/signature/policy 额外字段 (policy 只取
   既有两字段)。
6. helper 缺失 (加速Rust12刑部条件1返工): _batch_check=None x
   BATCH_RUST_CHECK=0 两面逐条单 spawn 与逐条单判定一致;
   helper 缺失未设回滚整批 fail-closed 零 spawn 不造绿。
--quick 确定性子集; CI 在 cargo build 后跑 --quick; 二进制
缺失/未接通 SKIP 明标非零退出, 不造绿。
明标序差: 全部 case 先建后 spawn (后条 encode 错按序收敛
不提前抛出), step_context 全部依赖先查后判 (后条查找先于
前条 root/accepted 检查, 拒绝方向同为抛错); unavailable
文案与单条前缀可不同, 矩阵比异常类型与收敛方向。
"""
import copy, hashlib, hmac, json, os, random, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "channels"))
sys.path.insert(0, str(ROOT / "backend" / "orca"))
sys.path.insert(0, str(ROOT / "backend"))
import goal_contract as gc
import issue_event as ie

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


def with_env(**kw):
    old = {}
    for k, v in kw.items():
        old[k] = os.environ.get(k)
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


CLEAN_ENV = dict(BATCH_RUST_CHECK=None, GOAL_CONTRACT_RUST_CHECK=None,
                 ISSUE_EVENT_RUST_CHECK=None, CONSOLE_CORE_BIN=None)

# ---- fixtures ----
def contract(**kw):
    c = {"requestId": "req-1", "authorizationRef": "auth-1",
         "originalInput": "do it", "objective": "obj",
         "boundaries": "none", "acceptance": "done",
         "expiresAt": 4102444800, "maxDispatches": 10,
         "retryDelaySec": 60,
         "steps": [{"key": "s1", "seat": "muse.1", "action": "plan",
                    "instruction": "plan it", "effort": "max",
                    "dependsOn": []}]}
    c.update(kw)
    return c


def accepted_task(result="out", **kw):
    digest = hashlib.sha256(result.encode()).hexdigest()
    t = {"state": "completed", "result": result,
         "textExecution": {"status": "accepted",
                           "outputDigest": digest,
                           "review": {"approved": True,
                                      "outputDigest": digest}}}
    t.update(kw)
    return t


def repair_task(manual=False, **kw):
    digest = hashlib.sha256(b"out").hexdigest()
    review = {"approved": False, "outputDigest": digest}
    if manual:
        review.update(method="operator", reviewer="op",
                      evidence="checked")
    else:
        review.update(modelEvidence={"decision": "reject",
                                     "invocation": "inv-1"})
    t = {"state": "paused", "revision": 3, "goalStep": {"key": "s1"},
         "textAttemptHistory": [],
         "textExecution": {"status": "review_rejected",
                           "repairRevision": 3,
                           "outputDigest": digest, "review": review,
                           "autoReview": {"status": "recorded",
                                          "invocation": "inv-1"}}}
    t.update(kw)
    return t


PERMITS = lambda seat, action: (seat, action) == ("muse.1", "plan")

LINEAR_EV = {"type": "Issue", "action": "update",
             "updatedFrom": {"title": "old", "stateId": "s1"},
             "data": {"title": "new", "description": "d",
                      "state": {"id": "s2", "name": "Doing",
                                "type": "started"}}}
COMMENT_EV = {"type": "Comment", "action": "create",
              "data": {"userId": "User-1"}}
COMMENT_POLICY = {"acceptIssueComments": True,
                  "issueCommenterIds": ["user-1", "other"]}
GITHUB_EV = {"action": "edited",
             "issue": {"title": "new", "body": "b2"},
             "changes": {"title": {"from": "old"},
                         "body": {"from": "b1"}}}

# ---- case 池: (label, check, case) 经生产薄壳工厂生成 ----
POOL = []


def add_goal(label, call):
    _mode, factory, _py = gc._batch_spec(call)
    POOL.append((label, "goal-contract", factory()))


def add_issue(label, call):
    _mode, _shape, factory, _py = ie._batch_spec(call)
    POOL.append((label, "issue-event", factory()))


add_goal("validate:ok", ("validate", contract(), PERMITS))
add_goal("validate:bad-fields", ("validate", {}, PERMITS))
add_goal("validate:bad-step", ("validate", contract(steps=[]), PERMITS))
add_goal("validate:no-permit",
         ("validate", contract(), lambda s, a: False))
add_goal("validate:allow-sub",
         ("validate", contract(allowSubscription=True), PERMITS))
add_goal("validate:allow-sub-bad",
         ("validate", contract(allowSubscription="yes"), PERMITS))
for v in (True, False, 1, "yes", None):
    add_goal(f"allows:{v!r}",
             ("allows_subscription", {"allowSubscription": v}))
add_goal("allows:missing", ("allows_subscription", {}))
add_goal("allows:non-dict", ("allows_subscription", [1]))
add_goal("accepted:true", ("accepted", accepted_task()))
add_goal("accepted:false-state",
         ("accepted", accepted_task(state="queued")))
add_goal("accepted:bad-digest",
         ("accepted", accepted_task(result="tampered")))
add_goal("accepted:missing-state", ("accepted", {}))
add_goal("accepted:non-dict", ("accepted", None))
for limit in (1, 3, 0, 4, "3", True):
    add_goal(f"repair:{limit!r}", ("repair_due", repair_task(), limit))
    add_goal(f"manual:{limit!r}",
             ("manual_repair_due", repair_task(manual=True), limit))
add_goal("repair:not-paused",
         ("repair_due", repair_task(state="queued"), 3))
add_goal("manual:model-evidence",
         ("manual_repair_due", repair_task(), 3))

add_issue("content:changed", ("linear_update_changes_content", LINEAR_EV))
add_issue("content:same", ("linear_update_changes_content",
                           {"updatedFrom": {"title": "x"},
                            "data": {"title": "x"}}))
add_issue("content:non-dict", ("linear_update_changes_content", None))
add_issue("content:no-updated", ("linear_update_changes_content",
                                 {"data": {"title": "x"}}))
add_issue("status:changed", ("linear_issue_status_change", LINEAR_EV))
add_issue("status:same", ("linear_issue_status_change",
                          {"updatedFrom": {"stateId": "s2"},
                           "data": {"state": {"id": "s2", "name": "Doing"}}}))
add_issue("status:invalid", ("linear_issue_status_change",
                             {"updatedFrom": {"stateId": "s1"},
                              "data": {"state": {"id": "s2",
                                                 "name": "  "}}}))
add_issue("status:none", ("linear_issue_status_change", {}))
add_issue("comment:allowed",
          ("linear_comment_author_allowed", COMMENT_POLICY, COMMENT_EV))
add_issue("comment:denied",
          ("linear_comment_author_allowed",
           {"acceptIssueComments": True, "issueCommenterIds": ["x"]},
           COMMENT_EV))
add_issue("comment:policy-non-dict",
          ("linear_comment_author_allowed", [], COMMENT_EV))
add_issue("comment:off",
          ("linear_comment_author_allowed",
           {"acceptIssueComments": False}, COMMENT_EV))
add_issue("github:both", ("github_issue_update_changes", GITHUB_EV))
add_issue("github:title-only", ("github_issue_update_changes",
                                {"action": "edited",
                                 "issue": {"title": "new"},
                                 "changes": {"title": {"from": "old"}}}))
add_issue("github:opened", ("github_issue_update_changes",
                            {"action": "opened"}))
add_issue("github:invalid", ("github_issue_update_changes",
                             {"action": "edited", "issue": {},
                              "changes": {"labels": {"from": "x"}}}))
add_issue("github:pr", ("github_issue_update_changes",
                        {"action": "edited",
                         "issue": {"title": "n", "pull_request": {}},
                         "changes": {"title": {"from": "o"}}}))

MALFORMED = [
    ("goal-unknown-kind", "goal-contract", {"kind": "nope"}),
    ("goal-missing-field", "goal-contract", {"kind": "accepted"}),
    ("goal-kind-non-str", "goal-contract", {"kind": 1}),
    ("issue-unknown-kind", "issue-event", {"kind": "nope"}),
    ("issue-missing-field", "issue-event",
     {"kind": "linear_issue_status_change"}),
    ("issue-missing-kind", "issue-event", {}),
]

SINGLE_CMD = {"goal-contract": "goal-contract-check",
              "issue-event": "issue-event-check",
              "route-attention": "route-attention-check",
              "channel-task": "channel-task-check"}


def binp():
    return gc._console_core_bin()


def run_single(check_name, case):
    return subprocess.run(
        [str(binp()), SINGLE_CMD[check_name], "--stdin"],
        input=json.dumps({"cases": [case]}, ensure_ascii=False),
        capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ.get("PATH", "")})


def run_batch_raw(entries):
    return subprocess.run(
        [str(binp()), "batch-check", "--stdin"],
        input=json.dumps({"cases": entries}, ensure_ascii=False),
        capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ.get("PATH", "")})


def equivalence_checks(pool):
    singles = []
    for label, check_name, case in pool:
        proc = run_single(check_name, case)
        doc = json.loads(proc.stdout)
        check(f"single-rc:{label}", (0, True),
              (proc.returncode, doc.get("ok")))
        singles.append(doc["results"][0])
    proc = run_batch_raw([{"check": c, "case": case}
                          for _, c, case in pool])
    doc = json.loads(proc.stdout)
    check("batch-rc", (0, True, len(pool)),
          (proc.returncode, doc.get("ok"), len(doc.get("results", []))))
    for (label, _, _), single, batch in zip(pool, singles,
                                           doc["results"]):
        check(f"batch-eq-single:{label}", single, batch)
    rev = list(reversed(pool))
    proc = run_batch_raw([{"check": c, "case": case}
                          for _, c, case in rev])
    doc = json.loads(proc.stdout)
    for (label, _, _), single, batch in zip(rev, reversed(singles),
                                           doc["results"]):
        check(f"batch-rev:{label}", single, batch)
    rng = random.Random(20261219)
    for trial in range(10 if QUICK else 40):
        idx = [rng.randrange(len(pool))
               for _ in range(rng.randrange(1, 9))]
        proc = run_batch_raw([{"check": pool[i][1], "case": pool[i][2]}
                              for i in idx])
        doc = json.loads(proc.stdout)
        check(f"batch-rand{trial}:len", len(idx),
              len(doc.get("results", [])))
        for i, batch in zip(idx, doc["results"]):
            check(f"batch-rand{trial}:{pool[i][0]}", singles[i], batch)
    # 四核混批抽样: goal + issue + route-attention + channel-task
    mixed = [
        {"check": "goal-contract", "case": pool[0][2]},
        {"check": "issue-event",
         "case": [c for l, _n, c in pool if l == "status:changed"][0]},
        {"check": "route-attention",
         "case": {"kind": "attention_counts", "containerError": None,
                  "items": []}},
        {"check": "goal-contract",
         "case": [c for l, _n, c in pool if l == "accepted:true"][0]},
        {"check": "issue-event",
         "case": [c for l, _n, c in pool if l == "github:both"][0]},
    ]
    proc = run_batch_raw(mixed)
    doc = json.loads(proc.stdout)
    check("batch-mixed4:rc", (0, 5),
          (proc.returncode, len(doc.get("results", []))))
    for entry, batch in zip(mixed, doc["results"]):
        single = json.loads(run_single(
            entry["check"], entry["case"]).stdout)["results"][0]
        check(f"batch-mixed4:{entry['check']}", single, batch)
    return singles


def oracle_checks():
    """抽样三方: judge_batch vs 逐条公共名 vs Python oracle。"""
    goal_calls = [
        [("validate", contract(), PERMITS),
         ("allows_subscription", {"allowSubscription": True}),
         ("accepted", accepted_task())],
        [("repair_due", repair_task(), 3),
         ("manual_repair_due", repair_task(manual=True), 3),
         ("accepted", accepted_task(state="queued"))],
        [("validate", {}, PERMITS)],
        [("accepted", {})],
    ]
    issue_calls = [
        [("linear_issue_status_change", LINEAR_EV),
         ("linear_update_changes_content", LINEAR_EV),
         ("linear_comment_author_allowed", COMMENT_POLICY, COMMENT_EV)],
        [("github_issue_update_changes", GITHUB_EV),
         ("linear_update_changes_content", None)],
        [("linear_issue_status_change",
          {"updatedFrom": {"stateId": "s1"},
           "data": {"state": {"id": "s2", "name": " "}}})],
        [("linear_comment_author_allowed", [], COMMENT_EV)],
    ]

    def goal_single(call):
        kind, args = call[0], call[1:]
        if kind == "validate":
            gc.validate(args[0], args[1])
            return True
        return getattr(gc, kind)(*args)

    def goal_oracle(call):
        kind, args = call[0], call[1:]
        if kind == "validate":
            gc._validate_python(args[0], args[1])
            return True
        return getattr(gc, f"_{kind}_python")(*args)

    def issue_single(call):
        return getattr(ie, call[0])(*call[1:])

    def issue_oracle(call):
        return getattr(ie, f"_{call[0]}_python")(*call[1:])

    for i, calls in enumerate(goal_calls):
        old = with_env(**CLEAN_ENV)
        try:
            batch = norm_exc(lambda: gc.judge_batch(
                copy.deepcopy(calls)))
            seq = norm_exc(lambda: [goal_single(copy.deepcopy(c))
                                    for c in calls])
        finally:
            restore_env(old)
        oracle = norm_exc(lambda: [goal_oracle(copy.deepcopy(c))
                                   for c in calls])
        check(f"oracle:goal{i}:batch-eq-seq", seq, batch)
        check(f"oracle:goal{i}:batch-eq-oracle", oracle, batch)
    for i, calls in enumerate(issue_calls):
        old = with_env(**CLEAN_ENV)
        try:
            batch = norm_exc(lambda: ie.judge_batch(
                copy.deepcopy(calls)))
            seq = norm_exc(lambda: [issue_single(copy.deepcopy(c))
                                    for c in calls])
        finally:
            restore_env(old)
        oracle = norm_exc(lambda: [issue_oracle(copy.deepcopy(c))
                                   for c in calls])
        check(f"oracle:issue{i}:batch-eq-seq", seq, batch)
        check(f"oracle:issue{i}:batch-eq-oracle", oracle, batch)
    # 纯 Python 回滚与 oracle 一致 (非等价降级明标)
    old = with_env(GOAL_CONTRACT_RUST_CHECK="0",
                   ISSUE_EVENT_RUST_CHECK="0", BATCH_RUST_CHECK=None,
                   CONSOLE_CORE_BIN="/nonexistent/console-core")
    try:
        check("oracle:goal-python-rollback",
              [True, True, True],
              gc.judge_batch(copy.deepcopy(goal_calls[0])))
        check("oracle:issue-python-rollback",
              norm_exc(lambda: [issue_oracle(copy.deepcopy(c))
                                for c in issue_calls[0]]),
              norm_exc(lambda: ie.judge_batch(
                  copy.deepcopy(issue_calls[0]))))
    finally:
        restore_env(old)


def isolation_checks(pool, singles):
    ok_goal = pool[0]
    ok_issue = [p for p in pool if p[0] == "content:changed"][0]
    ok_single = {p[0]: s for p, s in zip(pool, singles)}
    for label, check_name, case in MALFORMED:
        for pos in range(3):
            entries = [{"check": ok_goal[1], "case": ok_goal[2]},
                       {"check": ok_issue[1], "case": ok_issue[2]}]
            entries.insert(pos, {"check": check_name, "case": case})
            proc = run_batch_raw(entries)
            doc = json.loads(proc.stdout)
            check(f"isol:{label}:{pos}:rc", 0, proc.returncode)
            results = doc["results"]
            check(f"isol:{label}:{pos}:malformed", "malformed",
                  results[pos].get("status"))
            others = [r for j, r in enumerate(results) if j != pos]
            check(f"isol:{label}:{pos}:others",
                  [ok_single[ok_goal[0]], ok_single[ok_issue[0]]],
                  others)
        # 单条同 case 为 exit 2 (收敛等价方向)
        proc = run_single(check_name, case)
        check(f"isol:{label}:single-exit2", 2, proc.returncode)
    # 条目级畸形: 非对象 / 未知 check / case 非对象 / check 缺失
    entries = ["junk",
               {"check": "bogus-check", "case": {}},
               {"check": "goal-contract", "case": "x"},
               {"case": {}},
               {"check": ok_goal[1], "case": ok_goal[2]}]
    proc = run_batch_raw(entries)
    doc = json.loads(proc.stdout)
    check("isol:entry:rc", 0, proc.returncode)
    check("isol:entry:statuses",
          ["malformed"] * 4 + ["ok"],
          [r.get("status") for r in doc["results"]])
    check("isol:entry:ok-unchanged", ok_single[ok_goal[0]],
          doc["results"][4])


def envelope_checks():
    for label, payload in [
            ("empty", {"cases": []}),
            ("non-array", {"cases": "x"}),
            ("missing", {}),
            ("oversize", {"cases": [{"check": "goal-contract",
                                     "case": {"kind": "accepted",
                                              "task": {"__dict": []}}}
                                    ] * 513})]:
        proc = subprocess.run(
            [str(binp()), "batch-check", "--stdin"],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=30, env={"PATH": os.environ.get("PATH", "")})
        check(f"envelope:{label}:exit2", 2, proc.returncode)
    proc = subprocess.run(
        [str(binp()), "batch-check", "--stdin"], input="not json",
        capture_output=True, text=True, timeout=30,
        env={"PATH": os.environ.get("PATH", "")})
    check("envelope:non-json:exit2", 2, proc.returncode)
    # 上限内 512 条成立
    entry = {"check": "issue-event",
             "case": {"kind": "linear_update_changes_content",
                      "event": {"__dict": []}}}
    proc = run_batch_raw([entry] * 512)
    doc = json.loads(proc.stdout)
    check("envelope:512-ok", (0, 512),
          (proc.returncode, len(doc.get("results", []))))
    # Python 编程错误 spawn 前拒绝零 spawn (wrapper 计数)
    with tempfile.TemporaryDirectory() as td:
        wrapper, log = make_wrapper(td)
        old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                       BATCH_RUST_CHECK=None,
                       GOAL_CONTRACT_RUST_CHECK=None,
                       ISSUE_EVENT_RUST_CHECK=None)
        try:
            for label, fn in [
                    ("goal-empty", lambda: gc.judge_batch([])),
                    ("goal-oversize",
                     lambda: gc.judge_batch(
                         [("accepted", {})] * 513)),
                    ("goal-unknown",
                     lambda: gc.judge_batch([("nope", {})])),
                    ("goal-arity",
                     lambda: gc.judge_batch([("accepted", {}, {})])),
                    ("issue-empty", lambda: ie.judge_batch([])),
                    ("issue-unknown",
                     lambda: ie.judge_batch([("verify", {})]))]:
                got = norm_exc(fn)
                check(f"envelope:{label}:value-error", "ValueError",
                      got[1] if got[0] == "exc" else got)
        finally:
            restore_env(old)
        check("envelope:zero-spawns", False, log.exists()
              and bool(log.read_text().strip()))


def make_wrapper(td):
    """记 argv 后转发真二进制的 wrapper (spawn 计数证据)。"""
    log = Path(td) / "spawns.log"
    wrapper = Path(td) / "wrapper-bin"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> {log}\n"
        f"exec {binp()} \"$@\"\n")
    wrapper.chmod(0o755)
    return wrapper, log


def order_checks():
    """处理序: 批量 vs 回滚 vs 逐条公共名三方一致 + 回滚 spawn 数。"""
    cyclic = {}
    cyclic["self"] = cyclic
    goal_cases = [
        ("bool-validate-sem-bool",
         [("allows_subscription", {"allowSubscription": True}),
          ("validate", {}, PERMITS),
          ("accepted", accepted_task())]),
        ("validate-sem-first",
         [("validate", {}, PERMITS),
          ("allows_subscription", {})]),
        ("bool-sem-keyerror",
         [("accepted", {}), ("validate", contract(), PERMITS)]),
        ("bool-ok-bool-sem",
         [("accepted", accepted_task()), ("accepted", {})]),
        ("encode-bool-then-ok",
         [("accepted", cyclic),
          ("allows_subscription", {"allowSubscription": True})]),
        ("ok-then-encode-bool",
         [("allows_subscription", {"allowSubscription": True}),
          ("accepted", cyclic)]),
        ("all-ok",
         [("validate", contract(), PERMITS),
          ("accepted", accepted_task()),
          ("repair_due", repair_task(), 3)]),
    ]
    issue_cases = [
        ("content-status-sem-comment",
         [("linear_update_changes_content", LINEAR_EV),
          ("linear_issue_status_change",
           {"updatedFrom": {"stateId": "s1"},
            "data": {"state": {"id": "s2", "name": " "}}}),
          ("linear_comment_author_allowed", COMMENT_POLICY,
           COMMENT_EV)]),
        ("status-sem-first",
         [("linear_issue_status_change",
           {"updatedFrom": {"stateId": "s1"},
            "data": {"state": {"id": "s2", "name": " "}}}),
          ("linear_update_changes_content", LINEAR_EV)]),
        ("comment-attr-sem",
         [("linear_comment_author_allowed", [], COMMENT_EV),
          ("linear_update_changes_content", LINEAR_EV)]),
        ("github-sem-then-content",
         [("github_issue_update_changes",
           {"action": "edited", "issue": {},
            "changes": {"labels": {"from": "x"}}}),
          ("linear_update_changes_content", LINEAR_EV)]),
        ("all-ok",
         [("linear_issue_status_change", LINEAR_EV),
          ("linear_update_changes_content", LINEAR_EV),
          ("github_issue_update_changes", GITHUB_EV)]),
    ]

    def run_goal(calls, rollback):
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK="0" if rollback else None,
                           GOAL_CONTRACT_RUST_CHECK=None)
            try:
                got = norm_exc(lambda: gc.judge_batch(
                    copy.deepcopy(calls)))
                last = gc.LAST_RUST_ERROR
            finally:
                restore_env(old)
            spawns = (log.read_text().splitlines()
                      if log.exists() else [])
            return got, last, spawns

    def run_issue(calls, rollback):
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK="0" if rollback else None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                got = norm_exc(lambda: ie.judge_batch(
                    copy.deepcopy(calls)))
                last = ie.LAST_RUST_ERROR
            finally:
                restore_env(old)
            spawns = (log.read_text().splitlines()
                      if log.exists() else [])
            return got, last, spawns

    for label, calls in goal_cases:
        batch, batch_last, batch_spawns = run_goal(calls, False)
        rollback, rollback_last, rollback_spawns = run_goal(calls, True)
        check(f"order:goal:{label}:batch-eq-rollback", rollback, batch)
        check(f"order:goal:{label}:last-eq", rollback_last, batch_last)
        check(f"order:goal:{label}:batch-spawns",
              ["batch-check --stdin"], batch_spawns)
        check(f"order:goal:{label}:rollback-single-cmd", True,
              all(s == "goal-contract-check --stdin"
                  for s in rollback_spawns))
        expect_rb = {"bool-validate-sem-bool": 2,
                     "validate-sem-first": 1, "bool-sem-keyerror": 1,
                     "bool-ok-bool-sem": 2, "encode-bool-then-ok": 1,
                     "ok-then-encode-bool": 1, "all-ok": 3}[label]
        check(f"order:goal:{label}:rollback-spawn-count",
              expect_rb, len(rollback_spawns))
    for label, calls in issue_cases:
        batch, batch_last, batch_spawns = run_issue(calls, False)
        rollback, rollback_last, rollback_spawns = run_issue(calls, True)
        check(f"order:issue:{label}:batch-eq-rollback", rollback, batch)
        check(f"order:issue:{label}:last-eq", rollback_last, batch_last)
        check(f"order:issue:{label}:batch-spawns",
              ["batch-check --stdin"], batch_spawns)
        check(f"order:issue:{label}:rollback-single-cmd", True,
              all(s == "issue-event-check --stdin"
                  for s in rollback_spawns))
        expect_rb = {"content-status-sem-comment": 2,
                     "status-sem-first": 1, "comment-attr-sem": 1,
                     "github-sem-then-content": 1,
                     "all-ok": 3}[label]
        check(f"order:issue:{label}:rollback-spawn-count",
              expect_rb, len(rollback_spawns))


def failclosed_checks():
    """假二进制: 信封/形状篡改整批 fail-closed, 假 ok validator 拦。"""
    def fake_script(doc):
        return "#!/bin/sh\necho '" + json.dumps(doc) + "'\n"

    ok_bool = {"status": "ok", "value": True}
    fakes = {
        "short-results": {"ok": True, "results": [ok_bool]},
        "long-results": {"ok": True, "results": [ok_bool] * 3},
        "missing-value": {"ok": True,
                          "results": [{"status": "ok"}, ok_bool]},
        "bad-status": {"ok": True, "results": [
            {"status": "green", "value": True}, ok_bool]},
        "bad-error-type": {"ok": True, "results": [
            {"status": "error", "errorType": "Nope", "error": "x"},
            ok_bool]},
        "malformed-no-error": {"ok": True, "results": [
            {"status": "malformed"}, ok_bool]},
        "not-ok": {"ok": False, "results": [ok_bool, ok_bool]},
        # 假 ok 造绿: validate value=false / bool value=1 /
        # status 形状坏 / github 顺序坏 / content value=1
        "validate-false": {"ok": True, "results": [
            {"status": "ok", "value": False}, ok_bool]},
        "bool-int": {"ok": True, "results": [
            {"status": "ok", "value": 1}, ok_bool]},
        "status-shape": {"ok": True, "results": [
            ok_bool, {"status": "ok", "value": {"id": "s2"}}]},
        "github-order": {"ok": True, "results": [
            ok_bool,
            {"status": "ok", "value": ["body", "title"]}]},
        "second-malformed": {"ok": True, "results": [
            ok_bool, {"status": "malformed", "error": "x"}]},
    }
    goal_pair = [("allows_subscription", {"allowSubscription": True}),
                 ("validate", contract(), PERMITS)]
    goal_bools = [("allows_subscription", {"allowSubscription": True}),
                  ("accepted", accepted_task())]
    issue_pair = [("linear_update_changes_content", LINEAR_EV),
                  ("linear_issue_status_change", LINEAR_EV)]
    issue_bools = [("linear_update_changes_content", LINEAR_EV),
                   ("linear_comment_author_allowed", COMMENT_POLICY,
                    COMMENT_EV)]
    with tempfile.TemporaryDirectory() as td:
        for name, doc in fakes.items():
            fake = Path(td) / name
            fake.write_text(fake_script(doc))
            fake.chmod(0o755)
            old = with_env(CONSOLE_CORE_BIN=str(fake),
                           BATCH_RUST_CHECK=None,
                           GOAL_CONTRACT_RUST_CHECK=None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                # 信封篡改档: 整批 unavailable 不部分采信
                # (pair 抛、bools 全 False); 假 ok/逐条 malformed
                # 档: 逐 kind validator/shape 拦该条按模式收敛,
                # 他条合法 ok 采信 (同逐条单判定), 期望逐档列明。
                envelope_fakes = {"short-results", "long-results",
                                  "missing-value", "bad-status",
                                  "bad-error-type",
                                  "malformed-no-error", "not-ok"}
                fake_ok_expect = {
                    # name: (goal_pair, issue_pair, bools)
                    "validate-false": ([False, True], "throws",
                                       [False, True]),
                    "bool-int": ([False, True], "throws",
                                 [False, True]),
                    "status-shape": ("throws", "throws",
                                     [True, False]),
                    "github-order": ("throws", "throws",
                                     [True, False]),
                    "second-malformed": ("throws", "throws",
                                         [True, False]),
                }
                if name in envelope_fakes:
                    expect = ("throws", "throws", [False, False])
                else:
                    expect = fake_ok_expect[name]
                for label, fn, exp in [
                        ("goal-pair", lambda: gc.judge_batch(
                            copy.deepcopy(goal_pair)), expect[0]),
                        ("issue-pair", lambda: ie.judge_batch(
                            copy.deepcopy(issue_pair)), expect[1])]:
                    got = norm_exc(fn)
                    if exp == "throws":
                        check(f"fake:{name}:{label}:throws",
                              "ValueError",
                              got[1] if got[0] == "exc" else got)
                        check(f"fake:{name}:{label}:unavailable",
                              True, got[0] == "exc"
                              and "unavailable" in got[2])
                    else:
                        check(f"fake:{name}:{label}", ("ok", exp), got)
                check(f"fake:{name}:goal-bools", expect[2],
                      gc.judge_batch(copy.deepcopy(goal_bools)))
                check(f"fake:{name}:issue-bools", expect[2],
                      ie.judge_batch(copy.deepcopy(issue_bools)))
                if name == "validate-false":
                    # validate 位假 ok false 必须抛, 不放行
                    got = norm_exc(lambda: gc.judge_batch(
                        [("validate", contract(), PERMITS),
                         ("allows_subscription", {})]))
                    check("fake:validate-false:validate-pos",
                          "ValueError",
                          got[1] if got[0] == "exc" else got)
            finally:
                restore_env(old)
        # 非法 UTF-8 / 超时 / 二进制缺失
        fake = Path(td) / "bad-utf8"
        fake.write_bytes(b"#!/bin/sh\nprintf '\\377\\376'\n")
        fake.chmod(0o755)
        slow = Path(td) / "slow"
        slow.write_text("#!/bin/sh\nsleep 3\n")
        slow.chmod(0o755)
        for name, path in [("bad-utf8", fake), ("slow", slow),
                           ("missing", Path(td) / "nope")]:
            if QUICK and name == "slow":
                continue
            old = with_env(CONSOLE_CORE_BIN=str(path),
                           BATCH_RUST_CHECK=None,
                           GOAL_CONTRACT_RUST_CHECK=None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                got = norm_exc(lambda: gc.judge_batch(
                    copy.deepcopy(goal_pair)))
                check(f"fake:{name}:goal-throws", "ValueError",
                      got[1] if got[0] == "exc" else got)
                check(f"fake:{name}:issue-bools", [False, False],
                      ie.judge_batch(copy.deepcopy(issue_bools)))
            finally:
                restore_env(old)


def capture_checks():
    """capture: env 仅 PATH、stdin 无 secret/policy 额外字段。"""
    with tempfile.TemporaryDirectory() as td:
        capture = Path(td) / "capture.txt"
        fake = Path(td) / "capture-bin"
        ok3 = json.dumps({"ok": True, "results": [
            {"status": "ok", "value": {"previousId": "s1", "id": "s2",
                                       "name": "Doing",
                                       "type": "started"}},
            {"status": "ok", "value": True},
            {"status": "ok", "value": True}]})
        fake.write_text(
            "#!/bin/sh\n"
            f"{{ echo \"argv:$*\"; env; cat; }} > {capture}\n"
            f"echo '{ok3}'\n")
        fake.chmod(0o755)
        marker = "s3cr3t-marker-batch-goal-issue"
        policy = dict(COMMENT_POLICY, extraSecretField=marker,
                      repository="org/repo")
        old = with_env(CONSOLE_CORE_BIN=str(fake),
                       BATCH_RUST_CHECK=None,
                       ISSUE_EVENT_RUST_CHECK=None,
                       CONSOLE_EVENT_SECRET=marker,
                       LINEAR_EVENT_SECRET=marker)
        try:
            got = ie.judge_batch([
                ("linear_issue_status_change", LINEAR_EV),
                ("linear_update_changes_content", LINEAR_EV),
                ("linear_comment_author_allowed", policy, COMMENT_EV)])
            check("capture:issue-ok", True, got[1] is True)
        finally:
            restore_env(old)
        text = capture.read_text()
        check("capture:no-secret", False, marker in text)
        check("capture:argv", True, "batch-check --stdin" in text)
        check("capture:policy-two-fields", True,
              "acceptIssueComments" in text
              and "extraSecretField" not in text
              and "repository" not in text)
        env_keys = [ln.split("=", 1)[0] for ln in text.splitlines()
                    if "=" in ln and not ln.startswith(("argv:", "{"))]
        check("capture:env-minimal", True,
              set(env_keys) <= {"PATH", "PWD", "SHLVL", "_"})


def surface_checks():
    """真实面 spawn 计数: verify 两件 / linear 三件 / step_context。"""
    # 1) issue_event.verify linear status+content 两件合批
    policy = {"source": "linear", "organization": "org-1",
              "eventKind": "issue", "acceptNewIssues": True,
              "acceptIssueUpdates": True,
              "acceptIssueStatusUpdates": True}
    event = dict(LINEAR_EV, webhookTimestamp=int(time.time() * 1000),
                 organizationId="org-1",
                 data=dict(LINEAR_EV["data"], id="issue-1",
                           title="new", identifier="TEAM-1"))
    raw = json.dumps(event).encode()
    key_material = "surface-" + "fixture"  # 测试夹具, 非真密钥
    signature = hmac.new(key_material.encode(), raw,
                         hashlib.sha256).hexdigest()
    for rollback, expect in [(False, ["batch-check --stdin"]),
                             (True, ["issue-event-check --stdin"] * 2)]:
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK="0" if rollback else None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                out = ie.verify(policy, raw, secret=key_material,
                                signature=signature)
                check(f"surface:verify:rollback={rollback}:ok",
                      raw.decode(), out)
            finally:
                restore_env(old)
            spawns = (log.read_text().splitlines()
                      if log.exists() else [])
            check(f"surface:verify:rollback={rollback}:spawns",
                  expect, spawns)
    # 2) linear 三件 (goal_web 同组合) 合批一次 spawn
    with tempfile.TemporaryDirectory() as td:
        wrapper, log = make_wrapper(td)
        old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                       BATCH_RUST_CHECK=None,
                       ISSUE_EVENT_RUST_CHECK=None)
        try:
            values = ie.judge_batch([
                ("linear_update_changes_content", LINEAR_EV),
                ("linear_issue_status_change", LINEAR_EV),
                ("linear_comment_author_allowed", COMMENT_POLICY,
                 COMMENT_EV)])
            check("surface:linear3:values",
                  [True, {"previousId": "s1", "id": "s2",
                          "name": "Doing", "type": "started"}, True],
                  values)
        finally:
            restore_env(old)
        spawns = log.read_text().splitlines() if log.exists() else []
        check("surface:linear3:spawns", ["batch-check --stdin"], spawns)
    # 3) goal_contract.step_context 三依赖 accepted 合批
    steps = [{"key": f"d{i}", "seat": "muse.1", "action": "plan",
              "instruction": f"dep {i}", "effort": "max",
              "dependsOn": []} for i in range(3)]
    steps.append({"key": "main", "seat": "muse.1", "action": "plan",
                  "instruction": "main", "effort": "max",
                  "dependsOn": ["d0", "d1", "d2"]})
    goal_contract_doc = contract(steps=steps, maxDispatches=10)
    instructions = "brief"
    root = {"id": "root-1", "channel_id": "ch-1",
            "goalContract": {
                "version": 1, "contract": goal_contract_doc,
                "digest": gc.digest(goal_contract_doc),
                "channelBriefDigest": gc.digest(instructions),
                "stepIds": {"d0": "t0", "d1": "t1", "d2": "t2",
                            "main": "t3"}}}
    tasks = {"root-1": root}
    for i in range(3):
        dep = accepted_task(result=f"out-{i}")
        dep.update(id=f"t{i}", root="root-1", parent="root-1",
                   owner="muse.1", instruction=f"dep {i}")
        tasks[f"t{i}"] = dep
    main_task = {"id": "t3", "root": "root-1", "parent": "root-1",
                 "owner": "muse.1", "instruction": "main",
                 "goalStep": {"key": "main", "goalVersion": 1,
                              "action": "plan", "effort": "max",
                              "dependencyIds": ["t0", "t1", "t2"]}}

    class FakeStore:
        def _task_ref(self, tid):
            return tasks[tid]

        def _channel_ref(self, cid):
            return {"instructions": instructions}

    for rollback, expect in [(False, ["batch-check --stdin"]),
                             (True, ["goal-contract-check --stdin"] * 3)]:
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK="0" if rollback else None,
                           GOAL_CONTRACT_RUST_CHECK=None)
            try:
                _root, _goal, ctx = gc.step_context(
                    FakeStore(), main_task)
                check(f"surface:stepctx:rollback={rollback}:deps",
                      ["t0", "t1", "t2"],
                      [d["taskId"] for d in ctx["dependencies"]])
            finally:
                restore_env(old)
            spawns = (log.read_text().splitlines()
                      if log.exists() else [])
            check(f"surface:stepctx:rollback={rollback}:spawns",
                  expect, spawns)
    # 依赖未 accepted: 合批后仍按序抛 dependency not accepted
    tasks["t1"] = dict(tasks["t1"], state="queued")
    old = with_env(**CLEAN_ENV)
    try:
        got = norm_exc(lambda: gc.step_context(FakeStore(), main_task))
        check("surface:stepctx:not-accepted",
              ("exc", "ValueError", "dependency not accepted: t1",
               None), got)
    finally:
        restore_env(old)



def helper_missing_checks():
    """刑部条件1: helper 缺失时 BATCH_RUST_CHECK=0 回滚仍等价。

    模拟部署缺/损 backend/batch_check.py (_batch_check=None):
    回滚开关开 -> goal/issue 两面逐条单 spawn, 结果与逐条公共
    名单判定一致 (bool 件不恒 False、validate 不恒抛); 回滚
    未设 -> 整批 fail-closed (bool False / validate 与 raise 件
    抛 unavailable), 零 spawn 不造绿。"""
    goal_calls = [("allows_subscription", {"allowSubscription": True}),
                  ("allows_subscription", {"allowSubscription": False}),
                  ("validate", contract(), PERMITS),
                  ("accepted", accepted_task())]
    issue_calls = [("linear_update_changes_content", LINEAR_EV),
                   ("linear_issue_status_change", LINEAR_EV),
                   ("linear_comment_author_allowed", COMMENT_POLICY,
                    COMMENT_EV),
                   ("github_issue_update_changes", GITHUB_EV)]
    saved = (gc._batch_check, ie._batch_check)
    gc._batch_check = None
    ie._batch_check = None
    try:
        # 回滚开: 逐条单 spawn 等价逐条单判定
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK="0",
                           GOAL_CONTRACT_RUST_CHECK=None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                goal_got = norm_exc(lambda: gc.judge_batch(goal_calls))
                issue_got = norm_exc(lambda: ie.judge_batch(issue_calls))
                # 语义错在前: 首错抛出、后条不 spawn
                sem_got = norm_exc(lambda: gc.judge_batch(
                    [("validate", {}, PERMITS),
                     ("allows_subscription",
                      {"allowSubscription": True})]))
            finally:
                restore_env(old)
            spawns = (log.read_text().splitlines()
                      if log.exists() else [])
            check("helper-missing:rollback:goal-spawns",
                  ["goal-contract-check --stdin"] * 4, spawns[:4])
            check("helper-missing:rollback:issue-spawns",
                  ["issue-event-check --stdin"] * 4, spawns[4:8])
            check("helper-missing:rollback:sem-spawn-stops",
                  ["goal-contract-check --stdin"], spawns[8:])
        old = with_env(**CLEAN_ENV)
        try:
            goal_seq = norm_exc(lambda: [
                gc.allows_subscription({"allowSubscription": True}),
                gc.allows_subscription({"allowSubscription": False}),
                gc.validate(contract(), PERMITS) or True,
                gc.accepted(accepted_task())])
            issue_seq = norm_exc(lambda: [
                ie.linear_update_changes_content(LINEAR_EV),
                ie.linear_issue_status_change(LINEAR_EV),
                ie.linear_comment_author_allowed(COMMENT_POLICY,
                                                 COMMENT_EV),
                ie.github_issue_update_changes(GITHUB_EV)])
            sem_seq = norm_exc(lambda: gc.validate({}, PERMITS))
        finally:
            restore_env(old)
        check("helper-missing:rollback:goal-eq-seq", goal_seq, goal_got)
        check("helper-missing:rollback:goal-values",
              ("ok", [True, False, True, True]), goal_got)
        check("helper-missing:rollback:issue-eq-seq",
              issue_seq, issue_got)
        check("helper-missing:rollback:sem-eq-seq", sem_seq, sem_got)
        # 回滚未设: 整批 fail-closed, 零 spawn
        with tempfile.TemporaryDirectory() as td:
            wrapper, log = make_wrapper(td)
            old = with_env(CONSOLE_CORE_BIN=str(wrapper),
                           BATCH_RUST_CHECK=None,
                           GOAL_CONTRACT_RUST_CHECK=None,
                           ISSUE_EVENT_RUST_CHECK=None)
            try:
                check("helper-missing:norollback:goal-bools",
                      [False, False],
                      gc.judge_batch(goal_calls[:2]))
                goal_raise = norm_exc(
                    lambda: gc.judge_batch([goal_calls[2]]))
                check("helper-missing:norollback:issue-bool",
                      [False], ie.judge_batch([issue_calls[0]]))
                issue_raise = norm_exc(
                    lambda: ie.judge_batch([issue_calls[1]]))
            finally:
                restore_env(old)
            check("helper-missing:norollback:goal-raise-type",
                  "ValueError",
                  goal_raise[1] if goal_raise[0] == "exc" else goal_raise)
            check("helper-missing:norollback:goal-raise-msg", True,
                  "batch_helper_missing" in str(goal_raise))
            check("helper-missing:norollback:issue-raise-type",
                  "ValueError",
                  issue_raise[1]
                  if issue_raise[0] == "exc" else issue_raise)
            check("helper-missing:norollback:issue-raise-msg", True,
                  "batch_helper_missing" in str(issue_raise))
            check("helper-missing:norollback:zero-spawns", False,
                  log.exists())
    finally:
        gc._batch_check, ie._batch_check = saved


def main():
    if not binp().is_file() or not os.access(binp(), os.X_OK):
        print(f"SKIP matrix-batch-goal-issue: binary missing: {binp()} "
              "(未接通, 硬失败)")
        return 1
    # 未接通探针: batch-check 须认 goal-contract/issue-event
    proc = run_batch_raw([
        {"check": "goal-contract", "case": POOL[0][2]},
        {"check": "issue-event",
         "case": [c for l, _n, c in POOL if l == "content:changed"][0]}])
    try:
        doc = json.loads(proc.stdout)
        wired = (proc.returncode == 0 and doc.get("ok") is True
                 and all(r.get("status") == "ok"
                         for r in doc.get("results", [])))
    except Exception:
        wired = False
    if not wired:
        print("SKIP matrix-batch-goal-issue: batch-check 未接通 "
              "goal-contract/issue-event (硬失败)")
        return 1
    if QUICK:
        required = {"validate:ok", "accepted:true", "content:changed",
                    "status:changed", "github:both"}
        pool = [p for i, p in enumerate(POOL)
                if i % 2 == 0 or p[0] in required]
    else:
        pool = POOL
    singles = equivalence_checks(pool)
    oracle_checks()
    isolation_checks(pool, singles)
    envelope_checks()
    order_checks()
    failclosed_checks()
    capture_checks()
    surface_checks()
    helper_missing_checks()
    print(f"matrix-batch-goal-issue: pool={len(pool)} cases, "
          f"{len(fails)} mismatches{' (quick)' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
