#!/usr/bin/env python3
"""bot_continuity 健康排序/末路保护判定矩阵：Rust
bot-continuity-check 单判定 vs Python oracle（加速Rust22，
工部施工待刑部独立审；MiniMax/GLM 额度0零调用明标降级，
DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/bot_continuity.py prefer_healthy failed
谓词+稳定排序（source 空/health 异常/completed is False/
type(at) 恰 int/float bool 不算/0<=checked-at<300）与
protect 末路保护（逐行 configured/recent 首个违规/zip
strict 长度不一致）迁 Rust
（backend/core-rust/src/bot_continuity.rs），薄壳只提取事实
保 oracle 访问/短路顺序（seat/binding/source/health/
department 原文、路径、密钥不入 stdin 只送布尔/数值编码，
env 仅 PATH）；原判定留 prefer_healthy_python/
protect_python 作 oracle/回滚（BOT_CONTINUITY_RUST_CHECK=0
纯 Python 降级非等价明标）。本矩阵验：
1. 等价：health 文件夹具网格+checked 变体公共名
   prefer_healthy Rust 路径 vs oracle 顺序逐项恒等；
   protect 行夹具网格公共名 vs oracle 结果/异常类型+文案
   逐字相等；事实 case 直连 Rust vs 本文件独立 oracle 复算。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假 verdict 全事实 expected
   严格比对必拒且 LAST_RUST_ERROR 非空，两函数抛
   ValueError rust-unavailable 不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin/bogus kind/事实不一致直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标：int 超 i128 饱和/checked 非 bool/int/float
数值类型/before-after 非 list 可迭代物不入等价池，极端
护栏拒绝收敛 fail-closed。
"""
import itertools
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import bot_continuity as bc

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"
SEAT = "bing.1"


def check(label, expected, got, count_pool=True):
    global pool
    if count_pool:
        pool += 1
    if expected != got or type(expected) is not type(got):
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def pick(items, quick_n):
    return items[:quick_n] if QUICK else items


# ---- 独立 oracle（按原 Python 判定语义复算，不调用薄壳 expected）----
def oracle_verdict(case):
    def dec(e):
        return {"int": lambda: int(e["v"]), "float": lambda: float(e["v"]),
                "bool": lambda: e["v"]}.get(e["t"], lambda: None)()

    def canon(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

    if case["kind"] == "prefer_healthy":
        checked = dec(case["checked"])
        failed = []
        for row in case["bindings"]:
            failed.append(bool(
                row["sourceTruthy"] and row["healthOk"]
                and row["completedIsFalse"]
                and row["atKindIsInt"] is not None
                and checked is not None
                and 0 <= checked - dec(row["at"]) < 300))
        order = sorted(range(len(failed)), key=lambda i: (failed[i], i))
        return canon({"failed": failed, "order": order})
    violation = None
    for i, row in enumerate(case["rows"]):
        if row["configuredOld"] and row["configuredNew"] is False:
            violation = {"row": i, "field": "configured"}
            break
        if row["recentOld"] and row["recentNew"] is False:
            violation = {"row": i, "field": "recent"}
            break
    return canon({"violation": violation,
                  "lengthMismatch": violation is None
                  and case["beforeLen"] != case["afterLen"]})


def direct(cases):
    return subprocess.run([str(BIN), "bot-continuity-check", "--stdin"],
                          input=json.dumps({"cases": cases}),
                          capture_output=True, text=True,
                          env={"PATH": os.environ.get("PATH", "")}, timeout=30)


def outcome(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - 比对异常类型与文案
        return (type(exc).__name__, str(exc))
    return ("ok", None)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP bot-continuity matrix: binary missing {BIN}")
        return 1
    cases = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # 1a. prefer_healthy 夹具网格：health 内容 × checked
        health_vals = [
            None,  # 缺文件
            "not-json{",
            "[]", '"x"', "1", "null", "true",
            "{}",
            '{"completed":true}', '{"completed":1}',
            '{"completed":0}', '{"completed":null}',
            '{"completed":"false"}',
            '{"completed":false}',
            '{"completed":false,"at":true}',
            '{"completed":false,"at":"900"}',
            '{"completed":false,"at":null}',
            '{"completed":false,"at":[]}',
            '{"completed":false,"at":900}',
            '{"completed":false,"at":700}',
            '{"completed":false,"at":701}',
            '{"completed":false,"at":1000}',
            '{"completed":false,"at":1001}',
            '{"completed":false,"at":999.5}',
            '{"completed":false,"at":700.0}',
            '{"completed":false,"at":-5}',
            '{"completed":false,"at":0}',
            '{"completed":false,"at":1000000000000000000000000000000}',
        ]
        checked_vals = [1000.0, 1000, True, "now", None,
                        float("inf"), float("nan"), 10 ** 30, 0, -1.5]
        scenarios = []
        for hv in health_vals:
            scenarios.append(([hv], 1000.0))
        for cv in checked_vals:
            scenarios.append((['{"completed":false,"at":900}'], cv))
            scenarios.append((['{"completed":false,"at":900.5}'], cv))
        # 多 binding 顺序/稳定性与 source 空/缺失/假值
        scenarios += [
            (['{"completed":false,"at":900}', None,
              '{"completed":false,"at":950}', '{"completed":true}'], 1000.0),
            (['{"completed":false,"at":900}',
              '{"completed":false,"at":900}',
              '{"completed":false,"at":900}'], 1000.0),
            ([None, None, None], 1000.0),
            ([], 1000.0),
        ]
        for si, (contents, checked) in enumerate(pick(scenarios, 24)):
            bindings, index = [], {}
            for i, content in enumerate(contents):
                binding = {"sourceId": f"s{i}", "platform": MARKER,
                           "model": MARKER}
                source = {"platform": MARKER, "models": {}}
                bindings.append(binding)
                index[f"s{i}"] = source
                if content is not None:
                    path = bc.evidence(root, SEAT, binding, source)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content)
            if si % 7 == 3 and bindings:
                index[bindings[0]["sourceId"]] = None
            if si % 11 == 5 and bindings:
                index[bindings[-1]["sourceId"]] = {}
            now = lambda c=checked: c  # noqa: E731
            expected = bc.prefer_healthy_python(root, SEAT, bindings,
                                                index, now)
            got = bc.prefer_healthy(root, SEAT, bindings, index, now)
            check(f"prefer[{si}] checked={checked!r}",
                  [id(b) for b in expected], [id(b) for b in got])
            cases.append(bc._prefer_case(root, SEAT, bindings, index,
                                         checked))
        # 1b. protect 夹具网格
        vals = [[], ["bing.1"], None, 0, "x", {}]
        protect_fixtures = []
        for conf_old, conf_new in itertools.product(pick(vals, 4),
                                                    pick(vals, 4)):
            protect_fixtures.append((
                [{"department": "兵部", "configured": conf_old,
                  "recent": ["bing.1"]}],
                [{"department": "兵部", "configured": conf_new,
                  "recent": ["bing.1"]}]))
            protect_fixtures.append((
                [{"department": "兵部", "configured": ["bing.1"],
                  "recent": conf_old}],
                [{"department": "兵部", "configured": ["bing.1"],
                  "recent": conf_new}]))
        row = lambda dept="兵部", conf=None, rec=None: {  # noqa: E731
            "department": dept,
            "configured": ["bing.1"] if conf is None else conf,
            "recent": ["bing.1"] if rec is None else rec}
        protect_fixtures += [
            ([], []),
            ([row()], []),
            ([], [row()]),
            ([row(), row("工部")], [row()]),
            ([row()], [row(), row("工部")]),
            # 违规优先于长度不一致
            ([row(), row("工部")], [row(conf=[])]),
            ([row(), row("工部", rec=[])], [row(), row("工部")]),
            ([row(), row("工部")],
             [row(), row("工部", conf=[], rec=[])]),
            # department 缺失/非 str 在违规点
            ([{"configured": ["bing.1"], "recent": []}],
             [{"configured": [], "recent": []}]),
            ([row(dept=7)], [row(conf=[])]),
            # 键访问短路：old 空不取 new、configured 违规不取 recent
            ([row(conf=[])], [{"department": "兵部"}]),
            ([{"department": "兵部", "configured": ["bing.1"]}],
             [{"department": "兵部", "configured": []}]),
            ([{"department": "兵部", "recent": []}],
             [{"department": "兵部", "configured": [], "recent": []}]),
            ([row()], [{"department": "兵部", "recent": []}]),
            ([{"department": "兵部", "configured": [],
               "recent": ["bing.1"]}],
             [{"department": "兵部", "configured": []}]),
        ]
        for i, (before, after) in enumerate(pick(protect_fixtures, 30)):
            expected = outcome(lambda b=before, a=after:
                               bc.protect_python(b, a))
            got = outcome(lambda b=before, a=after: bc.protect(b, a))
            check(f"protect[{i}]", expected, got)
            try:
                case, _dept = bc._protect_case(list(before), list(after))
            except Exception:  # noqa: BLE001 - 提取期异常已在 outcome 比对
                continue
            cases.append(case)
        # 1c. 事实 case 直连 Rust vs 独立 oracle（分批 spawn）
        step = 64
        for j in range(0, len(cases), step):
            batch = cases[j:j + step]
            proc = direct(batch)
            check(f"direct rc batch{j}", 0, proc.returncode,
                  count_pool=False)
            doc = json.loads(proc.stdout)
            for k, case in enumerate(batch):
                check(f"direct[{j + k}]", oracle_verdict(case),
                      doc["results"][k]["value"])
        # 2. 回滚 env=0
        os.environ["BOT_CONTINUITY_RUST_CHECK"] = "0"
        try:
            binding = {"sourceId": "s0", "platform": MARKER}
            source = {"platform": MARKER}
            path = bc.evidence(root, SEAT, binding, source)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"completed":false,"at":900}')
            check("rollback prefer", [id(binding)],
                  [id(b) for b in bc.prefer_healthy(
                      root, SEAT, [binding], {"s0": source},
                      lambda: 1000.0)])
            check("rollback protect",
                  outcome(lambda: bc.protect_python([row()], [row(conf=[])])),
                  outcome(lambda: bc.protect([row()], [row(conf=[])])))
        finally:
            del os.environ["BOT_CONTINUITY_RUST_CHECK"]
        # 3. fail-closed：缺二进制 / 假 verdict
        good_binding = {"sourceId": "s0", "platform": MARKER}
        good_index = {"s0": {"platform": MARKER}}
        with tempfile.TemporaryDirectory() as td2:
            os.environ["CONSOLE_CORE_BIN"] = str(Path(td2) / "nope")
            try:
                got = outcome(lambda: bc.prefer_healthy(
                    root, SEAT, [good_binding], good_index,
                    lambda: 1000.0))
                check("missing-bin prefer raises", True,
                      got[0] == "ValueError"
                      and "bot_continuity_rust_unavailable" in got[1])
                check("missing-bin LAST_RUST_ERROR", True,
                      bool(bc.LAST_RUST_ERROR))
                got = outcome(lambda: bc.protect([row()], [row()]))
                check("missing-bin protect raises", True,
                      got[0] == "ValueError"
                      and "bot_continuity_rust_unavailable" in got[1])
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
            # 假 verdict：prefer 全健康原序 / protect 无违规，必被护栏拒
            fake = Path(td2) / "fake-core"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json,sys\n"
                "case=json.loads(sys.stdin.read())['cases'][0]\n"
                "if case['kind']=='prefer_healthy':\n"
                "    v=json.dumps({'failed':[False]*len(case['bindings']),"
                "'order':list(range(len(case['bindings'])))},"
                "separators=(',',':'))\n"
                "else:\n"
                "    v=json.dumps({'violation':None,"
                "'lengthMismatch':False},separators=(',',':'))\n"
                "print(json.dumps({'ok':True,'results':"
                "[{'status':'ok','value':v}]}))\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            os.environ["CONSOLE_CORE_BIN"] = str(fake)
            try:
                got = outcome(lambda: bc.prefer_healthy(
                    root, SEAT, [good_binding], good_index,
                    lambda: 1000.0))
                check("fake-verdict prefer raises", True,
                      got[0] == "ValueError"
                      and "bot_continuity_rust_unavailable" in got[1])
                got = outcome(lambda: bc.protect([row()], [row(conf=[])]))
                check("fake-verdict protect raises", True,
                      got[0] == "ValueError"
                      and "bot_continuity_rust_unavailable" in got[1])
                check("fake-verdict LAST_RUST_ERROR", True,
                      bool(bc.LAST_RUST_ERROR))
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
            # capture：env 仅 PATH、stdin 无 marker（binding/department）
            cap = Path(td2) / "cap-core"
            cap_out = Path(td2) / "cap.json"
            cap.write_text(
                "#!/usr/bin/env python3\n"
                "import json,os,sys\n"
                f"open({str(cap_out)!r},'w').write(json.dumps("
                "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
                "print(json.dumps({'ok':False}))\n")
            cap.chmod(cap.stat().st_mode | stat.S_IEXEC)
            os.environ["CONSOLE_CORE_BIN"] = str(cap)
            os.environ["BOT_CONTINUITY_SECRET_PROBE"] = MARKER
            try:
                outcome(lambda: bc.prefer_healthy(
                    root, SEAT, [good_binding], good_index,
                    lambda: 1000.0))
                captured = json.loads(cap_out.read_text())
                check("capture env only PATH", True,
                      "PATH" in captured["env"]
                      and set(captured["env"]) <= {"PATH", "LC_CTYPE"})
                check("capture prefer stdin no marker", False,
                      MARKER in captured["stdin"])
                outcome(lambda: bc.protect([row(dept=MARKER)],
                                           [row(dept=MARKER, conf=[])]))
                captured = json.loads(cap_out.read_text())
                check("capture protect stdin no marker", False,
                      MARKER in captured["stdin"])
            finally:
                del os.environ["CONSOLE_CORE_BIN"]
                del os.environ["BOT_CONTINUITY_SECRET_PROBE"]
    # 5. 畸形直连 exit 2
    for label, payload in [
            ("malformed json", "not-json"),
            ("bogus kind", json.dumps({"cases": [{"kind": "bogus"}]})),
            ("prefer fact inconsistent", json.dumps({"cases": [{
                "kind": "prefer_healthy",
                "checked": {"t": "int", "v": "1000"},
                "bindings": [{"sourceTruthy": False, "healthOk": True,
                              "completedIsFalse": None,
                              "atKindIsInt": None, "at": None}]}]})),
            ("protect fact inconsistent", json.dumps({"cases": [{
                "kind": "protect", "beforeLen": 1, "afterLen": 1,
                "rows": [{"configuredOld": False, "configuredNew": True,
                          "recentOld": False, "recentNew": None}]}]}))]:
        proc = subprocess.run([str(BIN), "bot-continuity-check", "--stdin"],
                              input=payload, capture_output=True, text=True,
                              env={"PATH": os.environ.get("PATH", "")},
                              timeout=30)
        check(f"{label} exit2", 2, proc.returncode)
    proc = subprocess.run([str(BIN), "bot-continuity-check"],
                          capture_output=True, text=True, timeout=30)
    check("no --stdin exit2", 2, proc.returncode)
    print(f"bot-continuity matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
