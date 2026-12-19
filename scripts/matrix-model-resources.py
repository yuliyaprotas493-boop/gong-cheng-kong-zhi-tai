#!/usr/bin/env python3
"""model_resources 选择核判定矩阵: Rust model-resources-check
单判定 vs Python oracle（加速Rust17-A，工部施工；MiniMax/GLM
额度 0 零调用明标降级，DeepSeek+免费池真派用例核后集成，
证据见前端证据文件）。

背景: backend/orca/model_resources.py goal_funding_allowed/
goal_bindings + option_values/find_option/confirm 判定核迁
Rust（backend/core-rust/src/model_resources.rs），薄壳只提
取事实（funding 类别/allow is-True/quota 真值、value 只送
sha256+string 布尔、category/current 相等只送布尔，env 仅
PATH）；原判定留 *_python 作 oracle/回滚
(MODEL_RESOURCES_RUST_CHECK=0 纯 Python 降级非等价明标)。
本矩阵验:
1. 等价: funding 网格（funding 类别×allow 真值形态×
   quotaProvider 真值形态）+ bindings 场景（缺键/非 dict
   source/缺 sourceId 异常/顺序）+ option_values 形状池
   （非 dict/type/options 非 list/分组/非法值/重复/孤立
   代理）+ find_option 候选池（多候选/category 与 id 集
   短路/ids 异常）+ confirm 池（真值/current/成员/嵌套
   getter）公共名 (Rust) 与 oracle 结果/异常类型/文案一致。
2. 回滚: env=0 与 oracle 一致（纯 Python 降级非等价明标）。
3. fail-closed: 二进制缺失/假二进制畸形/假 verdict 造绿
   （funding/confirm 全 true、bindings 全选、option_values
   全 values、find_option 全 index:0）单事实类别必拒且
   LAST_RUST_ERROR 非空并收敛 False/[]/None；合法输入真二
   进制不误杀（LAST 为空）。
4. capture: 子进程 env 仅 PATH；stdin 无 marker（option
   value/id/currentValue 正文、quotaProvider 正文）。
5. 畸形 stdin 直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标: 子类与基类不可区分、dict 子类 .get 副作用
只提取一次、confirm 非 str 或 str 子类自定义相等（非 JSON
域不入池；funding 自定义 __eq__ 短路另入池见 run_pool）。
"""
import copy
import itertools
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
import model_resources as mr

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


def funding_cases():
    cases = []
    fundings = ["free", "subscription", "metered", "FREE", "", None, 1,
                True, ["free"], {"f": 1}]
    allows = [True, False, 1, "yes", None, 0]
    quotas = ["prov", "", None, 0, 1, [], ["x"], {}, {"a": 1}, False]
    for f, a, q in itertools.product(fundings, allows, quotas):
        cases.append((f"funding-{f!r}-{a!r}-{q!r}",
                      {"funding": f, "quotaProvider": q}, a))
    cases.append(("funding-missing", {}, True))
    cases.append(("funding-no-quota", {"funding": "subscription"}, True))
    for bad in (None, [], "x", 1, True):
        cases.append((f"funding-src-{bad!r}", bad, True))
    return cases


def bindings_cases():
    idx = {"free1": {"funding": "free"},
           "sub1": {"funding": "subscription", "quotaProvider": "p"},
           "sub2": {"funding": "subscription"},
           "met1": {"funding": "metered", "quotaProvider": "p"},
           "bad1": None, "bad2": "x"}
    def b(sid):
        return {"sourceId": sid, "platform": "P", "model": "m",
                "minEffort": "low", "maxEffort": "high"}
    cases = []
    for allow in (True, False, 1):
        for sids in ([], ["free1"], ["sub1", "free1", "met1"],
                     ["missing"], ["sub2", "sub1"], ["free1", "free1"]):
            cases.append((f"bindings-{allow!r}-{sids}",
                          [b(s) for s in sids], idx, allow))
    cases.append(("bindings-missing-sourceid", [{"model": "m"}], idx, True))
    cases.append(("bindings-non-dict-binding", ["x"], idx, True))
    cases.append(("bindings-bad-source-none", [b("bad1")], idx, True))
    cases.append(("bindings-bad-source-str", [b("free1"), b("bad2")],
                  idx, True))
    cases.append(("bindings-index-none", [b("free1")], None, True))
    cases.append(("bindings-not-iterable", 1, idx, True))
    cases.append(("bindings-tuple", (b("free1"), b("met1")), idx, True))
    return cases


def option_values_cases():
    def opt(values, **over):
        o = {"id": "model", "category": "model", "type": "select",
             "currentValue": "a", "options": values}
        o.update(over)
        return o
    raw = [
        None, [], "x", 1, True, {},
        opt([]), opt([{"value": "a"}]), opt(["a", "b"]),
        opt([{"value": "a"}, {"value": "a"}]), opt(["a", "a"]),
        opt([{"group": "g", "options": [{"value": "a"}, {"value": "b"}]}]),
        opt([{"group": "g", "options": ["a", "a"]}]),
        opt([{"group": "g", "options": "ab"}]),
        opt([{"group": "g", "options": []}, {"value": "a"}]),
        opt([{"value": ""}]), opt([{"value": "  "}]), opt([{"value": 1}]),
        opt([{"value": None}]), opt([{}]), opt([None]), opt([1]),
        opt([{"value": "a"}, {"value": ""}, {"value": "a"}]),
        opt([{"value": " a "}]),
        opt([{"value": "\ud800x"}]), opt([{"value": "\ud800x"},
                                         {"value": "\ud800x"}]),
        opt([{"value": "\ud800x"}, {"value": "\ud801x"}]),
        opt([{"value": "a"}], type="multi"),
        opt([{"value": "a"}], type=None),
        opt([{"value": "a"}], options="ab"),
        opt([{"value": "a"}], options=None),
        {"options": [{"value": "a"}]},
        {"type": "select", "options": ({"value": "a"},)},
    ]
    return [(f"option_values-{i}", v) for i, v in enumerate(raw)]


def find_option_cases():
    def o(id, category=None, **over):
        row = {"id": id, "type": "select", "currentValue": "a",
               "options": [{"value": "a"}]}
        if category is not None:
            row["category"] = category
        row.update(over)
        return row
    cases = []
    pools = [
        [], [o("model", "model")], [o("model", "model"), o("x", "model")],
        [o("model")], [o("other")], [o("effort", "thought_level")],
        [o("reasoning_effort")], [o(""), o("model", "model")],
        [o("  "), o("model", "model")], [o(1), o("model", "model")],
        ["x", o("model", "model")], [None],
        [o("model", "other")], [o("model", "model"), o("model")],
    ]
    for i, pool in enumerate(pools):
        cases.append((f"find-model-{i}", pool, "model", {"model"}))
        cases.append((f"find-effort-{i}", pool, "thought_level",
                      {"thought_level", "reasoning_effort", "effort",
                       "thinking"}))
    cases.append(("find-not-list", {"id": "model"}, "model", {"model"}))
    cases.append(("find-none", None, "model", {"model"}))
    cases.append(("find-ids-list", [o("model")], "model", ["model"]))
    cases.append(("find-ids-dict", [o("model")], "model", {"model": 1}))
    # ids 异常短路: category 匹配不查 ids; 不匹配确查抛 TypeError
    cases.append(("find-ids-none-cat-match", [o("model", "model")],
                  "model", None))
    cases.append(("find-ids-none-cat-miss", [o("model", "other")],
                  "model", None))
    cases.append(("find-ids-none-id-nonstring", [o(1)], "model", None))
    return cases


def confirm_cases():
    def o(current, values):
        return {"id": "model", "category": "model", "type": "select",
                "currentValue": current,
                "options": [{"value": v} for v in values]}
    cases = []
    for i, (option, value) in enumerate([
            (o("a", ["a", "b"]), "a"), (o("a", ["a", "b"]), "b"),
            (o("a", ["b"]), "a"), (o("a", ["a", "a"]), "a"),
            (o("a", []), "a"), (None, "a"), ({}, "a"),
            (o(None, ["a"]), None), (o(1, ["a"]), 1),
            (o("a", ["a"]), 1), (o("\ud800x", ["\ud800x"]), "\ud800x"),
            ({"id": "model", "options": [{"value": "a"}]}, "a"),
    ]):
        cases.append((f"confirm-preset-{i}", option, value))
    return cases


def run_pool():
    pool = 0
    for label, source, allow in funding_cases():
        pool += 1
        check(label,
              outcome(mr._goal_funding_allowed_python,
                      copy.deepcopy(source), allow),
              outcome(mr.goal_funding_allowed,
                      copy.deepcopy(source), allow))
    for label, bindings, index, allow in bindings_cases():
        pool += 1
        def norm(result, rows):
            if result[0] != "ok":
                return result
            return ("ok", [rows.index(r) if r in rows else -1
                           for r in result[1]])
        rows_o, rows_r = copy.deepcopy(bindings), copy.deepcopy(bindings)
        check(label,
              norm(outcome(mr._goal_bindings_python, rows_o,
                           copy.deepcopy(index), allow),
                   list(rows_o) if isinstance(rows_o, (list, tuple))
                   else []),
              norm(outcome(mr.goal_bindings, rows_r,
                           copy.deepcopy(index), allow),
                   list(rows_r) if isinstance(rows_r, (list, tuple))
                   else []))
    for label, option in option_values_cases():
        pool += 1
        check(label,
              outcome(mr._option_values_python, copy.deepcopy(option)),
              outcome(mr.option_values, copy.deepcopy(option)))
    for label, options, category, ids in find_option_cases():
        pool += 1
        def norm_find(result, rows):
            if result[0] != "ok" or result[1] is None:
                return result
            return ("ok", rows.index(result[1]))
        rows_o, rows_r = copy.deepcopy(options), copy.deepcopy(options)
        check(label,
              norm_find(outcome(mr._find_option_python, rows_o, category,
                                copy.deepcopy(ids)),
                        rows_o if isinstance(rows_o, list) else []),
              norm_find(outcome(mr.find_option, rows_r, category,
                                copy.deepcopy(ids)),
                        rows_r if isinstance(rows_r, list) else []))
    for label, option, value in confirm_cases():
        pool += 1
        check(label,
              outcome(mr._confirm_python, None,
                      lambda _o, opt=copy.deepcopy(option): opt, value),
              outcome(mr.confirm, None,
                      lambda _o, opt=copy.deepcopy(option): opt, value))
    # confirm 经 model_option/effort_option 真 getter（含嵌套 spawn）
    pool += 2
    opts = [{"id": "model", "category": "model", "type": "select",
             "currentValue": "a", "options": [{"value": "a"}]}]
    check("confirm-model-getter",
          outcome(mr._confirm_python, copy.deepcopy(opts),
                  lambda o: mr._find_option_python(o, "model", {"model"}),
                  "a"),
          outcome(mr.confirm, copy.deepcopy(opts), mr.model_option, "a"))
    check("confirm-model-getter-miss",
          outcome(mr._confirm_python, copy.deepcopy(opts),
                  lambda o: mr._find_option_python(o, "model", {"model"}),
                  "b"),
          outcome(mr.confirm, copy.deepcopy(opts), mr.model_option, "b"))
    # funding 自定义 __eq__ 短路（刑部审加速Rust17 条件1）:
    # 比 subscription 抛错；allow=False 时 oracle 不比
    # subscription 返 False，薄壳须不抛；allow=True 两者同抛。
    # 全量/quick 均跑（不走 funding 网格抽样），pool 各 +2。
    class _EqBoom:
        def __eq__(self, other):
            if other == "subscription":
                raise RuntimeError("eq-subscription-boom")
            return False
        __hash__ = object.__hash__
    for allow in (False, True):
        pool += 1
        check(f"funding-eq-boom-allow-{allow}",
              outcome(mr._goal_funding_allowed_python,
                      {"funding": _EqBoom(), "quotaProvider": "p"}, allow),
              outcome(mr.goal_funding_allowed,
                      {"funding": _EqBoom(), "quotaProvider": "p"}, allow))
    return pool


def quick_pool():
    # 确定性子集: 每类取步长抽样 + 关键边角全保留在全量
    global funding_cases, bindings_cases, option_values_cases
    global find_option_cases, confirm_cases
    orig = (funding_cases, bindings_cases, option_values_cases,
            find_option_cases, confirm_cases)
    funding_cases = lambda: orig[0]()[::17]  # noqa: E731
    bindings_cases = lambda: orig[1]()  # noqa: E731
    option_values_cases = lambda: orig[2]()  # noqa: E731
    find_option_cases = lambda: orig[3]()  # noqa: E731
    confirm_cases = lambda: orig[4]()  # noqa: E731
    try:
        return run_pool()
    finally:
        (funding_cases, bindings_cases, option_values_cases,
         find_option_cases, confirm_cases) = orig


def fake_binary(tmp, body):
    path = Path(tmp) / "fake-core"
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def fail_closed_checks():
    saved = os.environ.get("CONSOLE_CORE_BIN")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["CONSOLE_CORE_BIN"] = str(Path(tmp) / "missing")
            check("fc-missing-funding", False,
                  mr.goal_funding_allowed({"funding": "free"}, False))
            check("fc-missing-last", True, bool(mr.LAST_RUST_ERROR))
            check("fc-missing-bindings", [],
                  mr.goal_bindings([{"sourceId": "a"}],
                                   {"a": {"funding": "free"}}, False))
            check("fc-missing-values", [],
                  mr.option_values({"options": [{"value": "a"}]}))
            check("fc-missing-find", None,
                  mr.find_option([{"id": "model", "category": "model"}],
                                 "model", {"model"}))
            check("fc-missing-confirm", False,
                  mr.confirm(None, lambda _o: {
                      "currentValue": "a",
                      "options": [{"value": "a"}]}, "a"))
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(
                tmp, "print('not json')\n")
            check("fc-malformed-funding", False,
                  mr.goal_funding_allowed({"funding": "free"}, False))
            check("fc-malformed-last", True, bool(mr.LAST_RUST_ERROR))
            # 假 verdict 全造绿: 单事实类别必拒
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,sys\n"
                "case=json.load(sys.stdin)['cases'][0]\n"
                "v={'funding':'true','confirm':'true',"
                "'bindings':'indices:0','option_values':'values',"
                "'find_option':'index:0'}[case['kind']]\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n"))
            check("fc-fake-funding", False, mr.goal_funding_allowed(
                {"funding": "metered", "quotaProvider": "p"}, True))
            check("fc-fake-funding-last", True, bool(mr.LAST_RUST_ERROR))
            check("fc-fake-bindings", [], mr.goal_bindings(
                [{"sourceId": "a"}], {"a": {"funding": "metered"}}, True))
            check("fc-fake-values", [], mr.option_values(
                {"options": [{"value": "a"}, {"value": "a"}]}))
            check("fc-fake-find", None, mr.find_option(
                [{"id": "x", "category": "other"}], "model", {"model"}))
            check("fc-fake-confirm", False, mr.confirm(
                None, lambda _o: {"currentValue": "b",
                                  "options": [{"value": "a"}]}, "a"))
            # 假 verdict 全造红: 合法输入亦必拒（不采信矛盾 verdict）
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,sys\n"
                "case=json.load(sys.stdin)['cases'][0]\n"
                "v={'funding':'false','confirm':'false',"
                "'bindings':'indices:','option_values':'empty',"
                "'find_option':'none'}[case['kind']]\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n"))
            check("fc-fake-red-funding", False, mr.goal_funding_allowed(
                {"funding": "free"}, False))
            check("fc-fake-red-last", True, bool(mr.LAST_RUST_ERROR))
    finally:
        if saved is None:
            os.environ.pop("CONSOLE_CORE_BIN", None)
        else:
            os.environ["CONSOLE_CORE_BIN"] = saved
    # 真二进制合法输入不误杀
    check("fc-real-ok", True,
          mr.goal_funding_allowed({"funding": "free"}, False))
    check("fc-real-last-empty", None, mr.LAST_RUST_ERROR)


def capture_checks():
    saved = os.environ.get("CONSOLE_CORE_BIN")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp) / "capture.json"
            os.environ["CONSOLE_CORE_BIN"] = fake_binary(tmp, (
                "import json,os,sys\n"
                f"open({str(capture)!r},'w').write(json.dumps("
                "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':'values'}]}))\n"))
            mr.option_values({"id": MARKER, "category": MARKER,
                              "type": "select", "currentValue": MARKER,
                              "options": [{"value": MARKER}]})
            doc = json.loads(capture.read_text())
            # LC_CTYPE 为假二进制 python 解释器 locale coercion
            # 自加, 非薄壳传入 (同 matrix-goal-schedule-review)
            check("capture-env-only-path", True,
                  set(doc["env"]) <= {"PATH", "LC_CTYPE"})
            check("capture-no-marker", False, MARKER in doc["stdin"])
    finally:
        if saved is None:
            os.environ.pop("CONSOLE_CORE_BIN", None)
        else:
            os.environ["CONSOLE_CORE_BIN"] = saved


def malformed_stdin_checks():
    for label, payload in (("empty", ""), ("not-json", "x"),
                           ("no-cases", "{}"),
                           ("bad-kind", '{"cases":[{"kind":"nope"}]}'),
                           ("bad-fact", '{"cases":[{"kind":"funding"}]}')):
        proc = subprocess.run([str(BIN), "model-resources-check",
                               "--stdin"], input=payload,
                              capture_output=True, text=True, timeout=10)
        check(f"malformed-{label}", 2, proc.returncode)


def rollback_checks():
    saved = os.environ.get("MODEL_RESOURCES_RUST_CHECK")
    os.environ["MODEL_RESOURCES_RUST_CHECK"] = "0"
    try:
        check("rollback-funding", True, mr.goal_funding_allowed(
            {"funding": "subscription", "quotaProvider": "p"}, True))
        check("rollback-bindings", ["a"], [b["sourceId"] for b in
              mr.goal_bindings([{"sourceId": "a"}, {"sourceId": "b"}],
                               {"a": {"funding": "free"},
                                "b": {"funding": "metered"}}, False)])
        check("rollback-values", ["a"], mr.option_values(
            {"options": [{"value": "a"}]}))
        check("rollback-find", "model", mr.find_option(
            [{"id": "model", "category": "model"}], "model",
            {"model"})["id"])
        check("rollback-confirm", True, mr.confirm(
            None, lambda _o: {"currentValue": "a",
                              "options": [{"value": "a"}]}, "a"))
    finally:
        if saved is None:
            os.environ.pop("MODEL_RESOURCES_RUST_CHECK", None)
        else:
            os.environ["MODEL_RESOURCES_RUST_CHECK"] = saved


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP model-resources matrix: binary missing {BIN} "
              "(cargo build --release first); not green")
        return 1
    probe = subprocess.run(
        [str(BIN), "model-resources-check", "--stdin"],
        input='{"cases":[{"kind":"funding","fundingKind":"free",'
              '"allowIsTrue":false,"quotaTruthy":null}]}',
        capture_output=True, text=True, timeout=10)
    if probe.returncode != 0 or '"true"' not in probe.stdout:
        print("SKIP model-resources matrix: subcommand not wired "
              f"rc={probe.returncode} out={probe.stdout[:200]} "
              f"err={probe.stderr[:200]}; not green")
        return 1
    pool = quick_pool() if QUICK else run_pool()
    fail_closed_checks()
    capture_checks()
    malformed_stdin_checks()
    rollback_checks()
    mode = "quick" if QUICK else "full"
    print(f"matrix-model-resources {mode} pool={pool} "
          f"mismatches={len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
