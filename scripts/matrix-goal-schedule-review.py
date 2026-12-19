#!/usr/bin/env python3
"""goal_schedule 注册表校验 + goal_review decision/due 判定矩阵:
Rust goal-schedule-check / goal-review-check 单判定 vs Python
oracle（加速Rust16-A，工部施工；GLM 周额度 0% 明标降级零
调用、MiniMax 429 硬停明标降级，DeepSeek 真派用例核后集成，
证据见前端证据文件）。

背景: backend/orca/goal_schedule.py _validate_registry/
_validate_row 与 backend/orca/goal_review.py decision/due
判定核迁 Rust（backend/core-rust/src/goal_schedule.rs、
goal_review.rs），薄壳只提取事实（prompt/evidence/conditions
正文不入 stdin，id 只送 sha256+hex 事实，额外键名占位，
env 仅 PATH）；原判定留 *_python 作 oracle/回滚
(GOAL_SCHEDULE_RUST_CHECK=0 / GOAL_REVIEW_RUST_CHECK=0 纯
Python 降级非等价明标)。本矩阵验:
1. 等价: schedule 注册表多形状池（version/键集/逐字段类型
   边界 bool-float 冒充 int/NaN-inf/大整数/paused 矛盾/
   repository 正则边界/重复 id/prompt 编码异常/state 不可
   哈希短路顺序/v1-v2 键集）+ review decision 池（尺寸/
   重复键/键集/枚举/evidence/conditions 组合/坏 JSON）+
   due 池（status 类别/retryAfter 比较/不可比 TypeError/
   marker 访问链异常）公共名 (Rust) 与 oracle 结果/异常
   类型/文案逐字一致。
2. 回滚: 两 env=0 与 oracle 一致（纯 Python 降级非等价明标）。
3. fail-closed: 二进制缺失/假二进制畸形/假 verdict 造绿
   （schedule 全 ok、decision 全 ok、due 全 true）单事实
   类别必拒且 LAST_RUST_ERROR 非空；合法输入真二进制不
   误杀（LAST 为空）。跨字段造绿（nextSlot>count、paused
   矛盾、重复 id）属语义级信任边界，本矩阵不宣称全拦，
   只验 duplicate/encode/unhashable 假类别 verdict 必拒。
   刑部加速Rust16 三条件返工守: 假 TypeError error-result
   三面（decision 合法 doc、due claimed、due 数值可比）必
   收敛 fail-closed、真不可比 due 仍 TypeError 逐字；
   repository/state 孤立代理与 oracle 逐字 invalid_record；
   假 duplicate 两行 id 非法（hash=None）必拒、真重复仍
   duplicate 逐字。
4. capture: 子进程 env 仅 PATH；stdin 无 marker（prompt/
   evidence/conditions 正文、额外键名与值、id 原文）。
5. 畸形 stdin 直连两子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标: 子类与基类不可区分、__other_type 占位不保真
（非 JSON 域不入池）、孤立代理经编码异常事实还原
（prompt 还原 UnicodeEncodeError，repository/state 判
invalid_record 与 oracle 逐字）。
"""
import copy
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "collector"))
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import goal_review as review
import goal_schedule as schedule

fails = []
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


def check(label, expected, got):
    if expected != got:
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def outcome(fn, *args, **kw):
    try:
        return ("ok", fn(*args, **kw))
    except Exception as e:  # noqa: BLE001 - 矩阵比对异常类别
        return ("exc", type(e).__name__, str(e))


def base_row(**over):
    row = {"id": "a" * 64, "policyDigest": "b" * 64, "prompt": "do it",
           "startAt": 1000, "intervalSeconds": 3600, "count": 3,
           "createdAt": 900.5, "enabled": True, "nextSlot": 1,
           "inFlight": None, "attempts": 0, "retryAt": 0,
           "state": "active", "skippedSlots": 0, "repository": "o/r",
           "lastProposalAt": None}
    row.update(over)
    return row


def schedule_cases():
    cases = []

    def add(label, value):
        cases.append((label, value))

    def reg(rows, version=2):
        return {"version": version, "schedules": rows}

    add("empty-v2", reg([]))
    add("empty-v1", reg([], 1))
    add("one-ok", reg([base_row()]))
    add("two-ok", reg([base_row(), base_row(id="c" * 64)]))
    v1 = base_row()
    del v1["repository"]
    add("v1-ok", reg([v1], 1))
    add("v1-with-repository", reg([base_row()], 1))
    v2 = base_row()
    del v2["repository"]
    add("v2-missing-repository", reg([v2]))
    for label, value in (
            ("reg-none", None), ("reg-list", []), ("reg-str", "x"),
            ("reg-extra-key", {"version": 2, "schedules": [], "x": 1}),
            ("reg-missing-version", {"schedules": []}),
            ("reg-missing-schedules", {"version": 2}),
            ("reg-non-str-key", {1: 2, "version": 2, "schedules": []}),
            ("version-0", reg([], 0)), ("version-3", reg([], 3)),
            ("version-bool", reg([], True)), ("version-float", reg([], 2.0)),
            ("version-str", reg([], "2")), ("version-none", reg([], None)),
            ("schedules-dict", {"version": 2, "schedules": {}}),
            ("schedules-none", {"version": 2, "schedules": None}),
            ("schedules-tuple", {"version": 2, "schedules": ()}),
            ("row-none", reg([None])), ("row-list", reg([[]])),
            ("row-str", reg(["x"]))):
        add(label, value)
    # 逐字段变体（单字段改值）
    variants = {
        "id": ["a" * 63, "a" * 65, "A" * 64, "g" * 64, "", None, 1,
               "a" * 63 + "Z"],
        "policyDigest": ["b" * 63, "B" * 64, None, 2.0],
        "prompt": ["", "   ", "a\x00b", None, 1, "x" * 65536,
                   "x" * 65537, "汉" * 21845, "汉" * 21846,
                   " \t\n ok \n"],
        "startAt": [0, -1, 1.0, True, "0", None, 10 ** 40],
        "intervalSeconds": [60, 59, 2592000, 2592001, 60.0, True, None],
        "count": [1, 100, 0, 101, 1.0, True, "3"],
        "createdAt": [0, 0.0, -0.0, -1, -0.1, True, float("nan"),
                      float("inf"), float("-inf"), "0", None, 10 ** 40],
        "enabled": [False, 0, 1, "true", None],
        "nextSlot": [0, 3, 4, -1, 1.0, True, None],
        "inFlight": [0, 2, 3, -1, 0.0, False, "0"],
        "attempts": [5, 6, -1, 1.0, True],
        "retryAt": [0.5, -1, True, float("nan"), float("inf"), None],
        "state": ["processing", "resource_waiting", "disabled",
                  "completed", "failed", "authorization_changed",
                  "authorization_expired", "bogus", "", None, 1, True],
        "skippedSlots": [10, -1, 1.0, True, 10 ** 40],
        "repository": [None, "a/b", "a-b/c_d.e-f", "0/_", "a/b.",
                       "a/b-", "-a/b", "a/.b", "a/-b", "a//b", "a/b/c",
                       "a.b/c", "a/b\n", "/b", "a/", "", "a_b/c",
                       "a/b c", 1, True, ["o/r"]],
        "lastProposalAt": [0, 1.5, -1, True, float("nan"),
                           float("inf"), "0"],
    }
    for field, values in variants.items():
        for i, value in enumerate(values):
            add(f"row-{field}-{i}", reg([base_row(**{field: value})]))
    # paused 矛盾与合法 paused
    add("paused-ok", reg([base_row(state="paused", enabled=False)]))
    add("paused-enabled", reg([base_row(state="paused", enabled=True)]))
    add("paused-inflight", reg([base_row(state="paused", enabled=False,
                                         inFlight=0)]))
    # 键集变体
    row = base_row(); row["extra"] = 1
    add("row-extra-key", reg([row]))
    row = base_row(); del row["prompt"]
    add("row-missing-prompt", reg([row]))
    row = base_row(); row[1] = 2
    add("row-non-str-key", reg([row]))
    # 重复 id（第二行合法才判重；第二行非法先报非法）
    add("dup-id", reg([base_row(), base_row()]))
    add("dup-id-second-invalid",
        reg([base_row(), base_row(count=0)]))
    add("dup-id-third", reg([base_row(), base_row(id="c" * 64),
                             base_row()]))
    # 条件异常短路顺序: prompt 编码异常 / state 不可哈希
    add("prompt-surrogate", reg([base_row(prompt="\ud800x")]))
    add("prompt-surrogate-id-bad",
        reg([base_row(id="z" * 64, prompt="\ud800x")]))
    add("prompt-surrogate-blank",
        reg([base_row(prompt=" \ud800")]))
    add("state-list", reg([base_row(state=["active"])]))
    add("state-dict", reg([base_row(state={"a": 1})]))
    add("state-set", reg([base_row(state={"active"})]))
    add("state-list-count-bad", reg([base_row(state=["active"], count=0)]))
    add("state-tuple", reg([base_row(state=("active",))]))
    add("state-tuple-list", reg([base_row(state=(["active"],))]))
    add("state-bytearray", reg([base_row(state=bytearray(b"active"))]))
    add("state-frozenset", reg([base_row(state=frozenset({"active"}))]))
    # repository/state 孤立代理: encodeError 事实判 invalid_record
    add("repo-surrogate", reg([base_row(repository="o/\ud800")]))
    add("repo-surrogate-only", reg([base_row(repository="\udfff")]))
    add("state-surrogate", reg([base_row(state="\ud800")]))
    add("state-surrogate-suffix", reg([base_row(state="active\ud800")]))
    # 短路序: prompt 编码异常在 state/repository 之前
    add("prompt-surrogate-state-surrogate",
        reg([base_row(prompt="\ud800x", state="\ud800")]))
    add("state-surrogate-count-bad",
        reg([base_row(state="\ud800", count=0)]))
    add("repo-surrogate-second-row",
        reg([base_row(), base_row(id="c" * 64,
                                  repository="o/\ud800")]))
    add("repo-surrogate-first-invalid",
        reg([base_row(count=0),
             base_row(id="c" * 64, repository="o/\ud800")]))
    # count/nextSlot/inFlight 跨字段
    add("nextslot-eq-count", reg([base_row(nextSlot=3, count=3)]))
    add("inflight-last", reg([base_row(inFlight=2, count=3)]))
    return cases


def review_cases():
    cases = []

    def add(label, output):
        cases.append((label, output))

    def doc(**over):
        row = {"decision": "approve", "evidence": "checked",
               "conditions": []}
        row.update(over)
        return json.dumps(row)

    add("approve-ok", doc())
    add("reject-ok", doc(decision="reject"))
    add("conditional-ok", doc(decision="conditional",
                              conditions=["fix x"]))
    add("conditional-multi", doc(decision="conditional",
                                 conditions=["a", "b"]))
    add("approve-conditions", doc(conditions=["x"]))
    add("reject-conditions", doc(decision="reject", conditions=["x"]))
    add("conditional-empty", doc(decision="conditional"))
    for label, output in (
            ("non-str-none", None), ("non-str-int", 1),
            ("non-str-list", []), ("empty", ""), ("blank", "  "),
            ("bad-json", "{"), ("trailing", doc() + "x"),
            ("top-list", "[]"), ("top-str", '"x"'), ("top-num", "1"),
            ("top-null", "null"),
            ("dup-key", '{"decision":"approve","decision":"reject",'
                        '"evidence":"e","conditions":[]}'),
            ("dup-nested", '{"decision":"approve","evidence":"e",'
                           '"conditions":[],"x":{"a":1,"a":2}}'),
            ("missing-evidence", '{"decision":"approve","conditions":[]}'),
            ("extra-key", doc(extra=1)),
            ("decision-bad", doc(decision="maybe")),
            ("decision-none", doc(decision=None)),
            ("decision-list", doc(decision=["approve"])),
            ("decision-case", doc(decision="Approve")),
            ("evidence-blank", doc(evidence="  ")),
            ("evidence-empty", doc(evidence="")),
            ("evidence-none", doc(evidence=None)),
            ("evidence-num", doc(evidence=1)),
            ("conditions-str", doc(conditions="x")),
            ("conditions-none", doc(conditions=None)),
            ("conditions-blank-item", doc(decision="conditional",
                                          conditions=[" "])),
            ("conditions-num-item", doc(decision="conditional",
                                        conditions=[1])),
            ("conditions-nested", doc(decision="conditional",
                                      conditions=[["x"]])),
            ("len-65536", doc(evidence="x" * (65536 - len(doc())))),
            ("len-65537", doc(evidence="x" * (65537 - len(doc())))),
            ):
        add(label, output)
    return cases


def due_cases():
    cases = []

    def add(label, task, now=1000):
        cases.append((label, task, now))

    def task(marker):
        return {"textExecution": {"autoReview": marker}}

    add("no-text-exec", {})
    add("text-exec-none", {"textExecution": None})
    add("text-exec-empty", {"textExecution": {}})
    add("marker-none", task(None))
    add("marker-empty", task({}))
    add("status-none", task({"status": None}))
    add("status-claimed", task({"status": "claimed"}))
    add("status-claimed-retry", task({"status": "claimed",
                                      "retryAfter": "x"}))
    for status in ("approved", "rejected", "reconciliation_required",
                   "invalid_review", "", 1, True, ["claimed"]):
        add(f"status-{status!r}", task({"status": status}))
    add("waiting-due-eq", task({"status": "resource_waiting",
                                "retryAfter": 1000}))
    add("waiting-not-due", task({"status": "resource_waiting",
                                 "retryAfter": 1001}))
    add("waiting-past", task({"status": "resource_waiting",
                              "retryAfter": 999.5}))
    add("waiting-no-retry", task({"status": "resource_waiting"}))
    add("waiting-retry-none", task({"status": "resource_waiting",
                                    "retryAfter": None}))
    add("waiting-retry-str", task({"status": "resource_waiting",
                                   "retryAfter": "999"}))
    add("waiting-now-str", task({"status": "resource_waiting",
                                 "retryAfter": "999"}), now="1000")
    add("waiting-nan", task({"status": "resource_waiting",
                             "retryAfter": float("nan")}))
    add("waiting-bool", task({"status": "resource_waiting",
                              "retryAfter": True}), now=1)
    add("waiting-list", task({"status": "resource_waiting",
                              "retryAfter": [1]}), now=[2])
    add("waiting-list-incomparable",
        task({"status": "resource_waiting", "retryAfter": ["a"]}),
        now=[1])
    add("task-list", [])
    add("task-none", None)
    add("text-exec-str", {"textExecution": "x"})
    add("text-exec-list", {"textExecution": [1]})
    add("marker-str", task("x"))
    add("marker-list", task([1]))
    add("marker-false", task(False))
    add("text-exec-false", {"textExecution": False})
    return cases


def fake_binary(tmp, body):
    path = Path(tmp) / f"fake-{abs(hash(body)) % 10 ** 8}.py"
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def main():
    if not BIN.is_file():
        print("SKIP goal-schedule-review matrix: console-core binary "
              f"missing at {BIN} (cargo build --release first)")
        return 1
    pool = 0
    sched = schedule_cases()
    rev = review_cases()
    dues = due_cases()
    if QUICK:
        sched = sched[::3]
        rev = rev[::2]
        dues = dues[::2]
    for label, value in sched:
        pool += 1
        check(f"schedule-{label}",
              outcome(schedule._validate_registry_python,
                      copy.deepcopy(value)),
              outcome(schedule._validate_registry,
                      copy.deepcopy(value)))
    for label, output in rev:
        pool += 1
        check(f"decision-{label}",
              outcome(review._decision_python, output),
              outcome(review.decision, output))
    for label, task, now in dues:
        pool += 1
        check(f"due-{label}",
              outcome(review._due_python, copy.deepcopy(task), now=now),
              outcome(review.due, copy.deepcopy(task), now=now))
    # 回滚 env=0 与 oracle 一致（抽样，纯 Python 降级非等价明标）
    os.environ["GOAL_SCHEDULE_RUST_CHECK"] = "0"
    os.environ["GOAL_REVIEW_RUST_CHECK"] = "0"
    try:
        for label, value in schedule_cases()[::23]:
            pool += 1
            check(f"rollback-schedule-{label}",
                  outcome(schedule._validate_registry_python,
                          copy.deepcopy(value)),
                  outcome(schedule._validate_registry,
                          copy.deepcopy(value)))
        for label, output in review_cases()[::7]:
            pool += 1
            check(f"rollback-decision-{label}",
                  outcome(review._decision_python, output),
                  outcome(review.decision, output))
        for label, task, now in due_cases()[::7]:
            pool += 1
            check(f"rollback-due-{label}",
                  outcome(review._due_python, copy.deepcopy(task),
                          now=now),
                  outcome(review.due, copy.deepcopy(task), now=now))
    finally:
        del os.environ["GOAL_SCHEDULE_RUST_CHECK"]
        del os.environ["GOAL_REVIEW_RUST_CHECK"]
    # 合法输入不误杀: 真二进制 LAST_RUST_ERROR 为空
    check("nomiskill-schedule",
          ("ok", None),
          outcome(schedule._validate_registry,
                  {"version": 2, "schedules": [base_row()]}))
    check("nomiskill-schedule-last", None, schedule.LAST_RUST_ERROR)
    check("nomiskill-decision-last", None,
          (review.decision(json.dumps(
              {"decision": "approve", "evidence": "e",
               "conditions": []})), review.LAST_RUST_ERROR)[1])
    pool += 3
    # 三条件正例 (真二进制, quick 亦跑): 孤立代理逐字、
    # 真重复 duplicate 逐字、真不可比 due TypeError 逐字
    for label, value in (
            ("cond2-repo-surrogate",
             {"version": 2,
              "schedules": [base_row(repository="o/\ud800")]}),
            ("cond2-state-surrogate",
             {"version": 2,
              "schedules": [base_row(state="\ud800")]}),
            ("cond3-true-duplicate",
             {"version": 2,
              "schedules": [base_row(), base_row()]})):
        check(label,
              outcome(schedule._validate_registry_python,
                      copy.deepcopy(value)),
              outcome(schedule._validate_registry,
                      copy.deepcopy(value)))
        pool += 1
    incomparable = {"textExecution": {"autoReview": {
        "status": "resource_waiting", "retryAfter": "999"}}}
    check("cond1-true-incomparable-due",
          outcome(review._due_python, copy.deepcopy(incomparable),
                  now=1000),
          outcome(review.due, copy.deepcopy(incomparable), now=1000))
    pool += 1
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["CONSOLE_CORE_BIN"] = str(Path(tmp) / "missing-core")
        try:
            # fail-closed: 二进制缺失
            got = outcome(schedule._validate_registry,
                          {"version": 2, "schedules": [base_row()]})
            check("missing-schedule", True,
                  got[0] == "exc" and got[1] == "ScheduleError")
            check("missing-schedule-last", True,
                  schedule.LAST_RUST_ERROR is not None)
            got = outcome(review.decision, json.dumps(
                {"decision": "approve", "evidence": "e",
                 "conditions": []}))
            check("missing-decision", True,
                  got[0] == "exc" and got[1] == "ValueError")
            check("missing-due", ("ok", False),
                  outcome(review.due, {}))
            check("missing-due-last", True,
                  review.LAST_RUST_ERROR is not None)
            pool += 5
            # 假二进制畸形输出
            for label, body in (
                    ("fake-malformed", "print('not json')\n"),
                    ("fake-rc2",
                     "import sys; print('{\\\"ok\\\":false}'); "
                     "sys.exit(2)\n"),
                    ("fake-wrong-results",
                     "print('{\\\"ok\\\":true,\\\"results\\\":[]}')\n")):
                os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
                got = outcome(schedule._validate_registry,
                              {"version": 2, "schedules": []})
                check(label, True,
                      got[0] == "exc" and got[1] == "ScheduleError")
                pool += 1
            # 假 verdict 全造绿: schedule ok / decision ok / due true
            always = (
                "import json,sys\n"
                "doc=json.load(sys.stdin); kind=doc['cases'][0]['kind']\n"
                "v={'validate_registry':'ok','decision':'ok',"
                "'due':'true'}[kind]\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, always)
            guard_sched = [
                ("guard-version", {"version": 3, "schedules": []}),
                ("guard-keys", {"version": 2, "schedules": [], "x": 1}),
                ("guard-row-count",
                 {"version": 2, "schedules": [base_row(count=0)]}),
                ("guard-row-id",
                 {"version": 2, "schedules": [base_row(id="A" * 64)]}),
                ("guard-row-prompt",
                 {"version": 2, "schedules": [base_row(prompt=" ")]}),
                ("guard-row-state",
                 {"version": 2, "schedules": [base_row(state="bogus")]}),
                ("guard-row-repo",
                 {"version": 2, "schedules": [base_row(repository="a//b")]}),
                ("guard-row-encode",
                 {"version": 2,
                  "schedules": [base_row(prompt="\ud800x")]}),
                ("guard-row-unhashable",
                 {"version": 2, "schedules": [base_row(state=["a"])]}),
                ("guard-row-enabled",
                 {"version": 2, "schedules": [base_row(enabled=1)]}),
            ]
            for label, value in guard_sched:
                got = outcome(schedule._validate_registry,
                              copy.deepcopy(value))
                check(label, True,
                      got[0] == "exc" and got[1] == "ScheduleError"
                      and bool(schedule.LAST_RUST_ERROR))
                pool += 1
            for label, output in (
                    ("guard-decision-blank",
                     json.dumps({"decision": "approve", "evidence": " ",
                                 "conditions": []})),
                    ("guard-decision-conditions",
                     json.dumps({"decision": "approve", "evidence": "e",
                                 "conditions": ["x"]})),
                    ("guard-decision-size", "x" * 65537),
                    ("guard-decision-dup",
                     '{"decision":"approve","decision":"reject",'
                     '"evidence":"e","conditions":[]}')):
                got = outcome(review.decision, output)
                check(label, True,
                      got[0] == "exc" and got[1] == "ValueError"
                      and bool(review.LAST_RUST_ERROR))
                pool += 1
            for label, task, now in (
                    ("guard-due-status",
                     {"textExecution": {"autoReview":
                                        {"status": "approved"}}}, 1000),
                    ("guard-due-numeric",
                     {"textExecution": {"autoReview": {
                         "status": "resource_waiting",
                         "retryAfter": 2000}}}, 1000)):
                check(label, ("ok", False),
                      outcome(review.due, task, now=now))
                check(f"{label}-last", True, bool(review.LAST_RUST_ERROR))
                pool += 1
            # 假类别 verdict 必拒: duplicate/encode/unhashable 无事实
            for label, verdict in (
                    ("fake-duplicate", "duplicate"),
                    ("fake-encode", "prompt_encode_error"),
                    ("fake-unhashable", "state_unhashable:list"),
                    ("fake-unknown", "whatever")):
                body = ("import json; print(json.dumps({'ok':True,"
                        "'results':[{'status':'ok','value':"
                        f"{verdict!r}" + "}]}))\n")
                os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
                got = outcome(schedule._validate_registry,
                              {"version": 2, "schedules": [base_row()]})
                check(label, True,
                      got[0] == "exc" and got[1] == "ScheduleError"
                      and bool(schedule.LAST_RUST_ERROR))
                pool += 1
            # 条件3: 假 duplicate 两行 id 非法 (hash=None) 必拒;
            # 同 id 但行单事实非法 (count=0) 亦必拒
            dup_body = ("import json; print(json.dumps({'ok':True,"
                        "'results':[{'status':'ok',"
                        "'value':'duplicate'}]}))\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, dup_body)
            for label, value in (
                    ("fake-duplicate-id-invalid",
                     {"version": 2, "schedules": [
                         base_row(id="z" * 64),
                         base_row(id="z" * 64)]}),
                    ("fake-duplicate-row-invalid",
                     {"version": 2, "schedules": [
                         base_row(count=0), base_row(count=0)]})):
                got = outcome(schedule._validate_registry,
                              copy.deepcopy(value))
                check(label,
                      ("exc", "ScheduleError",
                       "schedule registry validation unavailable"),
                      got)
                check(f"{label}-last", True,
                      bool(schedule.LAST_RUST_ERROR))
                pool += 1
            # 条件3 顺手: 假 encode/unhashable 此前行非法必拒
            for label, verdict, value in (
                    ("fake-encode-prev-invalid",
                     "prompt_encode_error",
                     {"version": 2, "schedules": [
                         base_row(count=0),
                         base_row(id="c" * 64, prompt="\ud800x")]}),
                    ("fake-unhashable-prev-invalid",
                     "state_unhashable:list",
                     {"version": 2, "schedules": [
                         base_row(count=0),
                         base_row(id="c" * 64, state=["a"])]}),
                    ("fake-unhashable-type-mismatch",
                     "state_unhashable:dict",
                     {"version": 2, "schedules": [
                         base_row(state=["a"])]})):
                body = ("import json; print(json.dumps({'ok':True,"
                        "'results':[{'status':'ok','value':"
                        f"{verdict!r}" + "}]}))\n")
                os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
                got = outcome(schedule._validate_registry,
                              copy.deepcopy(value))
                check(label,
                      ("exc", "ScheduleError",
                       "schedule registry validation unavailable"),
                      got)
                check(f"{label}-last", True,
                      bool(schedule.LAST_RUST_ERROR))
                pool += 1
            # 条件1: 假 TypeError error-result 三面必收敛
            te_body = ("import json; print(json.dumps({'ok':True,"
                       "'results':[{'status':'error',"
                       "'errorType':'TypeError',"
                       "'error':'fake boom'}]}))\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, te_body)
            got = outcome(review.decision, json.dumps(
                {"decision": "approve", "evidence": "e",
                 "conditions": []}))
            check("fake-typeerror-decision",
                  ("exc", "ValueError",
                   "review validation unavailable"), got)
            check("fake-typeerror-decision-last", True,
                  bool(review.LAST_RUST_ERROR))
            pool += 1
            for label, task, now in (
                    ("fake-typeerror-due-claimed",
                     {"textExecution": {"autoReview":
                                        {"status": "claimed"}}},
                     1000),
                    ("fake-typeerror-due-numeric",
                     {"textExecution": {"autoReview": {
                         "status": "resource_waiting",
                         "retryAfter": 999}}}, 1000),
                    ("fake-typeerror-due-other",
                     {"textExecution": {"autoReview":
                                        {"status": "approved"}}},
                     1000)):
                check(label, ("ok", False),
                      outcome(review.due, task, now=now))
                check(f"{label}-last", True,
                      bool(review.LAST_RUST_ERROR))
                pool += 1
            # capture: env 仅 PATH, stdin 无正文/marker/id 原文
            capture = Path(tmp) / "capture.jsonl"
            body = (
                "import json,os,subprocess,sys\n"
                f"real={str(BIN)!r}; cap={str(capture)!r}\n"
                "data=sys.stdin.read()\n"
                "cmd='goal-schedule-check' if 'validate_registry' in data "
                "else 'goal-review-check'\n"
                "open(cap,'a').write(json.dumps("
                "{'env':dict(os.environ),'stdin':data})+'\\n')\n"
                "p=subprocess.run([real,cmd,'--stdin'],input=data,"
                "capture_output=True,text=True)\n"
                "sys.stdout.write(p.stdout); sys.exit(p.returncode)\n")
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, body)
            row = base_row(prompt=MARKER + " prompt body")
            row["extraKey"] = MARKER
            reg = {"version": 2, "schedules": [row], MARKER: 1}
            # 额外键使注册表非法, 但 capture 仍须无 marker
            check("capture-schedule-result",
                  outcome(schedule._validate_registry_python,
                          copy.deepcopy(reg)),
                  outcome(schedule._validate_registry,
                          copy.deepcopy(reg)))
            out = json.dumps({"decision": "conditional",
                              "evidence": MARKER + " evidence",
                              "conditions": [MARKER + " condition"]})
            check("capture-decision-result",
                  outcome(review._decision_python, out),
                  outcome(review.decision, out))
            task = {"textExecution": {"autoReview": {"status": "claimed",
                                                     "extra": MARKER},
                                      "extra": MARKER},
                    "extra": MARKER}
            check("capture-due-result", ("ok", True),
                  outcome(review.due, task, now=1000))
            pool += 3
            rows = [json.loads(x)
                    for x in capture.read_text().splitlines()]
            check("capture-spawns", True, len(rows) >= 3)
            check("capture-env-only-path", True,
                  all(set(r["env"]) <= {"PATH", "LC_CTYPE"} for r in rows))
            check("capture-no-marker", True,
                  all(MARKER not in r["stdin"] for r in rows))
            check("capture-no-id-raw", True,
                  all("a" * 64 not in r["stdin"] for r in rows))
            pool += 4
        finally:
            del os.environ["CONSOLE_CORE_BIN"]
    # 畸形 stdin 直连 exit 2
    for cmd in ("goal-schedule-check", "goal-review-check"):
        for label, payload in (
                ("stdin-not-json", "nope"),
                ("stdin-cases-not-array", '{"cases":{}}'),
                ("stdin-unknown-kind", '{"cases":[{"kind":"x"}]}'),
                ("stdin-missing-fact",
                 '{"cases":[{"kind":"validate_registry"}]}'
                 if cmd == "goal-schedule-check"
                 else '{"cases":[{"kind":"decision"}]}')):
            proc = subprocess.run([str(BIN), cmd, "--stdin"],
                                  input=payload, capture_output=True,
                                  text=True)
            check(f"{cmd}-{label}", 2, proc.returncode)
            pool += 1
    print(f"goal-schedule-review matrix pool={pool} "
          f"mismatches={len(fails)}{' (quick)' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
