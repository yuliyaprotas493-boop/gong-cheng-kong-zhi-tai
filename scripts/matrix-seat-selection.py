#!/usr/bin/env python3
"""seat_selection 选源判定矩阵：Rust seat-selection-check 单判定
vs Python oracle（加速Rust20，工部施工待刑部独立审；MiniMax/GLM
额度0零调用明标降级，DeepSeek 真派证据见前端证据文件）。

背景：backend/orca/seat_selection.py 纯判定（assess 五段门/probe
门+author/recent_response 新鲜谓词/recommend qualifies+排序/
apply 门）迁 Rust（backend/core-rust/src/seat_selection.rs），
薄壳只提取事实（seat/binding/receipt/invocation/output 原文不入
stdin 只送布尔/数值编码，action 内部枚举送原文，env 仅 PATH）；
原判定留 *_python 作 oracle/回滚
（SEAT_SELECTION_RUST_CHECK=0 纯 Python 降级非等价明标）。
本矩阵验：
1. 等价：十三 kind 事实网格直连 Rust vs 本文件独立 oracle 复算；
   公共名 recommend/apply/assess 入参门/recent_response 夹具
   Rust 路径 vs *_python oracle 结果/异常一致。
2. 回滚：env=0 与 oracle 一致。
3. fail-closed：二进制缺失/假二进制畸形/假 verdict 全事实
   expected 严格比对必拒且 LAST_RUST_ERROR 非空，assess/
   recommend 抛 rust-unavailable、recent 返回 None，不造绿。
4. capture：子进程 env 仅 PATH；stdin 无 marker 原文。
5. 畸形 stdin 直连子命令 exit 2。
--quick 确定性子集；CI 在 cargo build 后跑 --quick；二进制
缺失/未接通 SKIP 明标非零退出，不造绿。
编码残余明标：int 超 i128 饱和，范围判定入池、极端 age/排序
护栏拒绝不入等价池；dict 子类副作用非 JSON 域不入池。
"""
import itertools
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "orca"))
import seat_selection as sel

fails = []
pool = 0
QUICK = "--quick" in sys.argv[1:]
MARKER = "fake-" + "sample-marker"
BIN = ROOT / "backend" / "core-rust" / "target" / "release" / "console-core"


def check(label, expected, got, count_pool=True):
    global pool
    if count_pool:
        pool += 1
    if expected != got:
        fails.append(label)
        if len(fails) <= 25:
            print("MISMATCH", label, "expected=", repr(expected)[:300],
                  "got=", repr(got)[:300])


def pick(items, quick_n):
    return items[:quick_n] if QUICK else items


def enc(v):
    return sel._enc(v)


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# ---- 独立 oracle（按原 Python 判定语义复算，不调用薄壳 expected）----
def oracle(case):
    k = case["kind"]
    dec = lambda e: {"int": lambda: int(e["v"]), "float": lambda: float(e["v"]),
                     "bool": lambda: e["v"]}.get(e["t"], lambda: None)()
    if k == "assess_input":
        q, c = dec(case["quality"]), dec(case["cost"])
        ok = (case["seatIn"] and case["identOk"]
              and case["quality"]["t"] == "int" and 0 <= q <= 100
              and case["cost"]["t"] in ("int", "float")
              and math.isfinite(c) and 0 <= c <= 100000)
        return canon({"error": None if ok else "invalid evaluation"})
    if k == "assess_route":
        ok = case["bindingIn"] and not case["problemTruthy"]
        return canon({"error": None if ok else "route not bound"})
    if k == "assess_receipt":
        ok = (case["seatEq"] and case["invEq"] and case["stateCompleted"]
              and not case["temporaryTruthy"] and not case["deptTruthy"])
        return canon({"error": None if ok else "formal seat receipt required"})
    if k == "assess_attempt":
        ok = dec(case["count"]) == 1 and all(case["fieldEq"])
        return canon({"error": None if ok else "actual route mismatch"})
    if k == "revision":
        return canon({"ok": case["eq"],
                      "error": None if case["eq"] else "configuration changed"})
    if k == "probe_input":
        ok = (case["seatIn"] and case["position"]["t"] == "int"
              and dec(case["position"]) >= 0 and case["allowSub"]["t"] == "bool")
        return canon({"error": None if ok else "invalid test request"})
    if k == "probe_revision":
        ok = case["expectedNone"] or case["eq"] is True
        return canon({"error": None if ok else "configuration changed"})
    if k == "probe_position":
        ok = dec(case["position"]) < dec(case["count"])
        return canon({"error": None if ok else "candidate not found"})
    if k == "probe_funding":
        return canon({"error": None if case["allowed"]
                      else "candidate lacks funding authorization"})
    if k == "probe_author":
        return canon({"author": "muse.1" if case["action"] in
                      ("review", "reject", "verify", "compliance") else None})
    if k == "recent":
        at_ok = case["at"]["t"] in ("int", "float")
        recent = bool(case["completedIsTrue"] and at_ok
                      and 0 <= dec(case["now"]) - dec(case["at"]) <= 900
                      and case["seatEq"] and case["invEq"]
                      and (not case["invIsProbe"] or case["outputReady"])
                      and case["stateCompleted"] and not case["temporaryTruthy"]
                      and not case["deptTruthy"] and dec(case["count"]) == 1
                      and all(case["fieldEq"]))
        return canon({"recent": recent})
    if k == "recommend_input":
        ok = (case["seatIn"] and case["minimum"]["t"] == "int"
              and 0 <= dec(case["minimum"]) <= 100)
        return canon({"error": None if ok else "invalid role or threshold"})
    if k == "recommend_candidates":
        minimum, qualifies, keys = dec(case["minimum"]), [], []
        for item in case["items"]:
            q = False
            if item["external"] and item["recent"]:
                if item["quality"]["t"] not in ("int", "float"):
                    return canon({"exc": ["TypeError",
                        f"'>=' not supported between instances of "
                        f"'{item['quality']['v']}' and 'int'"]})
                q = dec(item["quality"]) >= minimum
            qualifies.append(q)
            keys.append((not q, -dec(item["quality"]) if q else 0,
                         dec(item["position"])))
        return canon({"qualifies": qualifies,
                      "order": sorted(range(len(keys)), key=lambda i: keys[i])})
    if k == "apply_gate":
        error = ("configuration changed"
                 if not case["revisionEq"] or not case["evidenceEq"]
                 else None if case["anyEligible"]
                 else "no measured candidate meets minimum")
        return canon({"error": error})
    raise AssertionError(k)


def fact_cases():
    cases = []
    qualities = [0, 1, 100, -1, 101, True, 50.0, "90", None, 10 ** 45]
    costs = [0, 1, 100000, -1, 100001, 0.5, float("inf"), float("nan"), True, "1"]
    for seat_in, ident, q, c in itertools.product(
            [True, False], [True, False], qualities, costs):
        cases.append({"kind": "assess_input", "seatIn": seat_in,
                      "identOk": ident, "quality": enc(q), "cost": enc(c)})
    for a, b in itertools.product([True, False], repeat=2):
        cases.append({"kind": "assess_route", "bindingIn": a, "problemTruthy": b})
        cases.append({"kind": "probe_funding", "allowed": a})
        cases.append({"kind": "revision", "eq": a})
    for bits in itertools.product([True, False], repeat=5):
        cases.append({"kind": "assess_receipt", "seatEq": bits[0],
                      "invEq": bits[1], "stateCompleted": bits[2],
                      "temporaryTruthy": bits[3], "deptTruthy": bits[4]})
    for count, eq in [(0, None), (1, [True, True, True]),
                      (1, [True, False, True]), (2, None), (3, None)]:
        cases.append({"kind": "assess_attempt", "count": enc(count),
                      "fieldEq": eq})
    for seat_in, pos, allow in itertools.product(
            [True, False], [0, 1, -1, True, 1.0, "0"], [True, False, 1, None]):
        cases.append({"kind": "probe_input", "seatIn": seat_in,
                      "position": enc(pos), "allowSub": enc(allow)})
    for expected_none, eq in [(True, None), (False, True), (False, False)]:
        cases.append({"kind": "probe_revision",
                      "expectedNone": expected_none, "eq": eq})
    for pos, count in [(0, 1), (0, 0), (1, 2), (2, 2), (5, 2), (10 ** 40, 2)]:
        cases.append({"kind": "probe_position", "position": enc(pos),
                      "count": enc(count)})
    for action in ["review", "reject", "verify", "compliance",
                   "communicate", "triage", ""]:
        cases.append({"kind": "probe_author", "action": action})
    # recent：年龄窗边界 × 谓词位
    for age in [-1, 0, 450, 900, 900.5, 901]:
        for bits in [(True, True, True, False, False, True, False, False),
                     (True, False, True, False, False, True, False, False),
                     (True, True, True, True, True, True, False, False),
                     (True, True, True, True, False, True, False, False),
                     (True, True, True, False, False, False, False, False),
                     (True, True, True, False, False, True, True, False),
                     (True, True, True, False, False, True, False, True)]:
            cases.append({"kind": "recent", "completedIsTrue": True,
                          "at": enc(1000.0), "now": enc(1000.0 + age),
                          "seatEq": bits[0], "invEq": bits[1],
                          "invIsProbe": bits[3], "outputReady": bits[4],
                          "stateCompleted": bits[5],
                          "temporaryTruthy": bits[6], "deptTruthy": bits[7],
                          "count": enc(1), "fieldEq": [True, bits[2], True]})
    for completed, at in [(False, 1000.0), (True, "x"), (True, True), (True, None)]:
        cases.append({"kind": "recent", "completedIsTrue": completed,
                      "at": enc(at), "now": None, "seatEq": True,
                      "invEq": True, "invIsProbe": False, "outputReady": False,
                      "stateCompleted": True, "temporaryTruthy": False,
                      "deptTruthy": False, "count": enc(0), "fieldEq": None})
    for seat_in, minimum in itertools.product(
            [True, False], [0, 50, 100, -1, 101, True, 50.0]):
        cases.append({"kind": "recommend_input", "seatIn": seat_in,
                      "minimum": enc(minimum)})
    item_pool = [
        {"external": True, "recent": True, "quality": enc(90), "position": enc(0)},
        {"external": True, "recent": True, "quality": enc(90.0), "position": enc(1)},
        {"external": True, "recent": True, "quality": enc(70), "position": enc(2)},
        {"external": True, "recent": False, "quality": enc(99), "position": enc(3)},
        {"external": False, "recent": True, "quality": None, "position": enc(4)},
        {"external": True, "recent": True, "quality": enc(69.5), "position": enc(5)},
    ]
    for minimum in [0, 70, 90, 100]:
        cases.append({"kind": "recommend_candidates",
                      "minimum": enc(minimum), "items": item_pool})
        cases.append({"kind": "recommend_candidates",
                      "minimum": enc(minimum), "items": list(reversed(item_pool))})
    cases.append({"kind": "recommend_candidates", "minimum": enc(0),
                  "items": [{"external": True, "recent": True,
                             "quality": enc("x"), "position": enc(0)}]})
    cases.append({"kind": "recommend_candidates", "minimum": enc(0), "items": []})
    for bits in itertools.product([True, False], repeat=3):
        cases.append({"kind": "apply_gate", "revisionEq": bits[0],
                      "evidenceEq": bits[1], "anyEligible": bits[2]})
    return cases


def run_binary(cases):
    proc = subprocess.run([str(BIN), "seat-selection-check", "--stdin"],
                          input=json.dumps({"cases": cases}),
                          capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise AssertionError(f"rc={proc.returncode} {proc.stderr[:200]}")
    return [r["value"] for r in json.loads(proc.stdout)["results"]]


def exc_of(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, str(e))


def public_checks():
    import model_resources as runtime
    import resource_config as config
    from test_model_resources import policy, binding
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    sources = {"version": 1, "sources": [policy("a", "opencode", "one", "a"),
                                         policy("b", "gemini", "two", "b")]}
    a, b = binding("a", "opencode", "a"), binding("b", "gemini", "b")
    revision = config.snapshot(root, runtime)[3]
    revision = config.change(root, runtime, revision, sources=sources)
    config.change(root, runtime, revision, seat="prince.1", bindings=[a, b])

    # assess 入参门网格：Rust vs oracle 异常一致（不达 IO）
    for seat, inv, q, c in pick(
            [(s, i, q, c) for s in ["prince.1", "nope.1"]
             for i in ["job-1", "bad id!"] for q in [0, 100, -1, 101, True]
             for c in [0, 100000, -1, float("nan")]], 24):
        check(f"assess-input {seat} {inv} {q} {c}",
              exc_of(lambda: sel.assess_python(root, seat, a, inv, q, c)),
              exc_of(lambda: sel.assess(root, seat, a, inv, q, c)))
    # recommend / apply 门
    check("recommend fixture", sel.recommend_python(root, "prince.1", 0),
          sel.recommend(root, "prince.1", 0))
    check("recommend bad seat",
          exc_of(lambda: sel.recommend_python(root, "nope.1", 0)),
          exc_of(lambda: sel.recommend(root, "nope.1", 0)))
    proposal = sel.recommend(root, "prince.1", 0)
    check("apply stale revision",
          exc_of(lambda: sel.apply_python(root, "prince.1", 0, "stale",
                                          proposal["evidenceRevision"])),
          exc_of(lambda: sel.apply(root, "prince.1", 0, "stale",
                                   proposal["evidenceRevision"])))
    check("apply no eligible",
          exc_of(lambda: sel.apply_python(root, "prince.1", 0,
                                          proposal["revision"],
                                          proposal["evidenceRevision"])),
          exc_of(lambda: sel.apply(root, "prince.1", 0,
                                   proposal["revision"],
                                   proposal["evidenceRevision"])))
    # probe 入参/候选门（不真调模型：门在 run_bound 前拒绝）
    for pos, allow in [(5, False), (-1, False), (True, False), (0, 1)]:
        check(f"probe gate {pos} {allow}",
              exc_of(lambda: sel.probe_python(root, "prince.1", pos,
                                              allow_subscription=allow)),
              exc_of(lambda: sel.probe(root, "prince.1", pos,
                                       allow_subscription=allow)))
    # recent_response 夹具：健康+回执文件
    import bot_continuity
    _, _, index, _ = config.snapshot(root, runtime)
    source = index[a["sourceId"]]
    health_path = bot_continuity.evidence(root, "prince.1", a, source)
    health_path.parent.mkdir(parents=True, exist_ok=True)
    (root / "resource-receipts").mkdir(exist_ok=True)
    attempt = {"state": "response_received", "sourceId": a["sourceId"],
               "platform": a["platform"], "model": a["model"]}
    for label, health, rec, now_val in [
            ("fresh", {"invocation": "job-1", "completed": True, "at": 1000.0},
             {"seat": "prince.1", "invocation": "job-1", "state": "completed",
              "attempts": [attempt]}, 1500.0),
            ("stale", {"invocation": "job-1", "completed": True, "at": 1000.0},
             {"seat": "prince.1", "invocation": "job-1", "state": "completed",
              "attempts": [attempt]}, 2000.0),
            ("probe-not-ready",
             {"invocation": "probe-x", "completed": True, "at": 1000.0},
             {"seat": "prince.1", "invocation": "probe-x", "state": "completed",
              "output": "nope", "attempts": [attempt]}, 1500.0),
            ("temporary", {"invocation": "job-1", "completed": True, "at": 1000.0},
             {"seat": "prince.1", "invocation": "job-1", "state": "completed",
              "temporary": True, "attempts": [attempt]}, 1500.0)]:
        health_path.write_text(json.dumps(health))
        (root / "resource-receipts" / (health["invocation"] + ".json")
         ).write_text(json.dumps(rec))
        check(f"recent {label}",
              sel.recent_response_python(root, "prince.1", a, source,
                                         now=lambda: now_val),
              sel.recent_response(root, "prince.1", a, source,
                                  now=lambda: now_val))
    # 回滚 env=0 与 oracle 一致
    os.environ["SEAT_SELECTION_RUST_CHECK"] = "0"
    try:
        check("rollback recommend", sel.recommend_python(root, "prince.1", 0),
              sel.recommend(root, "prince.1", 0), count_pool=False)
        check("rollback assess gate",
              exc_of(lambda: sel.assess_python(root, "nope.1", a, "job", 1, 1)),
              exc_of(lambda: sel.assess(root, "nope.1", a, "job", 1, 1)),
              count_pool=False)
    finally:
        del os.environ["SEAT_SELECTION_RUST_CHECK"]
    # 留 fresh 夹具给 fail-closed recent 用（root 不清理，进程退出回收）
    health_path.write_text(json.dumps(
        {"invocation": "job-1", "completed": True, "at": 1000.0}))
    (root / "resource-receipts" / "job-1.json").write_text(json.dumps(
        {"seat": "prince.1", "invocation": "job-1", "state": "completed",
         "attempts": [attempt]}))
    return root, a, source


def fail_closed_checks(root, a, source):
    def with_bin(path, fn):
        os.environ["CONSOLE_CORE_BIN"] = str(path)
        try:
            return fn()
        finally:
            del os.environ["CONSOLE_CORE_BIN"]

    def probe_all():
        out = {}
        out["assess"] = exc_of(lambda: sel.assess(root, "prince.1", a, "job", 90, 1))
        out["recommend"] = exc_of(lambda: sel.recommend(root, "prince.1", 0))
        out["recent"] = sel.recent_response(root, "prince.1", a,
                                            source, now=lambda: 1500.0)
        out["last_error"] = bool(sel.LAST_RUST_ERROR)
        return out

    missing = with_bin("/nonexistent/console-core", probe_all)
    check("missing bin assess fail-closed", True,
          missing["assess"][0] == "ValueError"
          and "rust-unavailable" in missing["assess"][1], count_pool=False)
    check("missing bin recommend fail-closed", True,
          missing["recommend"][0] == "ValueError"
          and "rust-unavailable" in missing["recommend"][1], count_pool=False)
    check("missing bin recent None", None, missing["recent"], count_pool=False)
    check("missing bin last error", True, missing["last_error"], count_pool=False)

    with tempfile.TemporaryDirectory() as td:
        fake = Path(td) / "fake-core"
        # 假 verdict 全造绿：error 一律 null / recent true
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import json,sys\n"
            "doc=json.load(sys.stdin)\n"
            "vals=[]\n"
            "for c in doc['cases']:\n"
            "    vals.append(json.dumps({'error':None,'ok':True,"
            "'recent':True,'author':None,'qualifies':[],'order':[]},"
            "separators=(',',':')))\n"
            "print(json.dumps({'ok':True,'results':[{'status':'ok',"
            "'value':v} for v in vals]}))\n")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        got = with_bin(fake, probe_all)
        check("fake verdict assess rejected", True,
              got["assess"][0] == "ValueError"
              and "rust-unavailable" in got["assess"][1], count_pool=False)
        check("fake verdict recent rejected", None, got["recent"],
              count_pool=False)
        # capture：env 仅 PATH、stdin 无 marker
        capture = Path(td) / "capture.json"
        cap = Path(td) / "cap-core"
        cap.write_text(
            "#!/usr/bin/env python3\n"
            "import json,os,sys\n"
            f"open({str(capture)!r},'w').write(json.dumps("
            "{'env':sorted(os.environ),'stdin':sys.stdin.read()}))\n"
            "print(json.dumps({'ok':True,'results':[{'status':'ok',"
            "'value':json.dumps({'error':None},separators=(',',':'))}]}))\n")
        cap.chmod(cap.stat().st_mode | stat.S_IEXEC)
        os.environ["SEAT_SELECTION_MARKER"] = MARKER
        try:
            with_bin(cap, lambda: exc_of(
                lambda: sel.assess(root, MARKER, a, MARKER, 90, 1)))
        finally:
            del os.environ["SEAT_SELECTION_MARKER"]
        doc = json.loads(capture.read_text())
        # LC_CTYPE 为假二进制 Python 解释器自身 locale 强制注入，非薄壳 env
        check("capture env only PATH", True,
              "PATH" in doc["env"]
              and set(doc["env"]) <= {"PATH", "LC_CTYPE"}, count_pool=False)
        check("capture stdin no marker", False, MARKER in doc["stdin"],
              count_pool=False)


def malformed_checks():
    for label, payload in [("not json", "bogus"), ("cases not array", "{}"),
                           ("bogus kind", '{"cases":[{"kind":"bogus"}]}'),
                           ("fact inconsistent",
                            '{"cases":[{"kind":"assess_attempt",'
                            '"count":{"t":"int","v":"1"},"fieldEq":null}]}')]:
        proc = subprocess.run([str(BIN), "seat-selection-check", "--stdin"],
                              input=payload, capture_output=True, text=True)
        check(f"malformed {label} exit2", 2, proc.returncode, count_pool=False)
    proc = subprocess.run([str(BIN), "seat-selection-check"],
                          capture_output=True, text=True)
    check("no --stdin exit2", 2, proc.returncode, count_pool=False)


def main():
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print(f"SKIP seat-selection 矩阵：二进制缺失 {BIN}（非通过）")
        return 1
    cases = pick(fact_cases(), 220)
    for i in range(0, len(cases), 200):
        chunk = cases[i:i + 200]
        for case, verdict in zip(chunk, run_binary(chunk)):
            check(f"fact {case['kind']} {canon(case)[:120]}",
                  oracle(case), verdict)
    root, a, source = public_checks()
    fail_closed_checks(root, a, source)
    malformed_checks()
    print(f"seat-selection matrix pool={pool} fails={len(fails)}"
          f"{' quick' if QUICK else ''}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
